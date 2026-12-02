"""CI gate for three hand-synced invariants that drifted in the past.

1. AGENTS.md promises "Only list existing executable enforcers with actual
   paths" — but the rule table cited `tests/fixtures/resource-overlay` for a
   commit range after that directory was deleted, and a rule row described
   "Both plugins" after the plugins were merged. A phantom enforcer is worse
   than none: the next agent trusts it and skips the real check.
2. `plugin.yaml` and `dashboard/manifest.json` shipped the same version on
   every release until the admission-gate commit bumped only plugin.yaml
   (0.5.0 vs 0.4.1), and `pyproject.toml` sat at 0.1.0 while the shipped
   manifests reached 0.6.0 (issue #37). One product, one version — all three
   metadata files carry it and are checked together.
3. A rule table's claims about hosted CI state drift silently in both
   directions: the table can cite a CI step as the sole enforcer while no
   hosted run ever reaches a runner, and it can keep declaring "hosted CI
   has never been assigned a runner" long after CI went green. Whether CI
   executes is external truth no offline check can
   see — but a run in progress proves the negative: while this suite executes
   under `CI=true`, any "CI never runs" claim in AGENTS.md is false by
   construction, and a workflow cited in the table must actually run the one
   supported command (`python -m pytest`).

Failures name the exact file and the fix. Run from the repository root.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def cited_paths(agents_md: str) -> list[str]:
    """Backticked repo-relative file citations. Commands like `/kanban-usage`
    (leading slash) and directory literals ending in `/` are not filesystem
    citations; root-level filenames like `admission.py` ARE (the table cites
    them — a slash-only filter gave them a blind spot). Backticked prose or
    expressions containing a slash (`GET /usage`, `fetchJSON(API + "/x")`)
    are cited too and rejected by name: the fix is to unbacktick them, and
    the error says so."""
    cited = []
    for token in re.findall(r"`([^`\n]+)`", agents_md):
        if token.startswith("/") or token.endswith("/"):
            continue
        if token in _MALFORMED or ".." in token.split("/"):
            cited.append(token)  # reported as malformed by the caller's check
            continue
        has_extension = bool(_FILE_EXTENSION.search(token))
        if has_extension or "/" in token:
            cited.append(token)
    return cited


_FILE_EXTENSION = re.compile(r"\.(py|js|css|md|json|ya?ml|toml)$")
_MALFORMED = {"", "."}

# Present-tense claims that hosted CI never executes. Such a claim can be
# true when written; it is false by construction the moment this suite
# runs under CI=true. Dated historical notes ("first green run <date>,
# run <id>") are not matched.
_CI_NEVER_RUNS_CLAIMS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"never been assigned a runner",
        r"every run fails with 0 steps",
        r"failed before a runner was (?:ever )?assigned",
        r"hosted CI has never run",
    )
]


def _version(raw: object, source: str, problems: list[str]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        problems.append(
            f"{source} version must be a non-empty string, got "
            f"{type(raw).__name__} {raw!r} — set an explicit version string."
        )
        return None
    return raw.strip()


def main(root: Path = ROOT) -> int:
    problems: list[str] = []

    agents_md = (root / "AGENTS.md").read_text(encoding="utf-8")
    for token in cited_paths(agents_md):
        if ".." in token.split("/") or token in _MALFORMED:
            problems.append(
                f"AGENTS.md cites `{token}` — traversal/empty citations are "
                "not repo-relative paths; cite the file from the repository root."
            )
            continue
        if re.search(r"[\s(),]", token):
            problems.append(
                f"AGENTS.md backticks `{token}`, which is prose or an "
                "expression, not a filesystem path — the gate reads every "
                "backticked token containing a slash as a path citation. "
                "Remove the backticks (backtick only real file/test paths) "
                "or repoint the row at the enforcing file."
            )
            continue
        target = root / token
        if _FILE_EXTENSION.search(token):
            if not target.is_file():
                problems.append(
                    f"AGENTS.md cites `{token}` as an enforcer, but {token} is "
                    "not a file — repoint the rule row at the file/test that "
                    "actually enforces it (or delete the row)."
                )
        elif not target.exists():
            problems.append(
                f"AGENTS.md cites `{token}`, but {token} does not exist — "
                "repoint the citation or delete the row."
            )

    # Invariant 3a: a workflow cited as an enforcer must run the one
    # supported command. Citing a workflow for a command it does not execute
    # is a phantom enforcer the next agent will trust and skip.
    for token in cited_paths(agents_md):
        if not token.startswith(".github/workflows/"):
            continue
        wf = root / token
        if wf.is_file() and "python -m pytest" not in wf.read_text(encoding="utf-8"):
            problems.append(
                f"AGENTS.md cites `{token}` as an enforcer, but that workflow "
                "does not run `python -m pytest` — restore the pytest step or "
                "repoint the rule row at the test that runs locally."
            )

    # Invariant 3b: executing under a hosted runner disproves any "CI never
    # runs" claim in the table at the only place that truth is observable.
    if os.environ.get("CI", "").lower() in {"true", "1"}:
        for claim in _CI_NEVER_RUNS_CLAIMS:
            if claim.search(agents_md):
                problems.append(
                    "AGENTS.md claims hosted CI never runs "
                    f"(matched {claim.pattern!r}), but this suite is "
                    "executing on a hosted runner right now — the claim is "
                    "false by construction. Update the rule-table row to "
                    "cite `.github/workflows/ci.yml` with a dated "
                    "verification; CI-state claims must carry the date and "
                    "run evidence they were checked against."
                )

    versions = {
        "plugin.yaml": _version(
            yaml.safe_load((root / "plugin.yaml").read_text()).get("version"),
            "plugin.yaml",
            problems,
        ),
        "dashboard/manifest.json": _version(
            json.loads((root / "dashboard" / "manifest.json").read_text(encoding="utf-8")).get("version"),
            "dashboard/manifest.json",
            problems,
        ),
        "pyproject.toml": _version(
            tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
            .get("project", {})
            .get("version"),
            "pyproject.toml",
            problems,
        ),
    }
    known = {source: v for source, v in versions.items() if v is not None}
    if len(set(known.values())) > 1:
        drift = ", ".join(f"{source} is {v}" for source, v in known.items())
        problems.append(
            f"version drift: {drift} — ship one product version; bump "
            "plugin.yaml, dashboard/manifest.json and pyproject.toml in the "
            "same commit."
        )

    # Issue #38: a published catalog plugin must not carry coupling to a
    # specific third-party adapter name in runtime code. Bridge providers
    # are a host declaration (plugins.entries.<id>.settings.bridge_providers),
    # never a built-in literal. Tests may use adapter names as arbitrary data.
    for py in sorted(list(root.glob("*.py")) + list((root / "dashboard").glob("*.py"))):
        for lineno, line in enumerate(
            py.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if "antigravity" in line.lower():
                problems.append(
                    f"{py.relative_to(root)}:{lineno} names the third-party "
                    "'antigravity' adapter in runtime code — remove the "
                    "literal; hosts declare bridges in "
                    "plugins.entries.hermes-kanban-capacity.settings."
                    "bridge_providers."
                )

    if problems:
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    print("repo invariants OK: rule-table citations exist; versions match; "
          "no third-party adapter names in runtime code; CI-state claims "
          "consistent with the executing environment.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
