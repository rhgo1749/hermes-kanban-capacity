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
    assert {"/limits", "/usage", "/outcomes"} <= called, (
        "the views read /limits (capacity+settings), /usage (usage report), and /outcomes (structured outcomes)"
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


def test_outcomes_query_and_honesty_contract():
    text = _text()
    tabs_block = _match_group(r"const TAB_VIEWS = \[(.*?)\n\]", text, "TAB_VIEWS", re.S)
    assert re.findall(r"id: '([^']+)'", tabs_block) == ["capacity", "usage", "outcomes", "settings"], (
        "outcomes lives on its own tab separate from token usage"
    )
    outcomes_block = _match_group(
        r"const outcomesQuery = useQuery\(\{(.*?)\n  \}\)", text, "the outcomesQuery block", re.S)
    assert "[usageBoard || '', usageProfile || '']" in outcomes_block, (
        "the outcomes query key must carry the board/profile selection so a scope change refetches"
    )
    assert "if (usageBoard) params.push('board=' + encodeURIComponent(usageBoard))" in outcomes_block
    assert "if (usageProfile) params.push('usage_profile=' + encodeURIComponent(usageProfile))" in outcomes_block
    assert "ctx.rest('/outcomes'" in outcomes_block
    assert "enabled: view === 'outcomes'" in outcomes_block

    scopes_block = _match_group(
        r"const scopesQuery = useQuery\(\{(.*?)\n  \}\)", text, "the scopesQuery block", re.S)
    assert "enabled: view === 'usage' || view === 'outcomes'" in scopes_block

    usage_branch = _match_group(
        r"else if \(view === 'usage'\) \{\n    body =(.*?)\n  \} else if \(view === 'outcomes'\)",
        text, "the usage view branch", re.S,
    )
    assert "jsx(UsageView," in usage_branch
    assert "jsx(OutcomesView," not in usage_branch

    outcomes_branch = _match_group(
        r"else if \(view === 'outcomes'\) \{\n    body =(.*?)\n  \} else if \(!data",
        text, "the outcomes view branch", re.S,
    )
    assert "jsx(OutcomesView," in outcomes_branch
    assert "jsx(UsagePeriodControls," in outcomes_branch
    assert "jsx(UsageScopeControls," in outcomes_branch
    assert "jsx(UsagePurgePanel," not in outcomes_branch

    # Event kinds mirror local_outcomes.py EVENT_KINDS verbatim.
    engine_src = (_ROOT / "local_outcomes.py").read_text(encoding="utf-8")
    engine_events = _match_group(r"EVENT_KINDS = \((.*?)\n\)", engine_src, "EVENT_KINDS", re.S)
    plugin_events = _match_group(r"const OUTCOME_EVENT_KINDS = \[(.*?)\n\]", text, "OUTCOME_EVENT_KINDS", re.S)
    assert re.findall(r"'([^']+)'", plugin_events) == re.findall(r'"([^"]+)"', engine_events)

    # Decimal averages reject booleans, NaN, Infinity, and negatives.
    dec_fn = _match_group(r"function decimalText\(value, unobserved\) \{(.*?)\n\}", text, "decimalText", re.S)
    assert "typeof value === 'number' && Number.isFinite(value) && value >= 0" in dec_fn

    # OutcomesView handles null/partial/profile-filtered events without fabricating zeroes.
    view_fn = _match_group(r"function OutcomesView\(props\) \{(.*?)\n\}\n", text, "OutcomesView", re.S)
    assert "partial_task_events" in view_fn
    assert "profile_filter_unsupported" in view_fn
    assert "outcomesEventsUnavailable" in view_fn
    assert "outcomesUnavailableTitle" in view_fn


def test_usage_period_preset_controls():
    # Issue #37 (desktop half): the preset select sits immediately left of
    # Apply, offers exactly 1/7/30 days plus Custom, and a preset syncs the
    # drafts and sets the window (the query key refetches). Manual Apply
    # falls back to 'custom'. Runtime behaviour is pinned by the jsdom suite
    # for the legacy half; this pins the mirrored desktop wiring.
    text = _text()
    presets = _match_group(
        r"const USAGE_PERIOD_PRESETS = \[(.*?)\n\]", text, "the preset array", re.S)
    assert re.findall(r"value: '([^']+)'", presets) == ["1", "7", "30", "custom"]
    assert re.findall(r"days: (\d+)", presets) == ["1", "7", "30"]
    rolling = _match_group(
        r"function rollingPeriodWindow\(days\) \{(.*?)\n\}", text, "rollingPeriodWindow", re.S)
    assert "days * 24 * 60 * 60 * 1000" in rolling, "presets are rolling windows ending now"
    controls = _match_group(
        r"function UsagePeriodControls\(props\) \{(.*?)\n\}\n", text, "UsagePeriodControls", re.S)
    assert "id: 'hkc-desktop-usage-preset'" in controls
    assert controls.index("hkc-desktop-usage-preset") < controls.index("usagePeriodApply"), (
        "the preset select renders immediately left of the Apply button"
    )
    assert "'flex flex-wrap items-end gap-2'" in controls, "the toolbar wraps on narrow panels"
    assert "max-w-full" in controls, "the preset select cannot overflow its wrapping toolbar"
    assert "preset: usagePreset" in text and "onPreset: chooseUsagePreset" in text
    choose = _match_group(
        r"const chooseUsagePreset = function \(value\) \{(.*?)\n  \}", text, "chooseUsagePreset", re.S)
    assert "rollingPeriodWindow(preset.days)" in choose
    assert "setUsageFrom(window.since)" in choose and "setUsageTo(window.until)" in choose
    assert "applyUsageWindowValues(window, value)" in choose, (
        "a preset sets the window immediately — the query key refetches /usage"
    )
    apply_values = _match_group(
        r"const applyUsageWindowValues = function \(next, preset\) \{(.*?)\n  \}",
        text, "applyUsageWindowValues", re.S)
    assert "setUsagePreset(preset)" in apply_values
    apply_fn = _match_group(
        r"const applyUsageWindow = function \(\) \{(.*?)\n  \}", text, "applyUsageWindow", re.S)
    assert "'custom'" in apply_fn, "manual Apply falls back to Custom"
    assert "const [usagePreset, setUsagePreset] = useState('custom')" in text


def test_purge_confirmation_parity_with_legacy_half():
    # Issue #43 (desktop half): mirrors the legacy dashboard's purge
    # confirmation contract — the captured scope is displayed, unapplied
    # date edits warn and block Confirm, and a synchronous in-flight ref
    # guards same-tick double submission. Runtime behaviour is pinned by
    # the jsdom suite for the legacy half; this pins the mirrored wiring.
    text = _text()
    assert text.count("usagePurgeUnapplied:") == 4, "unapplied-edit copy in all four locales"
    assert "const unappliedWindow =" in text
    assert "unapplied: unappliedWindow" in text and "scope: purgeScope" in text
    assert "const purgeInFlightRef = useRef(false)" in text
    assert "if (purgeInFlightRef.current) return" in text
    assert "if (confirm && !purgeScope) return" in text
    assert "purgeInFlightRef.current = true" in text
    assert "purgeInFlightRef.current = false" in text
    panel = _match_group(r"function UsagePurgePanel\(props\) \{(.*?)\n\}\n", text, "UsagePurgePanel", re.S)
    assert "props.unapplied" in panel and "props.scope" in panel
    assert "disabled: props.busy || props.unapplied" in panel, "Confirm is blocked while edits are unapplied"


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


def test_language_selector_sits_in_the_header_away_from_the_tab_row():
    # 배치(리뷰 2차): 언어 셀렉터는 상단 헤더 우측 툴바에서 새로고침 버튼(ActionButton)
    # 왼쪽에 나란히 놓이고, 탭 행은 role=tablist 자체가 탭 3개만 담는 단일 행이다. 헤더와
    # 툴바 모두 좁은 폭에서 줄바꿈하고(items-center) 셀렉터/버튼이 한 줄로 정렬된다.
    text = _text()
    page = _match_group(
        r"function CapacityPage\(props\) \{(.*?)\n\}\n", text, "the CapacityPage function", re.S)

    # 시퀀스 계약: 헤더 시작 → 라벨 콜 → 셀렉터 id → 새로고침 버튼. 요소 내부 속성
    # (htmlFor 등)을 기준점으로 쓰면 자기 콜보다 뒤에 나오므로 판정이 새어 나간다 —
    # 항상 '요소 시작 콜'로 잡는다.
    header_at = page.index("jsxs('header', {")
    label_open = page.rindex(
        "jsxs('label', {", 0, page.index("htmlFor: 'hkc-desktop-language'"))
    select_at = page.index("id: 'hkc-desktop-language'", label_open)
    refresh_at = page.index("ActionButton, { onClick: refresh", select_at)

    row_at = page.index("border-b border-(--ui-border)")
    assert header_at < label_open < select_at < refresh_at < row_at, (
        "the selector lives in the header toolbar, immediately left of Refresh — and before "
        "the tab row, so moving it back into the tabs cannot pass silently"
    )

    # 헤더와 툴바가 좁은 폭에서 겹치지 않게 나눈다 — 제목/부제가 내려와도 정렬 유지.
    header_class = _match_group(
        r"jsxs\('header', \{ className: '([^']*)'", page, "the header class")
    assert "flex-wrap" in header_class and "items-center" in header_class, (
        "the header wraps on narrow panels instead of letting the title collide with the toolbar"
    )
    toolbar_open = page.rindex("jsxs('div', {", 0, label_open)
    toolbar_class = _match_group(
        r"className: '([^']*)'", page[toolbar_open:], "the header toolbar class")
    assert "flex-wrap" in toolbar_class and "items-center" in toolbar_class, (
        "the selector/refresh toolbar wraps and keeps both controls vertically centred"
    )

    # 탭 행은 단일 요소가 곧 role=tablist다 — 셀렉터를 헤더로 옮긴 뒤 이중 구조는 불필요.
    row_at = page.index("border-b border-(--ui-border)")
    body_at = page.index("flex min-h-0 flex-1 flex-col", row_at)
    row_region = page[row_at:body_at]
    assert "role: 'tablist'" in row_region and "TAB_VIEWS.map" in row_region, (
        "the tab row is itself the role=tablist element wrapping exactly the three tabs"
    )
    assert "jsx('select'" not in row_region and "jsxs('label'" not in row_region, (
        "no select or label joins the tab row — it holds only the three tab buttons"
    )

    # 수직 정렬 근거: ActionButton이 py-1 + leading-4 라인박스를 쓰므로 셀렉터도 같은
    # 값이어야 툴바에서 높이·정렬이 어긋나지 않는다(크로스액시스 중앙 정렬만으로는
    # 텍스트 베이스라인 차이를 못 메운다).
    select_class = _match_group(
        r"id: 'hkc-desktop-language',.*?className: '([^']*)'", page, "the selector class", re.S)
    assert "py-1" in select_class and "leading-4" in select_class, (
        "the selector matches the refresh button's py-1 + leading line box so both controls align"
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
