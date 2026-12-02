"""Run the repository-metadata gate inside the auto-discovered pytest suite.

``tools/check_repo_invariants.py`` used to run only as a dedicated CI step
that never executed — exactly the phantom enforcer the tool's own docstring
warns about. The gate lives in the one command that actually executes,
``python -m pytest``, which ``.github/workflows/ci.yml`` also runs on
hosted runners; the CI-state checks in the gate key off ``CI=true`` and
only fire where the truth is observable.
Failures print the offending file and the fix.
"""

import importlib.util
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "check_repo_invariants", _ROOT / "tools" / "check_repo_invariants.py"
)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


def test_repo_invariants_pass(capsys):
    rc = _mod.main()
    captured = capsys.readouterr()
    assert rc == 0, f"repository invariants violated:\n{captured.err.strip()}"


def _fixture_root(root: Path, *, plugin: str, manifest: str, pyproject: str) -> Path:
    """Minimal metadata tree carrying only what the version gate reads."""
    (root / "dashboard").mkdir()
    (root / "AGENTS.md").write_text("# fixture\n\nNo citations here.\n", encoding="utf-8")
    (root / "plugin.yaml").write_text(
        f'name: fixture\nversion: "{plugin}"\n', encoding="utf-8"
    )
    (root / "dashboard" / "manifest.json").write_text(
        json.dumps({"name": "fixture", "version": manifest}), encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "fixture"\nversion = "{pyproject}"\n', encoding="utf-8"
    )
    return root


def test_three_matching_versions_pass_the_gate(tmp_path):
    root = _fixture_root(tmp_path, plugin="0.7.0", manifest="0.7.0", pyproject="0.7.0")
    assert _mod.main(root) == 0


def test_pyproject_left_behind_is_caught_by_name(tmp_path, capsys):
    # The exact drift issue #37 reported: shipped manifests bumped,
    # pyproject.toml forgotten. The gate must fail and name the stale file.
    root = _fixture_root(tmp_path, plugin="0.7.0", manifest="0.7.0", pyproject="0.1.0")
    assert _mod.main(root) == 1
    err = capsys.readouterr().err
    assert "version drift" in err
    assert "pyproject.toml is 0.1.0" in err


def test_manifest_left_behind_is_caught_by_name(tmp_path, capsys):
    # The original 0.5.0-vs-0.4.1 class: widening the gate to three files
    # must not lose the pre-existing two-file coverage — the stale file is
    # still reported by name.
    root = _fixture_root(tmp_path, plugin="0.7.0", manifest="0.4.1", pyproject="0.7.0")
    assert _mod.main(root) == 1
    err = capsys.readouterr().err
    assert "version drift" in err
    assert "dashboard/manifest.json is 0.4.1" in err


_STALE_CI_CLAIM = (
    "hosted CI has never been assigned a runner on this repository "
    "(every run fails with 0 steps)"
)


def _ci_fixture(tmp_path, *, agents_md: str, workflow: str | None) -> Path:
    root = _fixture_root(tmp_path, plugin="0.7.0", manifest="0.7.0", pyproject="0.7.0")
    (root / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    if workflow is not None:
        (root / ".github" / "workflows").mkdir(parents=True)
        (root / ".github" / "workflows" / "ci.yml").write_text(workflow, encoding="utf-8")
    return root


def test_hosted_run_rejects_stale_ci_never_runs_claim(tmp_path, monkeypatch, capsys):
    # The drift class this gate exists for: the table kept claiming CI
    # never ran while hosted runs were already green.
    root = _ci_fixture(tmp_path, agents_md=f"# f\n\n{_STALE_CI_CLAIM}\n", workflow=None)
    monkeypatch.setenv("CI", "true")
    assert _mod.main(root) == 1
    err = capsys.readouterr().err
    assert "hosted runner right now" in err
    assert "dated verification" in err


def test_local_run_may_still_document_ci_never_ran(tmp_path, monkeypatch):
    # Before the first green run the claim was true; only a hosted run can
    # disprove it. Without CI=true the gate must stay silent.
    root = _ci_fixture(tmp_path, agents_md=f"# f\n\n{_STALE_CI_CLAIM}\n", workflow=None)
    monkeypatch.delenv("CI", raising=False)
    assert _mod.main(root) == 0


def test_workflow_citation_without_pytest_step_is_caught(tmp_path, capsys):
    root = _ci_fixture(
        tmp_path,
        agents_md="# f\n\nEnforced by `.github/workflows/ci.yml`.\n",
        workflow="jobs:\n  x:\n    steps:\n      - run: python tools/some_other_check.py\n",
    )
    assert _mod.main(root) == 1
    err = capsys.readouterr().err
    assert ".github/workflows/ci.yml" in err
    assert "python -m pytest" in err


def test_workflow_citation_with_pytest_step_passes(tmp_path):
    root = _ci_fixture(
        tmp_path,
        agents_md="# f\n\nEnforced by `.github/workflows/ci.yml`.\n",
        workflow="jobs:\n  x:\n    steps:\n      - run: python -m pytest -q\n",
    )
    assert _mod.main(root) == 0


def test_backticked_non_path_citation_names_the_unbacktick_fix(tmp_path, capsys):
    # Two real trips in one session (`GET /usage`, a backticked fetch
    # expression): prose is not a path, and the old "does not exist —
    # repoint or delete" error hid the actual fix, dropping the backticks.
    root = _fixture_root(tmp_path, plugin="0.7.0", manifest="0.7.0", pyproject="0.7.0")
    (root / "AGENTS.md").write_text(
        "# f\n\nThe `GET /usage` endpoint returns the envelope.\n", encoding="utf-8"
    )
    assert _mod.main(root) == 1
    err = capsys.readouterr().err
    assert "GET /usage" in err
    assert "Remove the backticks" in err
