"""Static contract tests for the Desktop Plugin SDK half (desktop/plugin.js).

Issue #17: since Hermes Agent v1.0.0 the redesigned gateway Webapp and
Hermes Desktop frontends no longer load the legacy dashboard manifest
tabs; desktop/plugin.js is the native surface there. The renderer loads
the file uncompiled — no bundler checks its shape — so this suite is the
gate that keeps it honest: the SDK import whitelist, the route/nav
registration bound to the manifest tab path, agreement between the REST
endpoints it calls and the routes dashboard/plugin_api.py actually
mounts, the LIVE_CAP_KEYS and KEY_MINIMUMS mirrors, locale-key parity
across the four bundles, and the hygiene rules (no loader-written
markers shipped, no network door of its own, no local environment
details).

Runtime rendering inside the Desktop app is exercised upstream by the
SDK's contract-probe harness; what is tested here is everything this
repository controls. The ESM syntax check lives in the jsdom suite
(tests/test_capacity_dashboard_ui.js), which runs where node exists.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[1]
_PLUGIN_JS = _ROOT / "desktop" / "plugin.js"
_ALLOWED_IMPORTS = {"@hermes/plugin-sdk", "react", "react/jsx-runtime"}
_SAVE_NOTE_KEYS = ("savePoolSuccess", "saveRestartSuccess", "saveLiveCapSuccess")


def _text() -> str:
    return _PLUGIN_JS.read_text(encoding="utf-8")


def _api_text() -> str:
    return (_ROOT / "dashboard" / "plugin_api.py").read_text(encoding="utf-8")


def _manifest() -> dict:
    return json.loads((_ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))


def _match_group(pattern: str, text: str, what: str, flags: int = 0) -> str:
    """The one capture group of *pattern*, or a named parse failure. Every
    regex contract in this file fails with the name of what it expected."""
    match = re.search(pattern, text, flags)
    assert match is not None, f"desktop-half parse failed: {what}"
    return match.group(1)


def test_desktop_half_present():
    assert _PLUGIN_JS.is_file(), (
        "desktop/plugin.js is the native Webapp/Desktop surface (issue #17)"
    )


def test_import_whitelist():
    # The renderer resolves nothing else: a stray specifier fails at load.
    specs = set(re.findall(r"from '([^']+)'", _text()))
    assert specs, "expected ESM imports in the desktop half"
    stray = specs - _ALLOWED_IMPORTS
    assert not stray, (
        f"only {sorted(_ALLOWED_IMPORTS)} imports resolve in the renderer; found {sorted(stray)}"
    )


def test_no_jsx_syntax():
    # Loaded uncompiled: every element must be a jsx()/jsxs() call.
    hits = re.findall(r"<[A-Z][A-Za-z]*[\s/>]", _text())
    assert not hits, f"JSX syntax will not parse uncompiled: {hits[:5]}"


def test_identity_matches_package_metadata():
    text = _text()
    plugin_id = _match_group(r"const ID = '([^']+)'", text, "the desktop half ID constant")
    manifest_name = _manifest()["name"]
    yaml_name = yaml.safe_load((_ROOT / "plugin.yaml").read_text(encoding="utf-8"))["name"]
    assert plugin_id == manifest_name == yaml_name, (
        "the desktop half id must equal the plugin/folder name in every metadata file"
    )
    assert "export default {" in text
    assert re.search(r"register\(ctx\) \{", text), "the default export must register contributions"
    assert re.search(r"\n  name: '[^']+',", text), "the default export must carry a display name"


def test_route_and_nav_bound_to_manifest_tab():
    text = _text()
    route = _match_group(r"const ROUTE = '([^']+)'", text, "the route constant")
    assert route == _manifest()["tab"]["path"], (
        "the native route must match the legacy manifest tab path"
    )
    assert "area: ROUTES_AREA" in text
    assert "data: { path: ROUTE }" in text
    assert "area: SIDEBAR_NAV_AREA" in text
    assert re.search(r"area: SIDEBAR_NAV_AREA,\s*\n\s*data: \{ path: ROUTE, label:", text), (
        "the nav row must light up on the same route the page registers"
    )


def test_rest_endpoints_exist_on_backend_router():
    text = _text()
    mounted = set(re.findall(r'@router\.(?:get|patch|post|delete)\("([^"]+)"\)', _api_text()))
    called = set(re.findall(r"ctx\.rest\('([^']+)'", text))
    assert called, "the desktop half must reach its backend through ctx.rest"
    stray = called - mounted
    assert not stray, (
        f"ctx.rest targets no mounted route: {sorted(stray)} (mounted: {sorted(mounted)})"
    )
    assert {"/limits", "/usage"} <= called, (
        "the three views read /limits (capacity+settings) and /usage (usage report)"
    )


def test_live_cap_keys_mirror_backend():
    text = _text()
    backend_block = _match_group(
        r"LIVE_CAP_KEYS: frozenset = frozenset\(\{(.*?)\}\)", _api_text(),
        "the backend LIVE_CAP_KEYS block", re.S,
    )
    backend_keys = set(re.findall(r'"([^"]+)"', backend_block))
    plugin_block = _match_group(r"const LIVE_CAP_KEYS = \[(.*?)\]", text, "the plugin LIVE_CAP_KEYS array", re.S)
    plugin_keys = set(re.findall(r"'([^']+)'", plugin_block))
    assert backend_keys, "backend LIVE_CAP_KEYS parse failed"
    assert plugin_keys == backend_keys, (
        "the save-note regime class must mirror the backend exactly "
        f"(plugin={sorted(plugin_keys)}, backend={sorted(backend_keys)})"
    )
    # The timing keys are boot-loaded in every supported version — they must
    # never join the live-cap class on either side.
    for timing in (
        "kanban.dispatch_interval_seconds",
        "kanban.failure_limit",
        "kanban.dispatch_stale_timeout_seconds",
    ):
        assert timing not in plugin_keys


def test_key_minimum_mirror():
    backend_block = _match_group(
        r"KEY_MINIMUMS: dict\[str, int\] = \{(.*?)\}", _api_text(),
        "the backend KEY_MINIMUMS block", re.S,
    )
    backend = {
        key: int(value)
        for key, value in re.findall(r'"([^"]+)"\s*:\s*(\d+)', backend_block)
    }
    assert backend, "backend KEY_MINIMUMS parse failed"
    floor_fn = _match_group(r"function keyMinimum\(key\) \{(.*?)\n\}", _text(), "the plugin keyMinimum function", re.S)
    for key, minimum in backend.items():
        if minimum != 1:
            assert key in floor_fn, (
                f"backend floors {key} at {minimum}; the plugin's keyMinimum must mirror it"
            )
    assert "? 0 : 1" in floor_fn, "the plugin floors every non-special key at 1"


def test_locale_parity_and_coverage():
    text = _text()
    blocks = re.findall(r"^  (en|ko|zh|ja): \{\n(.*?)^  \},", text, re.S | re.M)
    assert {loc for loc, _ in blocks} == {"en", "ko", "zh", "ja"}, (
        "the desktop half must ship the same four locale bundles as the legacy surface"
    )
    key_sets = {
        loc: set(re.findall(r"^    ([A-Za-z][A-Za-z0-9]*):", body, re.M))
        for loc, body in blocks
    }
    reference = key_sets["en"]
    assert reference, "locale parse failed"
    for loc, keys in key_sets.items():
        assert keys == reference, (
            f"{loc} locale keys drifted from en: "
            f"missing={sorted(reference - keys)} extra={sorted(keys - reference)}"
        )
    used = set(re.findall(r"\bt\('([A-Za-z][A-Za-z0-9]*)'", text))
    assert used, "expected literal t('key') lookups"
    missing = used - reference
    assert not missing, f"t() looks up keys no locale defines: {sorted(missing)}"
    for note in _SAVE_NOTE_KEYS:
        assert note in reference, (
            f"the regime-aware save-note key {note} must ship in every locale"
        )


def test_interpolator_parameter_order_is_locale_invariant():
    # Positional arguments cross locales: a caller's t('usageMetric', used,
    # capacity) must land on the same numbers in every bundle. A translation
    # may reorder its sentence, never its parameters — the ko/ja gauge keys
    # once shipped flipped signatures and printed the numbers backwards.
    text = _text()
    blocks = dict(re.findall(r"^  (en|ko|zh|ja): \{\n(.*?)^  \},", text, re.S | re.M))
    assert set(blocks) == {"en", "ko", "zh", "ja"}
    interp_re = re.compile(r"^    (\w+): \(([^)]*)\) => `([^`]*)`,$", re.M)
    per_locale = {}
    for loc, body in blocks.items():
        per_locale[loc] = {
            key: [part.strip() for part in params.split(",") if part.strip()]
            for key, params, _template in interp_re.findall(body)
        }
    reference = per_locale["en"]
    assert reference, "interpolator parse failed"
    for key, params in reference.items():
        for loc in ("ko", "zh", "ja"):
            assert per_locale[loc].get(key) == params, (
                f"{loc}.{key} parameters {per_locale[loc].get(key)!r} drifted from the "
                f"canonical en order {params!r}"
            )
    # The canonical derivation: en parameters are its template's placeholder
    # order, and the two gauge keys are the callers' (used, capacity) contract.
    for key, params, template in interp_re.findall(blocks["en"]):
        param_list = [part.strip() for part in params.split(",") if part.strip()]
        placeholders = list(dict.fromkeys(re.findall(r"\$\{(\w+)\}", template)))
        assert param_list == placeholders, (
            f"en.{key} parameters {param_list!r} must follow its placeholder order {placeholders!r}"
        )
    for key in ("usageMetric", "gaugeLabel"):
        for loc in ("en", "ko", "zh", "ja"):
            assert per_locale[loc][key] == ["used", "capacity"], (
                f"{loc}.{key} must accept (used, capacity) positionally"
            )


def test_usage_query_carries_board_and_profile_scope():
    # 조회 조건 배선(보드/프로필): 리포트 쿼리는 기간뿐 아니라 선택 스코프도
    # 싣는다 — 키에 싣면 react-query가 변경 시 자동 재조회하고, queryFn은
    # 비어있지 않을 때만 board/profile 파라미터를 보낸다. 레거시 하프의
    # 동일 동작은 jsdom 스위트(URL 단정)가 검증한다.
    text = _text()
    usage_block = _match_group(
        r"const usageQuery = useQuery\(\{(.*?)\n  \}\)", text, "the usageQuery block", re.S)
    assert "[usageBoard || '', usageProfile || '']" in usage_block, (
        "the usage query key must carry the board/profile selection so a scope change refetches"
    )
    assert "if (usageBoard) params.push('board=' + encodeURIComponent(usageBoard))" in usage_block, (
        "the usage queryFn sends the board scope only when one is selected"
    )
    assert "if (usageProfile) params.push('usage_profile=' + encodeURIComponent(usageProfile))" in usage_block, (
        "the usage queryFn sends the profile scope under usage_profile (not the gateway's reserved ?profile= scope key) only when one is selected"
    )


def test_usage_table_stacks_on_narrow_screens():
    # 모바일 스택: 사용 테이블도 프로필 행과 같은 패턴 — 899px 이하에서 헤드
    # 행을 숨기고 셀 라벨(hkc-usage-cell-label)을 인라인 표시한다. 라벨은
    # 새 로케일 키 없이 기존 로컬라이즈된 column.label을 재사용한다.
    text = _text()
    table_block = _match_group(r"function UsageTable\(props\) \{(.*?)\n\}", text, "the UsageTable function", re.S)
    assert "'max-[899px]:hidden'" in table_block, "the usage head hides at the compact breakpoint"
    assert "hkc-usage-cell-label hidden max-[899px]:inline" in table_block, (
        "cell labels stay hidden on desktop and show inline when rows stack"
    )
    assert "max-[899px]:flex-col" in table_block, "usage rows stack into one column at the compact breakpoint"


def test_language_selector_is_page_local():
    # 언어 셀렉터(issue #32): 데스크톱 SDK에 플러그인용 로케일 세터가 없다 —
    # ctx.i18n은 register/t/onLocaleChange/registerAppLocale뿐이고
    # host.settings에 display.language 키가 없으며 앱 내부 세터를 쓰면 페이지가
    # 아니라 앱 전체 언어가 바뀐다. 그래서 선택은 이 페이지 상태만 바꾸는 로컬
    # 번역기로만 동작해야 한다(레거시 하프의 페이지 범위 미러).
    text = _text()
    options_block = _match_group(
        r"const NATIVE_LANGUAGES = \[(.*?)\n\]", text, "the NATIVE_LANGUAGES array", re.S)
    assert re.findall(r"value: '(\w+)'", options_block) == ["ko", "zh", "ja", "en"], (
        "the selector must offer the same four choices in the legacy order"
    )
    select_block = _match_group(
        r"id: 'hkc-desktop-language',(.*?)\n\s+\}\),", text, "the language <select>", re.S)
    assert "value: locale," in select_block, (
        "the select binds to the page-local locale state, never an app-wide one"
    )
    assert "chooseLocale(event.target.value)" in select_block, (
        "picking a language goes through the page-local handler"
    )
    # 페이지 로컬 상태만: SDK 로케일 훅도 앱 전역 세터도 쓰지 않는다. setPageLocale는
    # 의도적 개명이라 — setLocale과 문자열이 겹치면 '페이지 범위' 계약을 오해한다.
    assert "usePluginI18n" not in text, (
        "the desktop half renders through its local translator over LOCALES"
    )
    assert not re.search(r"\bsetLocale\s*\(", text), (
        "an app-wide setLocale would rewrite the whole app's language — page scope only"
    )
    assert "setPageLocale(" in text, "the page-local setter must stay wired to chooseLocale"


def test_locale_choice_persists_through_ctx_storage():
    # 영속: 선택은 ctx.storage의 'locale' 키로 읽고 저장한다. 이 도어는 이미
    # 플러그인 네임스페이스로 격리돼 있어 레거시 전역 localStorage 키처럼 접두어가
    # 필요 없다. 저장이 던지면(프라이빗 모드 등) 이 페이지에서만 유효함을 알린다.
    text = _text()
    assert "const LOCALE_STORAGE_KEY = 'locale'" in text, (
        "the persisted pick lives under one namespaced key"
    )
    stored_read = _match_group(
        r"function readStoredLocale\(ctx\) \{(.*?)\n\}", text, "the readStoredLocale function", re.S)
    assert "ctx.storage.get(LOCALE_STORAGE_KEY, null)" in stored_read, (
        "the initial locale resolves from ctx.storage before host/browser"
    )
    choose = _match_group(
        r"const chooseLocale = function \(nextLocale\) \{(.*?)\n  \}", text, "the chooseLocale handler", re.S)
    assert "ctx.storage.set(LOCALE_STORAGE_KEY, safeLocale)" in choose, (
        "a successful pick persists through ctx.storage"
    )
    assert "setLocaleFeedback('savedForNextVisit')" in choose, (
        "a persisted pick reports that the next visit starts from it"
    )
    assert "setLocaleFeedback('pageOnly')" in choose, (
        "a throwing storage door degrades to page-only instead of failing silently"
    )


def test_tab_row_wraps_and_keeps_the_selector_out_of_the_tablist():
    # 탭 행 구조(리뷰): 바깥 컨테이너가 flex-wrap으로 좁은 화면에서 줄바꿈하고,
    # 안쪽 role=tablist는 탭 버튼만 감싸며(min-w-0), 언어 셀렉터는 그 형제로
    # 분리된다 — ARIA 시맨틱과 우측 정렬(ml-auto)을 모두 살린 채로.
    text = _text()
    page = _match_group(
        r"function CapacityPage\(props\) \{(.*?)\n\}\n", text, "the CapacityPage function", re.S)

    def indent_of(index: int) -> int:
        """오프셋이 속한 라인의 선행 공백 수. 탭리스트 콜과 셀렉터 라벨 콜이 같은
        들여쓰기 깊이면 같은 컨테이너의 형제다(셀렉터가 tablist 조상이 아님)."""
        line_start = page.rindex("\n", 0, index) + 1
        return index - line_start

    tablist_at = page.index("role: 'tablist'")
    # 형제 판정과 구간 검사는 둘 다 '요소 시작 콜'을 기준으로 한다 — htmlFor처럼
    # 요소 내부 속성은 그 자기 콜보다 뒤에 나와서, 그걸 기준점으로 쓰면 라벨이
    # 자기 앞구간으로 새어 들어온다(두 번째 시도가 이 순서를 놓쳤다).
    tablist_open = page.rindex("jsx('div', {", 0, tablist_at)
    label_open = page.rindex(
        "jsxs('label', {", 0, page.index("htmlFor: 'hkc-desktop-language'"))
    assert tablist_open < label_open, (
        "the language selector is a sibling that follows the tablist inside the row"
    )
    between = page[tablist_at:label_open]
    assert "TAB_VIEWS.map" in between, "role=tablist wraps the tab buttons themselves"
    assert "jsx('select'" not in between and "jsxs('label'" not in between, (
        "no select or label element joins the tablist — ARIA tabs stay exactly three"
    )
    assert indent_of(tablist_open) == indent_of(label_open), (
        "the selector must sit beside the tablist at the same depth, never inside it"
    )
    inner_class = _match_group(
        r"className: '(flex[^']*min-w-0[^']*)',\s*\n\s*role: 'tablist'", page, "the tablist class")
    assert "flex-wrap" in inner_class and "min-w-0" in inner_class, (
        "the tab group shrinks and wraps on its own instead of pushing the selector out"
    )
    row_region = page[:tablist_at]
    row_class = re.findall(r"className: '(flex[^']*border-b[^']*)'", row_region)[-1]
    assert "flex-wrap" in row_class, (
        "the tab-row container wraps on narrow panels instead of overflowing or squashing"
    )


def test_only_plugin_js_ships_in_desktop_folder():
    # The loader writes .hermes-package.json / .hermes-origin.json when it
    # publishes the half; a marker shipped in the repository would claim
    # another package's agent half (desktop_plugin_halves refuses it).
    names = sorted(child.name for child in (_ROOT / "desktop").iterdir())
    assert names == ["plugin.js"], f"desktop/ must ship only plugin.js; found {names}"


def test_no_direct_network_or_local_details():
    text = _text()
    assert not re.search(r"\bfetch\(|XMLHttpRequest|https?://", text), (
        "the only network door is ctx.rest (plugin-namespace scoped)"
    )
    assert not re.search(r"/opt/|/ws/|/home/|/Users/|[A-Za-z]:\\", text), (
        "no local environment paths in a tracked file"
    )
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text), (
        "no IP literals in a tracked file"
    )
    assert not re.search(r"ghp_[A-Za-z0-9]|github_pat_|sk-[A-Za-z0-9]{8}", text), (
        "no credential shapes in a tracked file"
    )
    assert "antigravity" not in text.lower(), (
        "third-party adapter names stay out of runtime code (repo invariants rule)"
    )
