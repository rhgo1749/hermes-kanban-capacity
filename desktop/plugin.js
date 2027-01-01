/**
 * Desktop Plugin SDK half of the hermes-kanban-capacity unified package.
 *
 * Surfaces and the migration boundary (issue #17):
 *
 * - Hermes >= 1.0 — gateway Webapp and Hermes Desktop (redesigned frontend):
 *   THIS file is the native surface. It registers the workspace page at
 *   /hermes-kanban-capacity (ROUTES_AREA) plus its sidebar/rail nav row
 *   (SIDEBAR_NAV_AREA). The loader publishes desktop/ into the app-level
 *   desktop-plugins root, and the half stays OPT-IN until the user enables it
 *   once in Capabilities -> Plugins (the same gate shape as the Python half's
 *   plugins.enabled entry).
 * - Hermes >= 0.23.5 — legacy standalone dashboard / pre-redesign frontend:
 *   dashboard/manifest.json + dashboard/dist/index.js render the same product
 *   there. This half is inert on those cores: the desktop-halves mechanism
 *   does not exist below 1.0, so nothing reads this file. Both halves ship
 *   side by side on purpose — one folder, one install, one version.
 * - Backend: the SAME dashboard/plugin_api.py router the legacy bundle uses,
 *   reached through ctx.rest (scoped by construction to this plugin's own API
 *   namespace). No second backend, no duplicate aggregation, no core
 *   overrides, no new credential surface.
 *
 * Semantics contract (identical to the legacy bundle and dashboard/plugin_api.py):
 * saved-vs-effective stay separate; an unknown effective renders "unavailable",
 * never zero and never a fabricated number; save notes key on the key class
 * plus the loaded payload's live_caps regime flag — never on a pre-save row's
 * chip state; the timing keys (dispatch interval, failure limit, stale
 * timeout) keep restart wording in every regime because they are boot-loaded
 * even on a live-cap core.
 *
 * Plain ESM loaded uncompiled: jsx() calls, not JSX syntax. The only
 * importable specifiers are @hermes/plugin-sdk, react and react/jsx-runtime.
 */

import {
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  StatusDot,
  cn,
  useI18n,
  useMutation,
  useQuery,
  useQueryClient,
} from '@hermes/plugin-sdk'
import { Fragment, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'hermes-kanban-capacity'
const ROUTE = '/hermes-kanban-capacity'

/** Mirror of dashboard/plugin_api.py LIVE_CAP_KEYS — the three concurrency
 *  caps a v0.23.6+ dispatcher re-reads every tick. Tripwired against the
 *  backend by tests/test_desktop_plugin_half.py. The timing keys are
 *  deliberately absent: they are boot-loaded in every supported version. */
const LIVE_CAP_KEYS = [
  'kanban.max_in_progress',
  'kanban.max_in_progress_per_profile',
  'kanban.max_spawn',
]

const POOL_KEY_PREFIX = 'kanban.worker_resources.'

/** Mirror of the plugin API's pool key shape; a write must never CREATE a pool. */
const POOL_KEY_RE = /^kanban\.worker_resources\.([A-Za-z0-9][A-Za-z0-9._-]{0,63})\.capacity$/

const LIMITS_QUERY_KEY = [ID, 'limits']
const USAGE_QUERY_KEY = [ID, 'usage']
const OUTCOMES_QUERY_KEY = [ID, 'outcomes']
const USAGE_SCOPES_QUERY_KEY = [ID, 'usage-scopes']

/** Mirror of local_outcomes.py EVENT_KINDS — stock task_events.kind literals. */
const OUTCOME_EVENT_KINDS = [
  'changes_requested',
  'review_reopened',
  'blocked',
  'crashed',
  'worker_lost',
  'protocol_violation',
  'block_loop_detected',
]

/** One spec drives the view switch (desktop adds a dedicated outcomes tab). */
const TAB_VIEWS = [
  { id: 'capacity', labelKey: 'capacityTab' },
  { id: 'usage', labelKey: 'usageTab' },
  { id: 'outcomes', labelKey: 'outcomesTab' },
  { id: 'settings', labelKey: 'settingsTab' },
]

// Issue #27: 언어 셀렉터 옵션 — 레거시 하프(dashboard/dist/index.js)의
// NATIVE_LANGUAGES와 값·순서 1:1. 두 서피스가 같은 선택지를 말하게 하는 것이
// 목적이며, endonym(한국어/中文/日本語/English)은 로케일 번들 키가 아니라 고정
// 라벨이라 키 패리티 테스트(t() 리터럴 검사)에 걸리지 않는다.
const NATIVE_LANGUAGES = [
  { value: 'ko', label: '한국어' },
  { value: 'zh', label: '中文' },
  { value: 'ja', label: '日本語' },
  { value: 'en', label: 'English' },
]

// 페이지 로컬 언어 선택의 영속 키. ctx.storage는 이미 플러그인 네임스페이스로
// 격리되므로 레거시 전역 localStorage 키('hermes-kanban-capacity.locale')처럼
// 접두어가 필요 없다 — 저장 가능 여부는 chooseLocale이 try/catch로 판정한다.
const LOCALE_STORAGE_KEY = 'locale'

// Mirror of the plugin API's KEY_MINIMUMS: the stale timeout's 0 is a real
// value ("disable stale detection"); every other key floors at 1.
function keyMinimum(key) {
  return key === 'kanban.dispatch_stale_timeout_seconds' ? 0 : 1
}

// Locale bundles registered through ctx.i18n — the copy mirrors the legacy
// dashboard bundle 1:1 so both surfaces speak the same product language. The
// SDK's t() passes arguments positionally, so the legacy {placeholder} strings
// became interpolator functions. Parameter order follows the EN placeholder
// order in EVERY locale: a translation may reorder its sentence, never its
// parameters — callers pass positionally (tests pin this contract).
const LOCALES = {
  en: {
    pageTitle: "Kanban Capacity",
    subtitle: "Usage first. Saved limits, restart requirements, and pool enforcement status.",
    language: "Language",
    refresh: "Refresh",
    refreshing: "Refreshing…",
    savedForNextVisit: "Saved for next visit",
    pageOnly: "This page only",
    globalSection: "Global running usage",
    savedCap: "Saved cap",
    usageMetric: (used, capacity) => `${used} used of ${capacity}`,
    capacityUnavailableUsage: (used) => `${used} used; capacity unavailable`,
    zeroCapacityUsage: (used) => `${used} used; capacity 0`,
    poolsSection: "Worker pool usage",
    profilesSection: "Per-profile running usage",
    settingsSection: "Settings",
    saved: "Saved",
    effective: "Effective",
    effectiveUnavailable: "Effective unavailable",
    restartRequired: "Restart required",
    restartBanner: (titles) => `A Gateway restart is required for these saved values: ${titles}`,
    poolCapacity: "Worker pool capacity",
    settingPoolLocal: "Local worker pool capacity",
    settingPoolCloud: "Cloud worker pool capacity",
    profile: "Profile",
    running: "Running",
    used: "Used",
    capacity: "Capacity",
    unavailable: "Unavailable",
    unset: "Unset",
    overCapacity: "Over capacity",
    noPools: "No worker resource pools configured.",
    poolUsageUnavailable: "Pool usage is unavailable.",
    noProfiles: "No profiles are currently running.",
    profileUsageUnavailable: "Profile usage is unavailable.",
    loading: "Loading limits…",
    loadFailed: "Limits could not be loaded.",
    retry: "Retry",
    staleRefresh: "Refresh failed; showing the last loaded values.",
    settingGlobal: "Global concurrency limit",
    settingPerProfile: "Per-profile concurrency limit",
    settingSpawn: "Per-board concurrency cap",
    settingPool: "Worker pool capacity",
    globalHint: "Total workers running at once across every board on this host. When unset, Core applies the memory-derived default shown below.",
    perProfileHint: "How many workers a single profile may run at the same time.",
    spawnHint: "How many workers one board may run at the same time - workers already running count against this cap. It is NOT a per-tick batch size; the host-wide cap limits all boards together.",
    poolHintLocal: "[local] when a gateway-side admission adapter is installed, these pools bound concurrent workers on host hardware (RAM/GPU): profiles whose active model runs on this machine claim from them.",
    poolHintCloud: "[cloud] when a gateway-side admission adapter is installed, these pools bound API quota and cost: profiles on cloud model providers claim from them. A profile moves between pools when its active model config changes.",
    enforcementVerified: (count) => `Enforcement verified — ${count} live gateway adapter(s)`,
    enforcementDegraded: "Enforcement degraded — check adapter markers/logs",
    enforcementDisabled: "Enforcement disabled — adapter configuration error",
    enforcementUnverified: "Enforcement unverified — no live gateway adapter observed",
    settingInterval: "Dispatch interval (seconds)",
    settingFailureLimit: "Consecutive failure limit",
    settingStaleTimeout: "Stale reclaim timeout (seconds)",
    intervalHint: "How often the dispatcher wakes to claim ready tasks, in seconds. Minimum 1.",
    failureLimitHint: "Consecutive non-success attempts after which a task's breaker trips.",
    staleTimeoutHint: "A running task longer than this without heartbeat is treated as stale and reclaimed. 0 disables stale detection.",
    inputHint: "Enter an integer of 1 or greater.",
    inputHintZero: "Enter an integer of 0 or greater. 0 disables stale detection.",
    save: "Save",
    saving: "Saving…",
    discard: "Discard",
    validationInteger: "Enter an integer of 1 or greater.",
    validationIntegerZero: "Enter an integer of 0 or greater.",
    validationDifferent: "Enter a value different from the saved value.",
    savePoolSuccess: "Saved to config. Enforcement requires a gateway-side adapter — see the enforcement status on the pool card.",
    saveRestartSuccess: "Saved. A Gateway restart is required for this value to apply.",
    saveLiveCapSuccess: "Saved. Core re-reads this cap on every dispatcher tick and applies it without a Gateway restart.",
    saveErrorAuth: "Authentication is required to save this setting.",
    saveErrorForbidden: "The dashboard identity is not authorized to save this setting.",
    saveErrorManaged: "Configuration is externally managed, so this setting cannot be saved here.",
    saveErrorRejected: "The setting was rejected. Check the value and try again.",
    saveErrorGeneric: "The setting could not be saved.",
    loadError: "The limits could not be refreshed.",
    networkError: "The network request failed. Check the connection and retry.",
    technicalDetails: "Technical details (server text)",
    saveFor: (setting) => `Save ${setting}`,
    newValueFor: (setting) => `New value for ${setting}`,
    gaugeLabel: (used, capacity) => `Usage: ${used} of ${capacity}`,
    waitingLabel: "Waiting",
    waitingForWorkers: (count) => `${count} waiting for a worker`,
    defaultWhenUnset: (value) => `Unset default (derived from host memory): ${value}`,
    currentStatus: "Current saved and effective status",
    retryLoad: "Retry loading limits",
    capacityTab: "Capacity",
    usageTab: "Usage",
    outcomesTab: "Outcomes",
    settingsTab: "Settings",
    usageWindowFull: "full history",
    usageWindowSince: (when) => `since ${when}`,
    usageRunsLabel: "runs",
    usageObservedLabel: "observed",
    usageUnobservedLabel: "unobserved",
    usageProcessedLabel: "Processed tokens",
    usageReadLabel: "read",
    usageWriteLabel: "write",
    usageUnobservedValue: "unobserved",
    usagePartialTitle: "Partial aggregation: unobserved usage is not zero.",
    usageReasonPrefix: (reason, count) => `Unobserved reason: ${reason} × ${count}`,
    usageByProfileSection: "By profile",
    usageByModelSection: "By model",
    usageByBoardSection: "By board",
    usageProfileColumn: "Profile",
    usageModelColumn: "Model",
    usageBoardColumn: "Board",
    usageReadColumn: "Read",
    usageWriteColumn: "Write",
    usageCacheColumn: "Cache hit",
    usageRunsColumn: "Runs",
    usageObservedColumn: "Observed / runs",
    usageCacheUnknown: "unknown",
    usageCacheEstimate: "unknown (estimate)",
    usageCacheBelowOne: "<1%",
    usageUnavailableTitle: "The usage report source was unavailable; missing data is not zero.",
    usageNoModels: "No model observations in this window.",
    usageNoProfiles: "No profile activity in this window.",
    usageNoBoards: "No boards reported runs in this window.",
    usageLoadFailed: "Usage report failed to load",
    retryUsage: "Retry loading usage",
    usagePeriodFrom: "From",
    usagePeriodTo: "To",
    usagePeriodApply: "Apply window",
    usagePeriodPreset: "Period",
    usagePeriodLast1Day: "Last 1 day",
    usagePeriodLast7Days: "Last 7 days",
    usagePeriodLast30Days: "Last 30 days",
    usagePeriodCustom: "Custom",
    usageScopeBoard: "Board",
    usageScopeProfile: "Profile",
    usageScopeAll: "All",
    usagePurge: "Purge usage",
    usagePurgeConfirm: "Confirm purge",
    usagePurgeWould: (runs, profiles) => `Would purge ${runs} runs — profiles: ${profiles}`,
    usagePurgeDone: (runs, profiles) => `Purged ${runs} runs — profiles: ${profiles}`,
    usagePurgeNoProfiles: "none",
    usagePurgeUnapplied: "Unapplied date edits are not in this purge — press Apply window first.",
    outcomesSection: "Structured outcomes",
    outcomesLoadFailed: "Outcomes report failed to load",
    retryOutcomes: "Retry loading outcomes",
    outcomesUnavailableTitle: "The outcomes report source was unavailable; missing data is not zero.",
    outcomesLinkedLabel: "linked",
    outcomesUnlinkedLabel: "unlinked",
    outcomesAvgDurationLabel: "avg duration (s)",
    outcomesAvgToolsLabel: "avg tools",
    outcomesPartialTitle: "Partial outcomes: unlinked runs are excluded from model rows and unobserved values are not zero.",
    outcomesCaveat: "Structured columns and stock task_events.kind counts only; task prose is never parsed.",
    outcomesEventsSection: "Board events",
    outcomesEventsPartial: "Some boards lack task_events; counts reflect only boards where the table exists.",
    outcomesEventsUnavailable: "Board events are unavailable for this source.",
    outcomesEventsProfileUnsupported: "Board events are unavailable when filtered by profile (task_events carries no profile column).",
    outcomesEventColumn: "Event",
    outcomesCountColumn: "Count",
    outcomesByProfileSection: "Outcomes by profile",
    outcomesByModelSection: "Outcomes by model",
    outcomesByBoardSection: "Outcomes by board",
    outcomesStatusTripleColumn: "Done / Blocked / Crashed",
    outcomesAvgDurationColumn: "Avg (s)",
    outcomesAvgToolsColumn: "Avg tools",
    outcomesLinkedColumn: "Linked",
    outcomesLinkedOfRunsColumn: "Linked / runs",
    outcomesNoProfiles: "No profile outcomes in this window.",
    outcomesNoModels: "No linked model outcomes in this window.",
    outcomesNoBoards: "No board outcomes in this window.",
  },
  ko: {
    pageTitle: "Kanban Capacity",
    subtitle: "사용량을 먼저 확인하세요. 저장된 상한, 재시작 필요 여부, 풀 강제 상태를 구분합니다.",
    language: "언어",
    refresh: "새로고침",
    refreshing: "새로고침 중…",
    savedForNextVisit: "다음 방문을 위해 저장됨",
    pageOnly: "이 페이지에서만",
    globalSection: "전체 실행 사용량",
    savedCap: "저장된 한도",
    usageMetric: (used, capacity) => `${capacity}개 중 ${used}개 사용`,
    capacityUnavailableUsage: (used) => `사용량 ${used}개 · 용량 확인 불가`,
    zeroCapacityUsage: (used) => `용량 0개 · ${used}개 사용`,
    poolsSection: "작업자 풀 사용량",
    profilesSection: "프로필별 실행 사용량",
    settingsSection: "설정",
    saved: "저장됨",
    effective: "적용 중",
    effectiveUnavailable: "적용 값 확인 불가",
    restartRequired: "재시작 필요",
    restartBanner: (titles) => `Gateway 재시작이 필요한 저장된 값: ${titles}`,
    poolCapacity: "작업자 풀 용량",
    settingPoolLocal: "로컬 작업자 풀 용량",
    settingPoolCloud: "클라우드 작업자 풀 용량",
    profile: "프로필",
    running: "실행 중",
    used: "사용량",
    capacity: "용량",
    unavailable: "사용 불가",
    unset: "설정되지 않음",
    overCapacity: "용량 초과",
    noPools: "설정된 작업자 리소스 풀이 없습니다.",
    poolUsageUnavailable: "풀 사용량을 확인할 수 없습니다.",
    noProfiles: "현재 실행 중인 프로필이 없습니다.",
    profileUsageUnavailable: "프로필 사용량을 확인할 수 없습니다.",
    loading: "제한을 불러오는 중…",
    loadFailed: "제한 정보를 불러오지 못했습니다.",
    retry: "다시 시도",
    staleRefresh: "새로고침에 실패했습니다. 마지막으로 불러온 값을 표시합니다.",
    settingGlobal: "전체 동시 실행 한도",
    settingPerProfile: "프로필별 동시 실행 한도",
    settingSpawn: "보드별 동시 실행 상한",
    settingPool: "작업자 풀 용량",
    globalHint: "이 호스트의 모든 보드를 합친 동시 실행 워커 총량. 미설정 시 아래에 표시되는 메모리 파생 기본값이 적용됩니다.",
    perProfileHint: "한 프로필이 동시에 실행할 수 있는 워커 수.",
    spawnHint: "한 보드가 동시에 실행할 수 있는 워커 수의 상한 — 이미 실행 중인 워커가 이 한도를 채웁니다. 틱당 배치 크기가 아닙니다. 전체 동시 실행 한도는 모든 보드를 합쳐 제한합니다.",
    poolHintLocal: "[local] 게이트웨이 측 어드미션 어댑터가 설치된 경우, 이 풀은 호스트 하드웨어(RAM/GPU)의 동시 작업자를 제한합니다. 활성 모델이 이 컴퓨터에서 실행되는 프로필이 이 풀에서 가져갑니다.",
    poolHintCloud: "[cloud] 게이트웨이 측 어드미션 어댑터가 설치된 경우, 이 풀은 API 쿼터와 비용을 제한합니다. 클라우드 모델 제공사를 쓰는 프로필이 이 풀에서 가져갑니다. 프로필은 활성 모델 구성이 바뀌면 풀을 옮깁니다.",
    enforcementVerified: (count) => `강제 확인됨 — 실행 중인 게이트웨이 어댑터 ${count}개`,
    enforcementDegraded: "강제 저하됨 — 어댑터 마커/로그를 확인하세요",
    enforcementDisabled: "강제 비활성 — 어댑터 설정 오류",
    enforcementUnverified: "강제 미검증 — 실행 중인 게이트웨이 어댑터 없음",
    settingInterval: "디스패처 주기(초)",
    settingFailureLimit: "연속 실패 한도",
    settingStaleTimeout: "중단 회수 시간(초)",
    intervalHint: "디스패처가 ready 작업을 가져오기 위해 깨어나는 주기(초). 최소 1.",
    failureLimitHint: "연속 비정상 종료 횟수가 이 값에 도달하면 작업의 차단기가 작동합니다.",
    staleTimeoutHint: "이 시간보다 길게 하트비트가 없는 실행 중 작업은 중단된 것으로 간주되어 회수됩니다. 0이면 중단 감지 비활성화.",
    inputHint: "1 이상의 정수를 입력하세요.",
    inputHintZero: "0 이상의 정수를 입력하세요. 0이면 중단 감지를 비활성화합니다.",
    save: "저장",
    saving: "저장 중…",
    discard: "취소",
    validationInteger: "1 이상의 정수를 입력하세요.",
    validationIntegerZero: "0 이상의 정수를 입력하세요.",
    validationDifferent: "저장된 값과 다른 값을 입력하세요.",
    savePoolSuccess: "설정에 저장했습니다. 강제는 게이트웨이 측 어댑터가 필요합니다 — 풀 카드의 강제 상태를 확인하세요.",
    saveRestartSuccess: "저장했습니다. 이 값을 적용하려면 Gateway를 재시작해야 합니다.",
    saveLiveCapSuccess: "저장했습니다. Core가 디스패처 틱마다 이 한도를 다시 읽어 Gateway 재시작 없이 적용합니다.",
    saveErrorAuth: "이 설정을 저장하려면 인증이 필요합니다.",
    saveErrorForbidden: "대시보드 신원에 이 설정을 저장할 권한이 없습니다.",
    saveErrorManaged: "설정이 외부에서 관리되므로 여기서 저장할 수 없습니다.",
    saveErrorRejected: "설정이 거부되었습니다. 값을 확인하고 다시 시도하세요.",
    saveErrorGeneric: "설정을 저장하지 못했습니다.",
    loadError: "제한 정보를 새로 불러오지 못했습니다.",
    networkError: "네트워크 요청에 실패했습니다. 연결을 확인하고 다시 시도하세요.",
    technicalDetails: "기술 세부 정보(서버 텍스트)",
    saveFor: (setting) => `${setting} 저장`,
    newValueFor: (setting) => `${setting} 새 값`,
    gaugeLabel: (used, capacity) => `사용량: ${capacity} 중 ${used}`,
    waitingLabel: "대기",
    waitingForWorkers: (count) => `워커 대기 ${count}건`,
    defaultWhenUnset: (value) => `미설정 시 기본값(호스트 메모리 파생): ${value}`,
    currentStatus: "현재 저장 및 적용 상태",
    retryLoad: "제한 정보 다시 불러오기",
    capacityTab: "수용량",
    usageTab: "사용량",
    outcomesTab: "성과 지표",
    settingsTab: "설정",
    usageWindowFull: "전체 이력",
    usageWindowSince: (when) => `${when} 이후`,
    usageRunsLabel: "실행",
    usageObservedLabel: "관측",
    usageUnobservedLabel: "미관측",
    usageProcessedLabel: "처리 토큰",
    usageReadLabel: "입력",
    usageWriteLabel: "출력",
    usageUnobservedValue: "미관측",
    usagePartialTitle: "부분 집계: 미관측 사용량은 0이 아닙니다.",
    usageReasonPrefix: (reason, count) => `미관측 사유: ${reason} × ${count}건`,
    usageByProfileSection: "프로필별",
    usageByModelSection: "모델별",
    usageByBoardSection: "보드별",
    usageProfileColumn: "프로필",
    usageModelColumn: "모델",
    usageBoardColumn: "보드",
    usageReadColumn: "입력",
    usageWriteColumn: "출력",
    usageCacheColumn: "캐시 적중",
    usageRunsColumn: "실행",
    usageObservedColumn: "관측 / 실행",
    usageCacheUnknown: "알 수 없음",
    usageCacheEstimate: "알 수 없음(추정)",
    usageCacheBelowOne: "1% 미만",
    usageUnavailableTitle: "사용량 보고 소스를 사용할 수 없습니다. 누락은 0이 아닙니다.",
    usageNoModels: "이 집계 기간에 모델 관측이 없습니다.",
    usageNoProfiles: "이 집계 기간에 프로필 활동이 없습니다.",
    usageNoBoards: "이 집계 기간에 실행을 보고한 보드가 없습니다.",
    usageLoadFailed: "사용량 보고 불러오기 실패",
    retryUsage: "사용량 다시 불러오기",
    usagePeriodFrom: "시작",
    usagePeriodTo: "끝",
    usagePeriodApply: "기간 적용",
    usagePeriodPreset: "기간",
    usagePeriodLast1Day: "최근 1일",
    usagePeriodLast7Days: "최근 7일",
    usagePeriodLast30Days: "최근 30일",
    usagePeriodCustom: "직접 입력",
    usageScopeBoard: "보드",
    usageScopeProfile: "프로필",
    usageScopeAll: "전체",
    usagePurge: "사용량 삭제",
    usagePurgeConfirm: "삭제 확정",
    usagePurgeWould: (runs, profiles) => `${runs}회 실행 삭제 예정 — 대상 프로필: ${profiles}`,
    usagePurgeDone: (runs, profiles) => `${runs}회 실행 삭제 완료 — 대상 프로필: ${profiles}`,
    usagePurgeNoProfiles: "없음",
    usagePurgeUnapplied: "적용하지 않은 날짜 변경은 이 삭제에 반영되지 않습니다 — 먼저 기간 적용을 누르세요.",
    outcomesSection: "구조화 성과 지표",
    outcomesLoadFailed: "성과 지표 불러오기 실패",
    retryOutcomes: "성과 지표 다시 불러오기",
    outcomesUnavailableTitle: "성과 지표 소스를 사용할 수 없습니다. 누락은 0이 아닙니다.",
    outcomesLinkedLabel: "연결됨",
    outcomesUnlinkedLabel: "미연결",
    outcomesAvgDurationLabel: "평균 소요(초)",
    outcomesAvgToolsLabel: "평균 도구 호출",
    outcomesPartialTitle: "부분 집계: 미연결 실행은 모델별 집계에서 제외되며 미관측 값은 0이 아닙니다.",
    outcomesCaveat: "구조화 컬럼과 기본 task_events.kind 건수만 집계합니다. 작업 본문 텍스트는 파싱하지 않습니다.",
    outcomesEventsSection: "보드 이벤트",
    outcomesEventsPartial: "일부 보드에 task_events가 없어 테이블이 있는 보드만 합산했습니다.",
    outcomesEventsUnavailable: "이 소스에서 보드 이벤트를 확인할 수 없습니다.",
    outcomesEventsProfileUnsupported: "프로필 필터 적용 시 보드 이벤트는 제공되지 않습니다(task_events에 프로필 컬럼 없음).",
    outcomesEventColumn: "이벤트",
    outcomesCountColumn: "건수",
    outcomesByProfileSection: "프로필별 성과",
    outcomesByModelSection: "모델별 성과",
    outcomesByBoardSection: "보드별 성과",
    outcomesStatusTripleColumn: "완료 / 차단 / 크래시",
    outcomesAvgDurationColumn: "평균(초)",
    outcomesAvgToolsColumn: "평균 도구",
    outcomesLinkedColumn: "연결 실행",
    outcomesLinkedOfRunsColumn: "연결 / 실행",
    outcomesNoProfiles: "이 집계 기간에 프로필 성과가 없습니다.",
    outcomesNoModels: "이 집계 기간에 연결된 모델 성과가 없습니다.",
    outcomesNoBoards: "이 집계 기간에 보드 성과가 없습니다.",
  },
  zh: {
    pageTitle: "Kanban Capacity",
    subtitle: "优先查看用量。查看已保存上限、重启要求与池强制状态。",
    language: "语言",
    refresh: "刷新",
    refreshing: "正在刷新…",
    savedForNextVisit: "已保存，供下次访问使用",
    pageOnly: "仅此页面",
    globalSection: "全局运行用量",
    savedCap: "已保存上限",
    usageMetric: (used, capacity) => `已使用 ${used} / ${capacity}`,
    capacityUnavailableUsage: (used) => `已用 ${used}；容量不可用`,
    zeroCapacityUsage: (used) => `容量为 0；已用 ${used}`,
    poolsSection: "工作器池用量",
    profilesSection: "按配置档查看运行用量",
    settingsSection: "设置",
    saved: "已保存",
    effective: "当前生效",
    effectiveUnavailable: "生效值不可用",
    restartRequired: "需要重启",
    restartBanner: (titles) => `需要重启 Gateway 才能生效的已保存值：${titles}`,
    poolCapacity: "工作器池容量",
    settingPoolLocal: "本地工作器池容量",
    settingPoolCloud: "云端工作器池容量",
    profile: "配置档",
    running: "运行中",
    used: "已用",
    capacity: "容量",
    unavailable: "不可用",
    unset: "未设置",
    overCapacity: "超过容量",
    noPools: "未配置工作器资源池。",
    poolUsageUnavailable: "工作器池用量不可用。",
    noProfiles: "当前没有正在运行的配置档。",
    profileUsageUnavailable: "配置档用量不可用。",
    loading: "正在加载限制…",
    loadFailed: "无法加载限制信息。",
    retry: "重试",
    staleRefresh: "刷新失败；正在显示上次加载的值。",
    settingGlobal: "全局并发上限",
    settingPerProfile: "每个配置档的并发上限",
    settingSpawn: "每看板并发上限",
    settingPool: "工作器池容量",
    globalHint: "该主机上所有看板的并发运行工作器总量。未设置时，Core 应用下方显示的内存推导默认值。",
    perProfileHint: "单个配置档可同时运行的工作器数。",
    spawnHint: "单个看板可同时运行的工作器数上限——已在运行的工作器计入该上限。它不是每轮询的批大小；全局上限对所有看板合并限制。",
    poolHintLocal: "[local] 安装网关侧准入适配器后，这些池限制主机硬件（内存/GPU）上的并发工作器：活动模型在本机运行的配置档从中领取。",
    poolHintCloud: "[cloud] 安装网关侧准入适配器后，这些池限制 API 配额与成本：使用云端模型提供商的配置档从中领取。活动模型配置变更后，配置档会切换池。",
    enforcementVerified: (count) => `强制执行已验证 — ${count} 个活动网关适配器`,
    enforcementDegraded: "强制执行已降级 — 检查适配器标记/日志",
    enforcementDisabled: "强制执行已禁用 — 适配器配置错误",
    enforcementUnverified: "强制执行未验证 — 未观察到活动网关适配器",
    settingInterval: "调度间隔（秒）",
    settingFailureLimit: "连续失败上限",
    settingStaleTimeout: "失联回收超时（秒）",
    intervalHint: "调度器唤醒以领取 ready 任务的间隔（秒）。最小为 1。",
    failureLimitHint: "连续非成功尝试达到该次数后，任务的熔断器将跳闸。",
    staleTimeoutHint: "运行超过该时长且无心跳的任务将被视为失联并回收。0 表示禁用失联检测。",
    inputHint: "请输入大于或等于 1 的整数。",
    inputHintZero: "请输入大于或等于 0 的整数。0 表示禁用失联检测。",
    save: "保存",
    saving: "正在保存…",
    discard: "放弃更改",
    validationInteger: "请输入大于或等于 1 的整数。",
    validationIntegerZero: "请输入大于或等于 0 的整数。",
    validationDifferent: "请输入与已保存值不同的值。",
    savePoolSuccess: "已保存到配置。强制执行需要网关侧适配器——请查看池卡片上的强制状态。",
    saveRestartSuccess: "已保存。需要重启 Gateway 才能应用此值。",
    saveLiveCapSuccess: "已保存。Core 会在每个调度器 tick 重新读取此上限，无需重启 Gateway 即可应用。",
    saveErrorAuth: "保存此设置需要身份验证。",
    saveErrorForbidden: "当前仪表板身份无权保存此设置。",
    saveErrorManaged: "配置由外部管理，无法在此保存此设置。",
    saveErrorRejected: "设置被拒绝。请检查数值后重试。",
    saveErrorGeneric: "无法保存此设置。",
    loadError: "无法刷新限制信息。",
    networkError: "网络请求失败。请检查连接后重试。",
    technicalDetails: "技术详情（服务器文本）",
    saveFor: (setting) => `保存${setting}`,
    newValueFor: (setting) => `${setting}的新值`,
    gaugeLabel: (used, capacity) => `用量：${used} / ${capacity}`,
    waitingLabel: "等待中",
    waitingForWorkers: (count) => `${count} 项等待工作器`,
    defaultWhenUnset: (value) => `未设置时默认值（由主机内存推导）：${value}`,
    currentStatus: "当前已保存和生效状态",
    retryLoad: "重新加载限制信息",
    capacityTab: "容量",
    usageTab: "用量",
    outcomesTab: "结果指标",
    settingsTab: "设置",
    usageWindowFull: "全部历史",
    usageWindowSince: (when) => `自 ${when} 起`,
    usageRunsLabel: "运行",
    usageObservedLabel: "已观测",
    usageUnobservedLabel: "未观测",
    usageProcessedLabel: "已处理令牌",
    usageReadLabel: "读取",
    usageWriteLabel: "写入",
    usageUnobservedValue: "未观测",
    usagePartialTitle: "部分聚合：未观测用量不是零。",
    usageReasonPrefix: (reason, count) => `未观测原因：${reason} × ${count}`,
    usageByProfileSection: "按配置档",
    usageByModelSection: "按模型",
    usageByBoardSection: "按看板",
    usageProfileColumn: "配置档",
    usageModelColumn: "模型",
    usageBoardColumn: "看板",
    usageReadColumn: "读取",
    usageWriteColumn: "写入",
    usageCacheColumn: "缓存命中",
    usageRunsColumn: "运行",
    usageObservedColumn: "已观测 / 运行",
    usageCacheUnknown: "未知",
    usageCacheEstimate: "未知（估算）",
    usageCacheBelowOne: "<1%",
    usageUnavailableTitle: "用量报告源不可用；缺失数据不是零。",
    usageNoModels: "此窗口内没有模型观测。",
    usageNoProfiles: "此窗口内没有配置档活动。",
    usageNoBoards: "此窗口内没有看板报告运行。",
    usageLoadFailed: "用量报告加载失败",
    retryUsage: "重新加载用量",
    usagePeriodFrom: "起始",
    usagePeriodTo: "截止",
    usagePeriodApply: "应用窗口",
    usagePeriodPreset: "周期",
    usagePeriodLast1Day: "最近 1 天",
    usagePeriodLast7Days: "最近 7 天",
    usagePeriodLast30Days: "最近 30 天",
    usagePeriodCustom: "自定义",
    usageScopeBoard: "看板",
    usageScopeProfile: "配置档",
    usageScopeAll: "全部",
    usagePurge: "清除用量",
    usagePurgeConfirm: "确认清除",
    usagePurgeWould: (runs, profiles) => `将清除 ${runs} 次运行 — 受影响配置档：${profiles}`,
    usagePurgeDone: (runs, profiles) => `已清除 ${runs} 次运行 — 受影响配置档：${profiles}`,
    usagePurgeNoProfiles: "无",
    usagePurgeUnapplied: "未应用的日期编辑未包含在此次清除中——请先点击应用窗口。",
    outcomesSection: "结构化结果指标",
    outcomesLoadFailed: "结果报告加载失败",
    retryOutcomes: "重新加载结果报告",
    outcomesUnavailableTitle: "结果报告源不可用；缺失数据不是零。",
    outcomesLinkedLabel: "已关联",
    outcomesUnlinkedLabel: "未关联",
    outcomesAvgDurationLabel: "平均耗时(秒)",
    outcomesAvgToolsLabel: "平均工具调用",
    outcomesPartialTitle: "部分聚合：未关联运行不计入模型行，未观测值不是零。",
    outcomesCaveat: "仅统计结构化列与默认 task_events.kind 计数，不解析任务正文。",
    outcomesEventsSection: "看板事件",
    outcomesEventsPartial: "部分看板缺少 task_events；计数仅包含存在该表的看板。",
    outcomesEventsUnavailable: "此源的看板事件不可用。",
    outcomesEventsProfileUnsupported: "按配置档筛选时看板事件不可用（task_events 不含配置档列）。",
    outcomesEventColumn: "事件",
    outcomesCountColumn: "次数",
    outcomesByProfileSection: "按配置档查看结果",
    outcomesByModelSection: "按模型查看结果",
    outcomesByBoardSection: "按看板查看结果",
    outcomesStatusTripleColumn: "完成 / 阻塞 / 崩溃",
    outcomesAvgDurationColumn: "平均(秒)",
    outcomesAvgToolsColumn: "平均工具",
    outcomesLinkedColumn: "已关联",
    outcomesLinkedOfRunsColumn: "已关联 / 运行",
    outcomesNoProfiles: "此窗口内没有配置档结果。",
    outcomesNoModels: "此窗口内没有已关联的模型结果。",
    outcomesNoBoards: "此窗口内没有看板结果。",
  },
  ja: {
    pageTitle: "Kanban Capacity",
    subtitle: "使用量を優先して表示します。保存された上限、再起動要否、プールの強制状態を区別します。",
    language: "言語",
    refresh: "更新",
    refreshing: "更新中…",
    savedForNextVisit: "次回のために保存しました",
    pageOnly: "このページのみ",
    globalSection: "全体の実行使用量",
    savedCap: "保存済み上限",
    usageMetric: (used, capacity) => `${capacity} 件中 ${used} 件を使用`,
    capacityUnavailableUsage: (used) => `使用数 ${used} · 容量を利用できません`,
    zeroCapacityUsage: (used) => `容量 0 · 使用数 ${used}`,
    poolsSection: "ワーカープールの使用量",
    profilesSection: "プロファイル別の実行使用量",
    settingsSection: "設定",
    saved: "保存済み",
    effective: "有効値",
    effectiveUnavailable: "有効値を確認できません",
    restartRequired: "再起動が必要",
    restartBanner: (titles) => `Gateway の再起動が必要な保存済み値：${titles}`,
    poolCapacity: "ワーカープール容量",
    settingPoolLocal: "ローカルワーカープール容量",
    settingPoolCloud: "クラウドワーカープール容量",
    profile: "プロファイル",
    running: "実行中",
    used: "使用数",
    capacity: "容量",
    unavailable: "利用不可",
    unset: "未設定",
    overCapacity: "容量超過",
    noPools: "ワーカーリソースプールが設定されていません。",
    poolUsageUnavailable: "プール使用量を利用できません。",
    noProfiles: "現在実行中のプロファイルはありません。",
    profileUsageUnavailable: "プロファイル使用量を利用できません。",
    loading: "制限を読み込み中…",
    loadFailed: "制限を読み込めませんでした。",
    retry: "再試行",
    staleRefresh: "更新に失敗しました。最後に読み込んだ値を表示しています。",
    settingGlobal: "全体の同時実行上限",
    settingPerProfile: "プロファイルごとの同時実行上限",
    settingSpawn: "ボード別同時実行上限",
    settingPool: "ワーカープール容量",
    globalHint: "このホスト上の全ボード合計の同時実行ワーカー数。未設定時は下記に表示されるメモリ算出の既定値が適用されます。",
    perProfileHint: "1つのプロファイルが同時に実行できるワーカー数。",
    spawnHint: "1つのボードが同時に実行できるワーカー数の上限 — 実行中のワーカーもこの上限を消費します。ティックあたりのバッチサイズではありません。全体上限は全ボード合算で制限します。",
    poolHintLocal: "[local] ゲートウェイ側アドミッションアダプターが導入されている場合、これらのプールはホストのハードウェア（RAM/GPU）の同時ワーカーを制限します：アクティブなモデルがこのマシンで動くプロファイルがここから確保します。",
    poolHintCloud: "[cloud] ゲートウェイ側アドミッションアダプターが導入されている場合、これらのプールはAPIクォータとコストを制限します：クラウドモデルプロバイダーのプロファイルがここから確保します。アクティブなモデル設定が変わるとプール間を移動します。",
    enforcementVerified: (count) => `強制実行を確認済み — 稼働中のゲートウェイアダプター ${count} 個`,
    enforcementDegraded: "強制実行が低下 — アダプターマーカー/ログを確認してください",
    enforcementDisabled: "強制実行は無効 — アダプター設定エラー",
    enforcementUnverified: "強制実行は未検証 — 稼働中のゲートウェイアダプターがありません",
    settingInterval: "ディスパッチ間隔（秒）",
    settingFailureLimit: "連続失敗上限",
    settingStaleTimeout: "停止回収タイムアウト（秒）",
    intervalHint: "ディスパッチャーが ready タスクを取得するために起動する間隔（秒）。最小 1。",
    failureLimitHint: "連続して失敗がこの値に達するとタスクのブレーカーが作動します。",
    staleTimeoutHint: "この時間より長くハートビートがない実行中タスクは停止とみなされ回収されます。0 で停止検出を無効化。",
    inputHint: "1 以上の整数を入力してください。",
    inputHintZero: "0 以上の整数を入力してください。0 は停止検出の無効化です。",
    save: "保存",
    saving: "保存中…",
    discard: "破棄",
    validationInteger: "1 以上の整数を入力してください。",
    validationIntegerZero: "0 以上の整数を入力してください。",
    validationDifferent: "保存済みの値とは異なる値を入力してください。",
    savePoolSuccess: "設定に保存しました。強制実行にはゲートウェイ側アダプターが必要です。プールカードの強制状態を確認してください。",
    saveRestartSuccess: "保存しました。この値を適用するには Gateway の再起動が必要です。",
    saveLiveCapSuccess: "保存しました。Core がディスパッチャーのティックごとにこのキャップを読み取り、Gateway の再起動なしで適用されます。",
    saveErrorAuth: "この設定を保存するには認証が必要です。",
    saveErrorForbidden: "ダッシュボードの identity にはこの設定を保存する権限がありません。",
    saveErrorManaged: "設定は外部管理されているため、ここでは保存できません。",
    saveErrorRejected: "設定が拒否されました。値を確認して再試行してください。",
    saveErrorGeneric: "設定を保存できませんでした。",
    loadError: "制限を更新できませんでした。",
    networkError: "ネットワークリクエストに失敗しました。接続を確認して再試行してください。",
    technicalDetails: "技術的な詳細（サーバーテキスト）",
    saveFor: (setting) => `${setting}を保存`,
    newValueFor: (setting) => `${setting}の新しい値`,
    gaugeLabel: (used, capacity) => `使用量: ${capacity} 中 ${used}`,
    waitingLabel: "待機中",
    waitingForWorkers: (count) => `${count} 件がワーカー待ち`,
    defaultWhenUnset: (value) => `未設定時の既定値（ホストメモリから算出）: ${value}`,
    currentStatus: "現在の保存値と有効状態",
    retryLoad: "制限を再読み込み",
    capacityTab: "容量",
    usageTab: "使用量",
    outcomesTab: "結果指標",
    settingsTab: "設定",
    usageWindowFull: "全履歴",
    usageWindowSince: (when) => `${when} 以降`,
    usageRunsLabel: "実行",
    usageObservedLabel: "観測",
    usageUnobservedLabel: "未観測",
    usageProcessedLabel: "処理トークン",
    usageReadLabel: "入力",
    usageWriteLabel: "出力",
    usageUnobservedValue: "未観測",
    usagePartialTitle: "部分集計：未観測の使用量はゼロではありません。",
    usageReasonPrefix: (reason, count) => `未観測理由: ${reason} × ${count}`,
    usageByProfileSection: "プロファイル別",
    usageByModelSection: "モデル別",
    usageByBoardSection: "ボード別",
    usageProfileColumn: "プロファイル",
    usageModelColumn: "モデル",
    usageBoardColumn: "ボード",
    usageReadColumn: "入力",
    usageWriteColumn: "出力",
    usageCacheColumn: "キャッシュヒット",
    usageRunsColumn: "実行",
    usageObservedColumn: "観測 / 実行",
    usageCacheUnknown: "不明",
    usageCacheEstimate: "不明（推定）",
    usageCacheBelowOne: "1%未満",
    usageUnavailableTitle: "使用量レポートのソースが利用できません。欠損はゼロではありません。",
    usageNoModels: "この窓にモデル観測はありません。",
    usageNoProfiles: "この窓にプロファイル活動はありません。",
    usageNoBoards: "この窓に実行を報告したボードはありません。",
    usageLoadFailed: "使用量レポートの読み込みに失敗",
    retryUsage: "使用量を再読み込み",
    usagePeriodFrom: "開始",
    usagePeriodTo: "終了",
    usagePeriodApply: "期間を適用",
    usagePeriodPreset: "期間",
    usagePeriodLast1Day: "過去 1 日",
    usagePeriodLast7Days: "過去 7 日",
    usagePeriodLast30Days: "過去 30 日",
    usagePeriodCustom: "手動入力",
    usageScopeBoard: "ボード",
    usageScopeProfile: "プロファイル",
    usageScopeAll: "すべて",
    usagePurge: "使用量を削除",
    usagePurgeConfirm: "削除を確認",
    usagePurgeWould: (runs, profiles) => `${runs} 回の実行を削除します — 対象プロファイル：${profiles}`,
    usagePurgeDone: (runs, profiles) => `${runs} 回の実行を削除しました — 対象プロファイル：${profiles}`,
    usagePurgeNoProfiles: "なし",
    usagePurgeUnapplied: "未適用の日付編集はこの削除に含まれません — 先に期間を適用してください。",
    outcomesSection: "構造化結果メトリクス",
    outcomesLoadFailed: "結果レポートの読み込みに失敗",
    retryOutcomes: "結果レポートを再読み込み",
    outcomesUnavailableTitle: "結果レポートのソースが利用できません。欠損はゼロではありません。",
    outcomesLinkedLabel: "紐付け済み",
    outcomesUnlinkedLabel: "未紐付け",
    outcomesAvgDurationLabel: "平均所要(秒)",
    outcomesAvgToolsLabel: "平均ツール呼出",
    outcomesPartialTitle: "部分集計: 未紐付けの実行はモデル別の行に含まれず、未観測の値はゼロではありません。",
    outcomesCaveat: "構造化列と既定の task_events.kind 件数のみを集計し、タスク本文は解析しません。",
    outcomesEventsSection: "ボードイベント",
    outcomesEventsPartial: "一部のボードに task_events がないため、テーブルが存在するボードのみ合計しています。",
    outcomesEventsUnavailable: "このソースではボードイベントを利用できません。",
    outcomesEventsProfileUnsupported: "プロファイル絞り込み時はボードイベントを利用できません（task_events にプロファイル列なし）。",
    outcomesEventColumn: "イベント",
    outcomesCountColumn: "件数",
    outcomesByProfileSection: "プロファイル別の結果",
    outcomesByModelSection: "モデル別の結果",
    outcomesByBoardSection: "ボード別の結果",
    outcomesStatusTripleColumn: "完了 / ブロック / クラッシュ",
    outcomesAvgDurationColumn: "平均(秒)",
    outcomesAvgToolsColumn: "平均ツール",
    outcomesLinkedColumn: "紐付け済み",
    outcomesLinkedOfRunsColumn: "紐付け / 実行",
    outcomesNoProfiles: "この窓にプロファイル結果はありません。",
    outcomesNoModels: "この窓に紐付け済みのモデル結果はありません。",
    outcomesNoBoards: "この窓にボード結果はありません。",
  },
}

// ---------------------------------------------------------------------------
// Pure helpers (semantic mirrors of the legacy bundle)
// ---------------------------------------------------------------------------

function settingLabel(key) {
  if (key === 'kanban.max_in_progress') return 'settingGlobal'
  if (key === 'kanban.max_in_progress_per_profile') return 'settingPerProfile'
  if (key === 'kanban.max_spawn') return 'settingSpawn'
  if (key === 'kanban.dispatch_interval_seconds') return 'settingInterval'
  if (key === 'kanban.failure_limit') return 'settingFailureLimit'
  if (key === 'kanban.dispatch_stale_timeout_seconds') return 'settingStaleTimeout'
  return 'settingPool'
}

/** Pool rows share one config-key shape; the title says which backend the
 *  pool guards (hardware vs quota), resolved like the purpose hint: live
 *  usage classification first, config-declared fallback. */
function settingTitle(limit, poolBackends, t) {
  const match = POOL_KEY_RE.exec(limit.key)
  if (match) {
    const backend = poolBackends[match[1]] || limit.backend
    if (backend === 'local') return t('settingPoolLocal')
    if (backend === 'cloud') return t('settingPoolCloud')
    return t('settingPool')
  }
  return t(settingLabel(limit.key))
}

function settingPurpose(limit, poolBackends, t) {
  const key = limit.key
  if (key === 'kanban.max_in_progress') return t('globalHint')
  if (key === 'kanban.max_in_progress_per_profile') return t('perProfileHint')
  if (key === 'kanban.max_spawn') return t('spawnHint')
  if (key === 'kanban.dispatch_interval_seconds') return t('intervalHint')
  if (key === 'kanban.failure_limit') return t('failureLimitHint')
  if (key === 'kanban.dispatch_stale_timeout_seconds') return t('staleTimeoutHint')
  const match = POOL_KEY_RE.exec(key)
  if (match) {
    const backend = poolBackends[match[1]] || limit.backend
    if (backend === 'local') return t('poolHintLocal')
    if (backend === 'cloud') return t('poolHintCloud')
  }
  return null
}

/** Mirror of the legacy describeError: the HTTP status is read from the
 *  bridge error's message text and mapped onto the same i18n keys. Unknown
 *  shapes degrade to the network-error wording, never to a fabricated cause. */
function describeError(error, action) {
  const details = String((error && error.message) || error || '')
  const statusMatch = details.match(/(?:^|\D)(\d{3})(?=\D|$)/)
  const status = statusMatch ? Number(statusMatch[1]) : null
  let key
  if (action === 'load') {
    key = 'loadFailed'
  } else if (status === 401) {
    key = 'saveErrorAuth'
  } else if (status === 403) {
    key = 'saveErrorForbidden'
  } else if (status === 503 && /externally managed/i.test(details)) {
    key = 'saveErrorManaged'
  } else if (status === 400) {
    key = 'saveErrorRejected'
  } else if (status !== null) {
    key = 'saveErrorGeneric'
  } else {
    key = 'networkError'
  }
  return { key: key, details: details }
}

/** A missing count is "unobserved", never zero. */
function tokenText(value, unobserved) {
  return typeof value === 'number' && Number.isSafeInteger(value)
    ? value.toLocaleString()
    : unobserved
}

/** Decimal average formatter: rejects booleans, NaN, Infinity, and negatives. */
function decimalText(value, unobserved) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? value.toLocaleString(undefined, { maximumFractionDigits: 1 })
    : unobserved
}

/** Sum observed integer status buckets; returns unobserved if status_counts is unavailable. */
function statusSumText(counts, keys, unobserved) {
  if (!counts || typeof counts !== 'object' || Array.isArray(counts)) return unobserved
  let total = 0
  for (let i = 0; i < keys.length; i += 1) {
    const value = counts[keys[i]]
    if (value === undefined) continue
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) return unobserved
    total += value
  }
  return total.toLocaleString()
}

/** Compact "Done / Blocked / Crashed" cell; null status_counts renders unobserved once. */
function statusTripleText(counts, unobserved) {
  if (!counts || typeof counts !== 'object' || Array.isArray(counts)) return unobserved
  return statusSumText(counts, ['done', 'completed'], unobserved)
    + ' / ' + statusSumText(counts, ['blocked'], unobserved)
    + ' / ' + statusSumText(counts, ['crashed'], unobserved)
}

function outcomeEntriesOf(source) {
  return Object.keys(source || {})
    .map(function (key) {
      return Object.assign({ key: key }, source[key] || {})
    })
    .sort(function (a, b) {
      const left = isNumeric(a.runs) ? a.runs : -1
      const right = isNumeric(b.runs) ? b.runs : -1
      return right - left
    })
}

/** Same invariant as the legacy cache-hit label: a host-declared bridge row
 *  never claims a measured share; a zero or absent cache bucket cannot
 *  distinguish "no cache used" from "no cache accounting" and renders
 *  unknown, never 0%; a positive mass rounding below one renders <1%. */
function cacheHitLabel(row, bridgeProviders, t) {
  const provider = String(row.provider || '').trim().toLowerCase()
  if (bridgeProviders.indexOf(provider) >= 0) return t('usageCacheEstimate')
  const read = row.read_tokens
  const cacheRead = row.cache_read_tokens
  const readOk = typeof read === 'number' && Number.isSafeInteger(read) && read > 0
  const cacheOk = typeof cacheRead === 'number' && Number.isSafeInteger(cacheRead) && cacheRead > 0
  if (!readOk || !cacheOk) return t('usageCacheUnknown')
  const share = Math.round((cacheRead * 100) / read)
  return share === 0 ? t('usageCacheBelowOne') : share + '%'
}

/** Draft validation mirror: digits-only integer at or above the key floor,
 *  and a value different from the saved one (a no-op write is not a change). */
function validationKey(raw, saved, minimum) {
  const floor = minimum === undefined ? 1 : minimum
  if (raw === undefined || raw === '') return floor === 0 ? 'validationIntegerZero' : 'validationInteger'
  if (!/^\d+$/.test(String(raw)) || !Number.isSafeInteger(Number(raw)) || Number(raw) < floor) {
    return floor === 0 ? 'validationIntegerZero' : 'validationInteger'
  }
  if (saved !== null && saved !== undefined && Number(raw) === Number(saved)) {
    return 'validationDifferent'
  }
  return null
}

function isNumeric(value) {
  return typeof value === 'number' && Number.isSafeInteger(value)
}

// ---------------------------------------------------------------------------
// Page-local language override (mirrors the legacy LimitsPage contract)
// ---------------------------------------------------------------------------
// The desktop SDK gives a plugin no way to OWN the locale: ctx.i18n exposes
// only register/t/onLocaleChange/registerAppLocale, host.settings has no
// display.language key, and useI18n().setLocale would rewrite the WHOLE app's
// language — broader than this dashboard's page-scoped choice that the legacy
// half already ships (savedForNextVisit/pageOnly keys exist for exactly that).
// So the desktop half mirrors the legacy pattern instead: resolve an initial
// locale from storage → host → browser, render through a local translator over
// LOCALES, and persist the user's pick with ctx.storage.

/** Bundle key lookup: 'ko-KR'/'zh_Hant' → 'ko'/'zh', else null when the app
 *  has no bundle for it (mirrors the legacy normalizeLocale). */
function normalizeLocale(value) {
  if (typeof value !== 'string') return null
  const language = value.trim().split(/[-_]/)[0].toLowerCase()
  return Object.prototype.hasOwnProperty.call(LOCALES, language) ? language : null
}

/** stored → host(app display.language) → browser → 'en'; first bundle match
 *  wins (mirrors the legacy resolveLocale). */
function resolveInitialLocale(stored, host, browser) {
  return normalizeLocale(stored) || normalizeLocale(host) || normalizeLocale(browser) || 'en'
}

/** Read the persisted pick; a storage door that throws simply yields no saved
 *  choice (the page still resolves from host/browser). */
function readStoredLocale(ctx) {
  try {
    return ctx.storage.get(LOCALE_STORAGE_KEY, null)
  } catch (_error) {
    return null
  }
}

/** Local translator over LOCALES for the chosen locale. Desktop bundles are
 *  interpolator FUNCTIONS taking positional args (legacy used {placeholder}
 *  strings + a values object), so a function template is called with (...args)
 *  and a plain string passes through; en is the fallback, then the raw key —
 *  same resolution order as the SDK's own plugin locale hook. */
function bundleText(locale, key, args) {
  const bundle = LOCALES[locale] || LOCALES.en
  let value = bundle[key]
  if (value === undefined) value = LOCALES.en[key]
  if (typeof value === 'function') return value(...args)
  if (typeof value === 'string') return value
  return key
}

// ---------------------------------------------------------------------------
// Shared primitives
// ---------------------------------------------------------------------------

function ActionButton(props) {
  return jsx('button', {
    type: 'button',
    className: cn(
      'inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-[2.5px] border border-(--ui-border) px-2.5 py-1 text-xs leading-4 font-medium whitespace-nowrap transition-colors hover:bg-(--chrome-action-hover) disabled:pointer-events-none disabled:opacity-50',
      props.className,
    ),
    disabled: props.disabled,
    onClick: props.onClick,
    'aria-label': props.ariaLabel,
    children: props.children,
  })
}

function Chip(props) {
  return jsx('span', {
    className: cn(
      'inline-flex shrink-0 items-center gap-1 rounded-full border border-(--ui-border) px-2 py-0.5 text-[0.6875rem] leading-4 text-(--ui-text-secondary)',
      props.className,
    ),
    children: props.children,
  })
}

function SectionCard(props) {
  return jsxs('section', {
    className: 'flex flex-col gap-2 rounded-lg border border-(--ui-border) p-3',
    'aria-label': props.title,
    children: [
      jsx('h2', { className: 'text-[0.8125rem] font-medium', children: props.title }),
      props.children,
    ],
  })
}

function TechnicalDetails(props) {
  if (!props.details) return null
  return jsxs('details', {
    className: 'text-[0.6875rem] text-(--ui-text-tertiary)',
    children: [
      jsx('summary', { className: 'cursor-pointer', children: props.label }),
      jsx('pre', { className: 'mt-1 whitespace-pre-wrap break-all', children: props.details }),
    ],
  })
}

function WarningBlock(props) {
  return jsxs('div', {
    className: 'flex flex-col gap-1 rounded-lg border border-(--ui-border) p-2 text-[0.8125rem]',
    role: 'alert',
    children: [jsx('p', { children: props.text }), props.children || null],
  })
}

function EnforcementLine(props) {
  const { t, enforcement } = props
  const state = enforcement && enforcement.state
  const liveCount =
    enforcement && Array.isArray(enforcement.live_instances) ? enforcement.live_instances.length : 0
  let tone = 'muted'
  let label = t('enforcementUnverified')
  if (state === 'verified') {
    tone = 'good'
    label = t('enforcementVerified', liveCount)
  } else if (state === 'degraded') {
    tone = 'warn'
    label = t('enforcementDegraded')
  } else if (state === 'disabled') {
    tone = 'bad'
    label = t('enforcementDisabled')
  }
  return jsxs('div', {
    className: 'flex items-center gap-1.5 text-[0.8125rem] text-(--ui-text-secondary)',
    children: [jsx(StatusDot, { tone: tone }), jsx('span', { children: label })],
  })
}

// ---------------------------------------------------------------------------
// Capacity view
// ---------------------------------------------------------------------------

function GlobalSummary(props) {
  const { t, total, limit } = props
  const used = total && isNumeric(total.used) ? total.used : null
  const capacity = total ? total.capacity : null
  const effective = total ? total.capacity_effective : null
  let metric
  if (used === null) {
    metric = t('unavailable')
  } else if (!isNumeric(capacity)) {
    metric = t('capacityUnavailableUsage', used)
  } else if (capacity === 0) {
    metric = t('zeroCapacityUsage', used)
  } else {
    metric = t('usageMetric', used, capacity)
  }
  const over = used !== null && isNumeric(capacity) && used > capacity
  return jsxs('div', { className: 'flex flex-col gap-1.5', children: [
    jsxs('p', {
      className: 'text-[0.9375rem] font-medium',
      'aria-label': used !== null && isNumeric(capacity) ? t('gaugeLabel', used, capacity) : undefined,
      children: [metric, over ? jsx('span', { className: 'ml-2 text-[0.6875rem] text-(--ui-text-tertiary)', children: t('overCapacity') }) : null],
    }),
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5 text-[0.8125rem] text-(--ui-text-secondary)', children: [
      jsx('span', { children: t('saved') + ': ' + (isNumeric(limit && limit.saved) ? String(limit.saved) : t('unset')) }),
      jsx('span', { children: '·' }),
      jsx('span', { children: t('effective') + ': ' + (isNumeric(effective) ? String(effective) : t('effectiveUnavailable')) }),
      limit && limit.restart_required === true ? jsx(Chip, { children: t('restartRequired') }) : null,
    ] }),
    limit && isNumeric(limit.default_when_unset)
      ? jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('defaultWhenUnset', limit.default_when_unset) })
      : null,
  ] })
}

function PoolCard(props) {
  const { t, entry, usageRow, poolsAvailable } = props
  const backend = (usageRow && usageRow.backend) || entry.backend
  const title =
    backend === 'local' ? t('settingPoolLocal') : backend === 'cloud' ? t('settingPoolCloud') : t('settingPool')
  const purpose =
    backend === 'local' ? t('poolHintLocal') : backend === 'cloud' ? t('poolHintCloud') : null
  const used = usageRow && isNumeric(usageRow.used) ? usageRow.used : null
  const poolCapacity = usageRow && isNumeric(usageRow.capacity) ? usageRow.capacity : entry.saved
  let usageLine
  if (!poolsAvailable) {
    usageLine = t('poolUsageUnavailable')
  } else if (used === null) {
    usageLine = t('unavailable')
  } else if (!isNumeric(poolCapacity)) {
    usageLine = t('capacityUnavailableUsage', used)
  } else {
    usageLine = t('usageMetric', used, poolCapacity)
  }
  const over = used !== null && isNumeric(poolCapacity) && used > poolCapacity
  return jsxs('div', { className: 'flex flex-col gap-1 rounded-lg border border-(--ui-border) p-2', children: [
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5', children: [
      jsx('span', { className: 'text-[0.8125rem] font-medium', children: title }),
      over ? jsx(Chip, { children: t('overCapacity') }) : null,
    ] }),
    jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-secondary)', children: usageLine }),
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5 text-[0.75rem] text-(--ui-text-secondary)', children: [
      jsx('span', { children: t('saved') + ': ' + (isNumeric(entry.saved) ? String(entry.saved) : t('unset')) }),
      jsx('span', { children: '·' }),
      jsx('span', { children: t('effective') + ': ' + (isNumeric(entry.effective) ? String(entry.effective) : t('effectiveUnavailable')) }),
    ] }),
    purpose ? jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: purpose }) : null,
  ] })
}

function ProfileRow(props) {
  const { t, row } = props
  const used = isNumeric(row.used) ? row.used : null
  const capacity = isNumeric(row.capacity) ? row.capacity : null
  const over = used !== null && capacity !== null && used > capacity
  return jsxs('div', {
    className: 'flex flex-wrap items-center gap-1.5 border-b border-(--ui-border) py-1 text-[0.8125rem] last:border-b-0',
    children: [
      jsx('span', { className: 'min-w-0 flex-1 truncate', children: String(row.profile) }),
      jsx('span', { className: 'text-(--ui-text-secondary)', children: t('running') + ': ' + tokenText(used, t('unavailable')) }),
      isNumeric(row.waiting) && row.waiting > 0
        ? jsx('span', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('waitingForWorkers', row.waiting) })
        : null,
      jsx('span', {
        className: 'text-(--ui-text-secondary)',
        children: t('capacity') + ': ' + (capacity === null ? t('unset') : String(capacity)),
      }),
      jsx('span', {
        className: 'text-(--ui-text-secondary)',
        children: t('effective') + ': ' + (isNumeric(row.capacity_effective) ? String(row.capacity_effective) : t('effectiveUnavailable')),
      }),
      row.restart_required === true ? jsx(Chip, { children: t('restartRequired') }) : null,
      over ? jsx(Chip, { children: t('overCapacity') }) : null,
    ],
  })
}

function CapacityView(props) {
  const { t, data } = props
  const usage = (data && data.usage) || {}
  const limits = Array.isArray(data && data.limits) ? data.limits : []
  const total = usage.total || null
  const globalLimit = limits.find(function (entry) {
    return entry.key === 'kanban.max_in_progress'
  })
  const poolsAvailable = usage.pools_available !== false
  const poolEntries = limits.filter(function (entry) {
    return POOL_KEY_RE.test(entry.key)
  })
  const usageByPool = {}
  ;(Array.isArray(usage.pools) ? usage.pools : []).forEach(function (pool) {
    usageByPool[String(pool.pool)] = pool
  })
  const profiles = Array.isArray(usage.per_profile) ? usage.per_profile : []
  const errors = Array.isArray(data && data.usage_errors) ? data.usage_errors : []
  return jsxs(Fragment, { children: [
    jsxs(SectionCard, { title: t('globalSection'), children: [
      jsx(GlobalSummary, { t: t, total: total, limit: globalLimit }),
      jsx(EnforcementLine, { t: t, enforcement: data && data.enforcement }),
    ] }),
    jsxs(SectionCard, { title: t('poolsSection'), children: [
      poolEntries.length === 0
        ? jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('noPools') })
        : null,
      poolEntries.map(function (entry) {
        const match = POOL_KEY_RE.exec(entry.key)
        const name = match ? match[1] : String(entry.pool)
        return jsx(PoolCard, {
          key: entry.key,
          t: t,
          entry: entry,
          usageRow: usageByPool[name] || null,
          poolsAvailable: poolsAvailable,
        })
      }),
    ] }),
    jsxs(SectionCard, { title: t('profilesSection'), children: [
      profiles.length === 0
        ? jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('noProfiles') })
        : null,
      profiles.map(function (row) {
        return jsx(ProfileRow, { key: String(row.profile), t: t, row: row })
      }),
    ] }),
    errors.length > 0
      ? jsx(WarningBlock, { text: t('poolUsageUnavailable'), children:
          jsx(TechnicalDetails, { details: errors.join('\n'), label: t('technicalDetails') }) })
      : null,
  ] })
}

// ---------------------------------------------------------------------------
// Usage view
// ---------------------------------------------------------------------------

function UsageTable(props) {
  const { rows, columns } = props
  // 좁은 화면(≤899px) 스택: 헤드 행을 숨기고 각 셀을 라벨 좌측/값 우측의
  // 한 줄로 세운다 — 레거시 하프(.hkc-usage-head/.hkc-usage-cell-label +
  // 899px 미디어 블록)와 동일한 패턴. 데스크톱에서는 헤드가 라벨 역할을
  // 하고 셀 안 라벨은 은닉된다. 라벨은 헤드 행과 같은 로컬라이즈된
  // column.label을 재사용한다(새 로케일 키 불필요).
  return jsxs('div', { className: 'flex flex-col text-[0.8125rem]', role: 'table', children: [
    jsx('div', {
      className: cn(
        'flex gap-2 border-b border-(--ui-border) pb-1 text-[0.6875rem] text-(--ui-text-quaternary)',
        'max-[899px]:hidden',
      ),
      role: 'row',
      children: columns.map(function (column) {
        return jsx('span', {
          role: 'columnheader',
          className: cn('min-w-0 flex-1 truncate', column.numeric && 'text-right'),
          children: column.label,
        })
      }),
    }),
    rows.map(function (row, index) {
      return jsx('div', {
        role: 'row',
        key: String(row.key === undefined ? index : row.key),
        className: cn(
          'flex gap-2 border-b border-(--ui-border) py-1 last:border-b-0',
          'max-[899px]:flex-col max-[899px]:gap-1',
        ),
        children: columns.map(function (column) {
          return jsx('span', {
            role: 'cell',
            className: cn(
              'min-w-0 flex-1 truncate',
              column.numeric && 'text-right',
              'max-[899px]:flex max-[899px]:items-baseline max-[899px]:justify-between max-[899px]:gap-2',
            ),
            children: [
              jsx('span', {
                className: cn(
                  'hkc-usage-cell-label hidden max-[899px]:inline',
                  'text-left font-semibold text-(--ui-text-tertiary)',
                ),
                children: column.label,
              }),
              column.cell(row),
            ],
          })
        }),
      })
    }),
  ] })
}

function entriesOf(source) {
  return Object.keys(source || {})
    .map(function (key) {
      return Object.assign({ key: key }, source[key] || {})
    })
    .sort(function (a, b) {
      const left = isNumeric(a.read_tokens) ? a.read_tokens : -1
      const right = isNumeric(b.read_tokens) ? b.read_tokens : -1
      return right - left
    })
}

// Issue #27: period-scoped read controls for the Usage tab. From/To are
// native datetime-local pickers — the engine's parse_since reads
// YYYY-MM-DDTHH:MM, and the browser sanitizes anything else to empty, so
// invalid bounds simply drop out of the query. Apply refetches /usage with
// only the non-empty bounds. The watermark window label still renders when
// no explicit window is applied.
// Issue #37: rolling period presets. The window ends now and starts
// `days` earlier, formatted as the datetime-local values the From/To
// inputs already speak (local time, seconds truncated by the input).
function formatDateTimeLocalValue(date) {
  const pad = function (part) { return String(part).padStart(2, '0') }
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
    + 'T' + pad(date.getHours()) + ':' + pad(date.getMinutes())
}

function rollingPeriodWindow(days) {
  const until = new Date()
  const since = new Date(until.getTime() - days * 24 * 60 * 60 * 1000)
  return { since: formatDateTimeLocalValue(since), until: formatDateTimeLocalValue(until) }
}

const USAGE_PERIOD_PRESETS = [
  { value: '1', days: 1, labelKey: 'usagePeriodLast1Day' },
  { value: '7', days: 7, labelKey: 'usagePeriodLast7Days' },
  { value: '30', days: 30, labelKey: 'usagePeriodLast30Days' },
  { value: 'custom', labelKey: 'usagePeriodCustom' },
]

function UsagePeriodControls(props) {
  const { t } = props
  const inputClass = 'min-w-0 rounded-[2.5px] border border-(--ui-border) bg-transparent px-2 py-1 text-[0.8125rem] outline-hidden focus-visible:border-ring'
  const selectClass = 'max-w-full min-w-0 rounded-[2.5px] border border-(--ui-border) bg-transparent px-2 py-1 text-[0.8125rem] outline-hidden focus-visible:border-ring'
  return jsxs('div', { className: 'flex flex-wrap items-end gap-2', children: [
    jsxs('label', { className: 'flex items-center gap-1.5 text-[0.8125rem] font-medium', htmlFor: 'hkc-desktop-usage-from', children: [
      jsx('span', { children: t('usagePeriodFrom') }),
      jsx('input', {
        id: 'hkc-desktop-usage-from',
        type: 'datetime-local',
        value: props.from,
        'aria-label': t('usagePeriodFrom'),
        disabled: props.busy,
        className: inputClass,
        onChange: function (event) { props.onFrom(event.target.value) },
      }),
    ] }),
    jsxs('label', { className: 'flex items-center gap-1.5 text-[0.8125rem] font-medium', htmlFor: 'hkc-desktop-usage-to', children: [
      jsx('span', { children: t('usagePeriodTo') }),
      jsx('input', {
        id: 'hkc-desktop-usage-to',
        type: 'datetime-local',
        value: props.to,
        'aria-label': t('usagePeriodTo'),
        disabled: props.busy,
        className: inputClass,
        onChange: function (event) { props.onTo(event.target.value) },
      }),
    ] }),
    jsxs('label', { className: 'flex min-w-0 items-center gap-1.5 text-[0.8125rem] font-medium', htmlFor: 'hkc-desktop-usage-preset', children: [
      jsx('span', { children: t('usagePeriodPreset') }),
      jsx('select', {
        id: 'hkc-desktop-usage-preset',
        value: props.preset,
        'aria-label': t('usagePeriodPreset'),
        disabled: props.busy,
        className: selectClass,
        onChange: function (event) { props.onPreset(event.target.value) },
        children: USAGE_PERIOD_PRESETS.map(function (preset) {
          return jsx('option', { value: preset.value, key: preset.value, children: t(preset.labelKey) })
        }),
      }),
    ] }),
    jsx(ActionButton, { disabled: props.busy, onClick: props.onApply, children: t('usagePeriodApply') }),
  ] })
}

function UsageScopeControls(props) {
  const { t } = props
  const boards = Array.isArray(props.boards) ? props.boards : []
  const profileOptions = Array.isArray(props.profiles) ? props.profiles : []
  const selectClass = 'min-w-0 rounded-[2.5px] border border-(--ui-border) bg-transparent px-2 py-1 text-[0.8125rem] outline-hidden focus-visible:border-ring'
  const scopeField = function (id, labelKey, value, options, onChange) {
    return jsxs('label', {
      className: 'flex items-center gap-1.5 text-[0.8125rem] font-medium',
      htmlFor: id,
      children: [
        jsx('span', { children: t(labelKey) }),
        jsx('select', {
          id: id,
          value: value,
          'aria-label': t(labelKey),
          disabled: props.busy,
          className: selectClass,
          onChange: function (event) { onChange(event.target.value) },
          children: [jsx('option', { value: '', key: 'all', children: t('usageScopeAll') })].concat(options.map(function (option) {
            return jsx('option', { value: option, key: option, children: option })
          })),
        }),
      ],
    })
  }
  return jsxs('div', { className: 'flex flex-wrap items-end gap-2', children: [
    scopeField('hkc-desktop-usage-board', 'usageScopeBoard', props.board, boards, props.onBoard),
    scopeField('hkc-desktop-usage-profile', 'usageScopeProfile', props.profile, profileOptions, props.onProfile),
  ] })
}

// Issue #27: the purge control. The board/profile dropdowns (best-effort
// lists from /usage/scopes; the leading "All" option leaves that dimension
// unscoped) and the applied period window scope the POST body. Dry-run
// first (the endpoint deletes nothing without confirm:true), then a second
// click commits. The counts rendered are exactly the endpoint's task_runs
// and profiles — never fabricated, never zero-filled; errors[] render
// verbatim when the endpoint returns them.
function UsagePurgePanel(props) {
  const { t } = props
  const result = props.result
  const errors = result && Array.isArray(result.errors) ? result.errors : []
  const profilesText = result && Array.isArray(result.profiles) && result.profiles.length
    ? result.profiles.join(', ')
    : t('usagePurgeNoProfiles')
  return jsxs('div', { className: 'flex flex-col gap-2', children: [
    jsx(UsageScopeControls, {
      t: t,
      busy: props.busy,
      boards: props.boards,
      profiles: props.profiles,
      board: props.board,
      profile: props.profile,
      onBoard: props.onBoard,
      onProfile: props.onProfile,
    }),
    jsxs('div', { className: 'flex flex-wrap items-center gap-2', children: [
      jsx(ActionButton, { disabled: props.busy, onClick: props.onDryRun, children: t('usagePurge') }),
      result && result.commit === false
        ? jsx(ActionButton, { disabled: props.busy || props.unapplied, onClick: props.onConfirm, children: t('usagePurgeConfirm') })
        : null,
    ] }),
    props.unapplied
      ? jsx('p', {
          className: 'text-[0.75rem] text-(--ui-text-secondary)',
          role: 'status',
          children: t('usagePurgeUnapplied'),
        })
      : null,
    result && result.commit === false && props.scope
      ? jsx('p', {
          className: 'text-[0.75rem] text-(--ui-text-secondary)',
          children: t('usageScopeBoard') + ': ' + (props.scope.board || t('usageScopeAll'))
            + ' · ' + t('usageScopeProfile') + ': ' + (props.scope.profile || t('usageScopeAll'))
            + ' · ' + t('usagePeriodFrom') + ': ' + (props.scope.since || '—')
            + ' · ' + t('usagePeriodTo') + ': ' + (props.scope.until || '—'),
        })
      : null,
    result
      ? jsx('p', {
          className: 'text-[0.75rem] text-(--ui-text-secondary)',
          role: 'status',
          children: result.commit === true
            ? t('usagePurgeDone', result.task_runs, profilesText)
            : t('usagePurgeWould', result.task_runs, profilesText),
        })
      : null,
    errors.length
      ? jsx('div', { className: 'flex flex-col gap-1', role: 'alert', children:
          errors.map(function (entry, index) {
            return jsx('p', { key: String(index), className: 'text-[0.75rem]', children: String(entry) })
          }) })
      : null,
    props.error
      ? jsxs('div', { className: 'flex flex-col gap-1', role: 'alert', children: [
          jsx('p', { className: 'text-[0.75rem]', children: t(props.error.key) }),
          jsx(TechnicalDetails, { details: props.error.details, label: t('technicalDetails') }),
        ] })
      : null,
  ] })
}

function UsageView(props) {
  const { t, query, onRetry } = props
  if (query.isFetching && !query.data) {
    return jsx(SectionCard, { title: t('usageTab'), children:
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', 'aria-live': 'polite', children: t('loading') }) })
  }
  if (query.isError && !query.data) {
    return jsxs(SectionCard, { title: t('usageTab'), children: [
      jsx('p', { className: 'text-[0.8125rem]', role: 'alert', children: t('usageLoadFailed') }),
      jsx(TechnicalDetails, { details: describeError(query.error, 'load').details, label: t('technicalDetails') }),
      jsx('div', { children: jsx(ActionButton, { onClick: onRetry, children: t('retryUsage') }) }),
    ] })
  }
  const envelope = query.data
  if (!envelope || !envelope.report) {
    return jsxs(SectionCard, { title: t('usageTab'), children: [
      jsx('p', { className: 'text-[0.8125rem]', role: 'alert', children: t('usageUnavailableTitle') }),
      envelope && envelope.error
        ? jsx(TechnicalDetails, { details: String(envelope.error), label: t('technicalDetails') })
        : null,
      jsx('div', { children: jsx(ActionButton, { onClick: onRetry, children: t('retryUsage') }) }),
    ] })
  }
  const report = envelope.report
  const overall = report.overall || {}
  const bridge = Array.isArray(envelope.bridge_providers) ? envelope.bridge_providers : []
  const unobserved = t('usageUnobservedValue')
  const read = overall.known_only_read_tokens
  const write = overall.known_only_output_tokens
  const processed = isNumeric(read) && isNumeric(write) ? read + write : null
  // An applied period window replaces the watermark label; with no explicit
  // window the watermark-based label still renders (full history when the
  // watermark is absent).
  const explicitWindow = props.window && (props.window.since || props.window.until) ? props.window : null
  const windowLabel =
    explicitWindow
      ? (explicitWindow.since
          ? t('usageWindowSince', explicitWindow.since) + (explicitWindow.until ? ' – ' + explicitWindow.until : '')
          : String(explicitWindow.until))
      : envelope.watermark && envelope.watermark.set_at
        ? t('usageWindowSince', envelope.watermark.set_at)
        : t('usageWindowFull')
  const profiles = entriesOf(overall.by_profile).map(function (row) {
    return Object.assign({ name: row.key }, row)
  })
  const models = entriesOf(overall.by_model).map(function (row) {
    const name =
      row.provider && row.model && row.provider !== 'unknown'
        ? row.provider + ' · ' + row.model
        : String(row.model || row.key)
    return Object.assign({ name: name }, row)
  })
  const boards = entriesOf(report.boards).map(function (row) {
    return Object.assign({ name: row.key }, row)
  })
  const missing = overall.missing_reasons || {}
  const reasonLines = Object.keys(missing).map(function (reason) {
    return jsx('p', { key: reason, className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('usageReasonPrefix', reason, missing[reason]) })
  })
  const staleBanner =
    query.isError
      ? jsx(WarningBlock, { text: t('staleRefresh'), children:
          jsx(TechnicalDetails, { details: describeError(query.error, 'load').details, label: t('technicalDetails') }) })
      : null
  return jsxs(Fragment, { children: [
    staleBanner,
    jsxs(SectionCard, { title: t('usageProcessedLabel'), children: [
      jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: windowLabel }),
      jsx('p', { className: 'text-[1.125rem] font-medium', children: tokenText(processed, unobserved) }),
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-secondary)', children:
        t('usageReadLabel') + ' ' + tokenText(read, unobserved) + ' · ' + t('usageWriteLabel') + ' ' + tokenText(write, unobserved) }),
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-secondary)', children:
        t('usageRunsLabel') + ' ' + tokenText(overall.runs, unobserved) + ' · ' +
        t('usageObservedLabel') + ' ' + tokenText(overall.known_runs, unobserved) + ' · ' +
        t('usageUnobservedLabel') + ' ' + tokenText(overall.unknown_runs, unobserved) }),
    ] }),
    overall.coverage === 'partial'
      ? jsx(WarningBlock, { text: t('usagePartialTitle'), children: reasonLines.length ? jsx('div', { children: reasonLines }) : null })
      : null,
    jsxs(SectionCard, { title: t('usageByProfileSection'), children: [
      profiles.length
        ? jsx(UsageTable, { rows: profiles, columns: [
            { id: 'profile', label: t('usageProfileColumn'), cell: function (r) { return String(r.name) } },
            { id: 'read', label: t('usageReadColumn'), numeric: true, cell: function (r) { return tokenText(r.read_tokens, unobserved) } },
            { id: 'write', label: t('usageWriteColumn'), numeric: true, cell: function (r) { return tokenText(r.write_tokens, unobserved) } },
            { id: 'runs', label: t('usageRunsColumn'), numeric: true, cell: function (r) { return tokenText(r.runs, unobserved) } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('usageNoProfiles') }),
    ] }),
    jsxs(SectionCard, { title: t('usageByModelSection'), children: [
      models.length
        ? jsx(UsageTable, { rows: models, columns: [
            { id: 'model', label: t('usageModelColumn'), cell: function (r) { return String(r.name) } },
            { id: 'read', label: t('usageReadColumn'), numeric: true, cell: function (r) { return tokenText(r.read_tokens, unobserved) } },
            { id: 'write', label: t('usageWriteColumn'), numeric: true, cell: function (r) { return tokenText(r.write_tokens, unobserved) } },
            { id: 'cache', label: t('usageCacheColumn'), numeric: true, cell: function (r) { return cacheHitLabel(r, bridge, t) } },
            { id: 'obs', label: t('usageObservedColumn'), numeric: true, cell: function (r) {
              return tokenText(r.known_observations, unobserved) + ' / ' + tokenText(r.observations, unobserved)
            } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('usageNoModels') }),
    ] }),
    jsxs(SectionCard, { title: t('usageByBoardSection'), children: [
      boards.length
        ? jsx(UsageTable, { rows: boards, columns: [
            { id: 'board', label: t('usageBoardColumn'), cell: function (r) { return String(r.name) } },
            { id: 'read', label: t('usageReadColumn'), numeric: true, cell: function (r) { return tokenText(r.known_only_read_tokens, unobserved) } },
            { id: 'write', label: t('usageWriteColumn'), numeric: true, cell: function (r) { return tokenText(r.known_only_output_tokens, unobserved) } },
            { id: 'runs', label: t('usageObservedColumn'), numeric: true, cell: function (r) {
              return tokenText(r.known_runs, unobserved) + ' / ' + tokenText(r.runs, unobserved)
            } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('usageNoBoards') }),
    ] }),
  ] })
}

function OutcomesView(props) {
  const { t, query, onRetry } = props
  if (query.isFetching && !query.data) {
    return jsx(SectionCard, { title: t('outcomesSection'), children:
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', 'aria-live': 'polite', children: t('loading') }) })
  }
  if (query.isError && !query.data) {
    return jsxs(SectionCard, { title: t('outcomesSection'), children: [
      jsx('p', { className: 'text-[0.8125rem]', role: 'alert', children: t('outcomesLoadFailed') }),
      jsx(TechnicalDetails, { details: describeError(query.error, 'load').details, label: t('technicalDetails') }),
      jsx('div', { children: jsx(ActionButton, { onClick: onRetry, children: t('retryOutcomes') }) }),
    ] })
  }
  const envelope = query.data
  if (!envelope || !envelope.report) {
    return jsxs(SectionCard, { title: t('outcomesSection'), children: [
      jsx('p', { className: 'text-[0.8125rem]', role: 'alert', children: t('outcomesUnavailableTitle') }),
      envelope && envelope.error
        ? jsx(TechnicalDetails, { details: String(envelope.error), label: t('technicalDetails') })
        : null,
      jsx('div', { children: jsx(ActionButton, { onClick: onRetry, children: t('retryOutcomes') }) }),
    ] })
  }
  const report = envelope.report
  const overall = report.overall || {}
  const unobserved = t('usageUnobservedValue')
  const durationAvg = overall.duration ? overall.duration.avg_seconds : null
  const toolsAvg = overall.tool_calls ? overall.tool_calls.avg : null
  const statusObj = overall.status_counts && typeof overall.status_counts === 'object' && !Array.isArray(overall.status_counts)
    ? overall.status_counts
    : null
  const statusKeys = statusObj ? Object.keys(statusObj).sort() : []
  const statusSummaryLine = statusObj
    ? (statusKeys.length
        ? statusKeys.map(function (key) { return key + ': ' + tokenText(statusObj[key], unobserved) }).join(' · ')
        : null)
    : unobserved
  const missing = overall.missing_reasons || {}
  const reasonLines = Object.keys(missing).map(function (reason) {
    return jsx('p', { key: reason, className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('usageReasonPrefix', reason, missing[reason]) })
  })
  const staleBanner =
    query.isError
      ? jsx(WarningBlock, { text: t('staleRefresh'), children:
          jsx(TechnicalDetails, { details: describeError(query.error, 'load').details, label: t('technicalDetails') }) })
      : null
  const eventsObj = overall.events && typeof overall.events === 'object' && !Array.isArray(overall.events)
    ? overall.events
    : null
  const eventRows = eventsObj
    ? OUTCOME_EVENT_KINDS.filter(function (kind) {
        return Object.prototype.hasOwnProperty.call(eventsObj, kind)
      }).concat(
        Object.keys(eventsObj).filter(function (kind) {
          return OUTCOME_EVENT_KINDS.indexOf(kind) < 0
        }).sort(),
      ).map(function (kind) {
        return { key: kind, count: eventsObj[kind] }
      })
    : []
  const profiles = outcomeEntriesOf(overall.by_profile).map(function (row) {
    return Object.assign({ name: row.key }, row)
  })
  const models = outcomeEntriesOf(overall.by_model).map(function (row) {
    const name =
      row.provider && row.model && row.provider !== 'unknown'
        ? row.provider + ' · ' + row.model
        : String(row.model || row.key)
    return Object.assign({ name: name }, row)
  })
  const boards = outcomeEntriesOf(report.boards).map(function (row) {
    return Object.assign({ name: row.key }, row)
  })
  return jsxs(Fragment, { children: [
    staleBanner,
    jsxs(SectionCard, { title: t('outcomesSection'), children: [
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-secondary)', children:
        t('usageRunsLabel') + ' ' + tokenText(overall.runs, unobserved) + ' · ' +
        t('outcomesLinkedLabel') + ' ' + tokenText(overall.linked_runs, unobserved) + ' · ' +
        t('outcomesUnlinkedLabel') + ' ' + tokenText(overall.unlinked_runs, unobserved) }),
      jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-secondary)', children:
        t('outcomesAvgDurationLabel') + ' ' + decimalText(durationAvg, unobserved) + ' · ' +
        t('outcomesAvgToolsLabel') + ' ' + decimalText(toolsAvg, unobserved) }),
      statusSummaryLine
        ? jsx('p', { className: 'text-[0.75rem] text-(--ui-text-secondary)', children: statusSummaryLine })
        : null,
      jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('outcomesCaveat') }),
    ] }),
    overall.coverage === 'partial'
      ? jsx(WarningBlock, { text: t('outcomesPartialTitle'), children: reasonLines.length ? jsx('div', { children: reasonLines }) : null })
      : null,
    jsxs(SectionCard, { title: t('outcomesEventsSection'), children: [
      eventsObj
        ? jsxs(Fragment, { children: [
            overall.events_unobserved_reason === 'partial_task_events'
              ? jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('outcomesEventsPartial') })
              : null,
            jsx(UsageTable, { rows: eventRows, columns: [
              { id: 'event', label: t('outcomesEventColumn'), cell: function (r) { return String(r.key) } },
              { id: 'count', label: t('outcomesCountColumn'), numeric: true, cell: function (r) { return tokenText(r.count, unobserved) } },
            ] }),
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children:
            overall.events_unobserved_reason === 'profile_filter_unsupported'
              ? t('outcomesEventsProfileUnsupported')
              : t('outcomesEventsUnavailable') }),
    ] }),
    jsxs(SectionCard, { title: t('outcomesByProfileSection'), children: [
      profiles.length
        ? jsx(UsageTable, { rows: profiles, columns: [
            { id: 'profile', label: t('usageProfileColumn'), cell: function (r) { return String(r.name) } },
            { id: 'runs', label: t('usageRunsColumn'), numeric: true, cell: function (r) { return tokenText(r.runs, unobserved) } },
            { id: 'status', label: t('outcomesStatusTripleColumn'), numeric: true, cell: function (r) { return statusTripleText(r.status_counts, unobserved) } },
            { id: 'avgDur', label: t('outcomesAvgDurationColumn'), numeric: true, cell: function (r) { return decimalText(r.duration && r.duration.avg_seconds, unobserved) } },
            { id: 'avgTools', label: t('outcomesAvgToolsColumn'), numeric: true, cell: function (r) { return decimalText(r.tool_calls && r.tool_calls.avg, unobserved) } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('outcomesNoProfiles') }),
    ] }),
    jsxs(SectionCard, { title: t('outcomesByModelSection'), children: [
      models.length
        ? jsx(UsageTable, { rows: models, columns: [
            { id: 'model', label: t('usageModelColumn'), cell: function (r) { return String(r.name) } },
            { id: 'runs', label: t('outcomesLinkedColumn'), numeric: true, cell: function (r) { return tokenText(r.linked_runs, unobserved) } },
            { id: 'status', label: t('outcomesStatusTripleColumn'), numeric: true, cell: function (r) { return statusTripleText(r.status_counts, unobserved) } },
            { id: 'avgDur', label: t('outcomesAvgDurationColumn'), numeric: true, cell: function (r) { return decimalText(r.duration && r.duration.avg_seconds, unobserved) } },
            { id: 'avgTools', label: t('outcomesAvgToolsColumn'), numeric: true, cell: function (r) { return decimalText(r.tool_calls && r.tool_calls.avg, unobserved) } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('outcomesNoModels') }),
    ] }),
    jsxs(SectionCard, { title: t('outcomesByBoardSection'), children: [
      boards.length
        ? jsx(UsageTable, { rows: boards, columns: [
            { id: 'board', label: t('usageBoardColumn'), cell: function (r) { return String(r.name) } },
            { id: 'linked', label: t('outcomesLinkedOfRunsColumn'), numeric: true, cell: function (r) {
              return tokenText(r.linked_runs, unobserved) + ' / ' + tokenText(r.runs, unobserved)
            } },
            { id: 'status', label: t('outcomesStatusTripleColumn'), numeric: true, cell: function (r) { return statusTripleText(r.status_counts, unobserved) } },
            { id: 'avgDur', label: t('outcomesAvgDurationColumn'), numeric: true, cell: function (r) { return decimalText(r.duration && r.duration.avg_seconds, unobserved) } },
          ] })
        : jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('outcomesNoBoards') }),
    ] }),
  ] })
}

// ---------------------------------------------------------------------------
// Settings view
// ---------------------------------------------------------------------------

function SettingEditor(props) {
  const { t, limit, title, purpose, draft, busy, rowError, rowNote } = props
  const minimum = keyMinimum(limit.key)
  const savedText = isNumeric(limit.saved) ? String(limit.saved) : t('unset')
  const effectiveText = isNumeric(limit.effective) ? String(limit.effective) : t('effectiveUnavailable')
  return jsxs('div', { className: 'flex flex-col gap-1.5 border-b border-(--ui-border) py-2 last:border-b-0', children: [
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5', children: [
      jsx('label', {
        className: 'text-[0.8125rem] font-medium',
        htmlFor: 'hkc-desktop-' + limit.key,
        children: title,
      }),
      limit.restart_required === true ? jsx(Chip, { children: t('restartRequired') }) : null,
    ] }),
    purpose
      ? jsx('p', {
          id: 'hkc-desktop-hint-' + limit.key,
          className: 'text-[0.75rem] text-(--ui-text-tertiary)',
          children: purpose,
        })
      : null,
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5 text-[0.75rem] text-(--ui-text-secondary)', children: [
      jsx('span', { children: t('saved') + ': ' + savedText }),
      jsx('span', { children: '·' }),
      jsx('span', { children: t('effective') + ': ' + effectiveText }),
      isNumeric(limit.default_when_unset)
        ? jsx('span', { className: 'text-(--ui-text-tertiary)', children: t('defaultWhenUnset', limit.default_when_unset) })
        : null,
    ] }),
    jsxs('div', { className: 'flex flex-wrap items-center gap-1.5', children: [
      jsx('input', {
        id: 'hkc-desktop-' + limit.key,
        type: 'text',
        inputMode: 'numeric',
        autoComplete: 'off',
        'aria-label': t('newValueFor', title),
        'aria-describedby': purpose ? 'hkc-desktop-hint-' + limit.key : undefined,
        className: 'min-w-0 flex-1 rounded-[2.5px] border border-(--ui-border) bg-transparent px-2 py-1 text-[0.8125rem] outline-hidden focus-visible:border-ring',
        placeholder: savedText,
        value: draft === undefined ? '' : String(draft),
        disabled: busy,
        onChange: function (event) {
          props.onDraft(limit.key, event.target.value)
        },
      }),
      jsx(ActionButton, {
        disabled: busy,
        ariaLabel: t('saveFor', title),
        onClick: function () {
          props.onSave(limit)
        },
        children: busy ? t('saving') : t('save'),
      }),
      draft !== undefined
        ? jsx(ActionButton, {
            disabled: busy,
            onClick: function () {
              props.onDiscard(limit.key)
            },
            children: t('discard'),
          })
        : null,
    ] }),
    draft !== undefined
      ? jsx('p', {
          className: 'text-[0.6875rem] text-(--ui-text-tertiary)',
          children: minimum === 0 ? t('inputHintZero') : t('inputHint'),
        })
      : null,
    rowNote
      ? jsx('p', { className: 'text-[0.75rem] text-(--ui-text-secondary)', role: 'status', children: t(rowNote) })
      : null,
    rowError
      ? jsxs('div', { className: 'flex flex-col gap-1', role: 'alert', children: [
          jsx('p', { className: 'text-[0.75rem]', children: t(rowError.key) }),
          jsx(TechnicalDetails, { details: rowError.details, label: t('technicalDetails') }),
        ] })
      : null,
  ] })
}

function SettingsView(props) {
  const { t, data, poolBackends } = props
  const limits = Array.isArray(data && data.limits) ? data.limits : []
  return jsx(SectionCard, { title: t('settingsSection'), children:
    limits.length === 0
      ? jsx('p', { className: 'text-[0.8125rem] text-(--ui-text-tertiary)', children: t('loading') })
      : limits.map(function (limit) {
          return jsx(SettingEditor, {
            key: limit.key,
            t: t,
            limit: limit,
            title: settingTitle(limit, poolBackends, t),
            purpose: settingPurpose(limit, poolBackends, t),
            draft: props.drafts[limit.key],
            busy: Boolean(props.busyKeys[limit.key]),
            rowError: props.rowErrors[limit.key] || null,
            rowNote: props.rowNotes[limit.key] || null,
            onDraft: props.onDraft,
            onDiscard: props.onDiscard,
            onSave: props.onSave,
          })
        }) })
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

function CapacityPage(props) {
  const ctx = props.ctx
  // 페이지 로컬 언어 오버라이드 (헬퍼 블록 주석 참조): 저장된 선택 → 호스트 앱
  // 로케일(useI18n().locale, 읽기 전용 초기값 소스) → 브라우저 → 'en'. 셀렉터
  // 변경은 이 페이지 상태만 바꾼다 — 앱 전체 display.language는 건드리지 않는다.
  const hostI18n = useI18n()
  const hostLocale = hostI18n && typeof hostI18n.locale === 'string' ? hostI18n.locale : null
  const browserLocale = typeof navigator !== 'undefined' ? navigator.language : null
  // setter 이름: setPageLocale — 앱 전역 세터(useI18n().setLocale)와 문자열이
  // 겹치면 '페이지 로컬 상태만 바꾼다'는 계약(정적 테스트가 단정)을 읽는 사람이
  // 오해한다. 개명은 동작 변화가 없는 순수 리네임이다.
  const [locale, setPageLocale] = useState(function () {
    return resolveInitialLocale(readStoredLocale(ctx), hostLocale, browserLocale)
  })
  const [localeFeedback, setLocaleFeedback] = useState('')
  // 로컬 번역기 — 자식은 t를 prop으로 받으므로 SDK 로케일 훅과 동일한 호출부
  // (위치 인수)를 유지한다.
  const t = function (key, ...args) { return bundleText(locale, key, args) }
  const [view, setView] = useState('capacity')
  const [drafts, setDrafts] = useState({})
  const [busyKeys, setBusyKeys] = useState({})
  const [rowErrors, setRowErrors] = useState({})
  const [rowNotes, setRowNotes] = useState({})
  // Issue #27: period-window drafts + the applied window, the purge scope
  // dropdown selections, and the purge control's result/busy/error state.
  const [usageFrom, setUsageFrom] = useState('')
  const [usageTo, setUsageTo] = useState('')
  // Issue #37: the preset behind the current From/To drafts; 'custom'
  // until a preset is chosen or a manual window is applied.
  const [usagePreset, setUsagePreset] = useState('custom')
  const [usageWindow, setUsageWindow] = useState(null)
  const [usageBoard, setUsageBoard] = useState('')
  const [usageProfile, setUsageProfile] = useState('')
  const [purgeResult, setPurgeResult] = useState(null)
  const [purgeBusy, setPurgeBusy] = useState(false)
  const [purgeError, setPurgeError] = useState(null)
  // Issue #27 review: the scope captured by the last dry-run; Confirm
  // re-sends exactly this scope, never a window that changed in between.
  const [purgeScope, setPurgeScope] = useState(null)
  const purgeInFlightRef = useRef(false)
  const queryClient = useQueryClient()

  const limitsQuery = useQuery({
    queryKey: LIMITS_QUERY_KEY,
    queryFn: function () {
      return ctx.rest('/limits')
    },
  })
  // Issue #27: an applied period window bounds the read via ?since/&until
  // (only non-empty bounds are sent). The window rides in the query key so a
  // re-apply refetches; the watermark is never moved by a read. 보드/프로필
  // 선택도 조회 조건이다 — 키에 싣면 변경 시 react-query가 자동으로 재조회하고,
  // queryFn은 비어있지 않을 때만 board/profile 파라미터를 싣는다.
  const usageQuery = useQuery({
    queryKey: USAGE_QUERY_KEY.concat(
      usageWindow ? [usageWindow.since || '', usageWindow.until || ''] : [],
      [usageBoard || '', usageProfile || ''],
    ),
    queryFn: function () {
      const params = []
      if (usageWindow && usageWindow.since) params.push('since=' + encodeURIComponent(usageWindow.since))
      if (usageWindow && usageWindow.until) params.push('until=' + encodeURIComponent(usageWindow.until))
      if (usageBoard) params.push('board=' + encodeURIComponent(usageBoard))
      // 프로필 와이어 키는 usage_profile — 게이트웨이 ?profile= 스코프 선택자와 충돌
      // 회피(보드와 달리). 보조 프로필 hijack → 404 방지. 레거시 하프·백엔드 동일 계약.
      if (usageProfile) params.push('usage_profile=' + encodeURIComponent(usageProfile))
      return ctx.rest('/usage' + (params.length ? '?' + params.join('&') : ''))
    },
    enabled: view === 'usage',
  })
  const outcomesQuery = useQuery({
    queryKey: OUTCOMES_QUERY_KEY.concat(
      usageWindow ? [usageWindow.since || '', usageWindow.until || ''] : [],
      [usageBoard || '', usageProfile || ''],
    ),
    queryFn: function () {
      const params = []
      if (usageWindow && usageWindow.since) params.push('since=' + encodeURIComponent(usageWindow.since))
      if (usageWindow && usageWindow.until) params.push('until=' + encodeURIComponent(usageWindow.until))
      if (usageBoard) params.push('board=' + encodeURIComponent(usageBoard))
      if (usageProfile) params.push('usage_profile=' + encodeURIComponent(usageProfile))
      return ctx.rest('/outcomes' + (params.length ? '?' + params.join('&') : ''))
    },
    enabled: view === 'outcomes',
  })
  // Issue #27: the purge scope dropdowns are best-effort lists; a failed
  // read simply offers no options beyond "All" (the endpoint never errors on
  // an unreadable board set or profiles dir).
  const scopesQuery = useQuery({
    queryKey: USAGE_SCOPES_QUERY_KEY,
    queryFn: function () {
      return ctx.rest('/usage/scopes')
    },
    enabled: view === 'usage' || view === 'outcomes',
  })
  const scopeBoards = Array.isArray(scopesQuery.data && scopesQuery.data.boards) ? scopesQuery.data.boards : []
  const scopeProfiles = Array.isArray(scopesQuery.data && scopesQuery.data.profiles) ? scopesQuery.data.profiles : []
  const saveMutation = useMutation({
    mutationFn: function (variables) {
      return ctx.rest('/limits', { method: 'PATCH', body: { key: variables.key, value: variables.value } })
    },
  })
  // Issue #27: the purge write path — dry-run unless confirm is true; the
  // body scopes to the board/profile dropdown selections plus the applied
  // period window when one is set.
  const purgeMutation = useMutation({
    mutationFn: function (variables) {
      const body = {}
      if (variables.board) body.board = variables.board
      if (variables.profile) body.profile = variables.profile
      if (variables.since) body.since = variables.since
      if (variables.until) body.until = variables.until
      if (variables.confirm) body.confirm = true
      return ctx.rest('/usage/purge', { method: 'POST', body: body })
    },
  })

  const data = limitsQuery.data
  const limits = Array.isArray(data && data.limits) ? data.limits : []
  const refreshing =
    limitsQuery.isFetching ||
    (view === 'usage' && usageQuery.isFetching) ||
    (view === 'outcomes' && outcomesQuery.isFetching)

  // Draft handlers live at page level (like the legacy bundle) so an edit
  // survives a tab switch and an in-flight save's note is never orphaned.
  const onDraft = function (key, value) {
    setDrafts(function (previous) {
      const next = Object.assign({}, previous)
      next[key] = value
      return next
    })
  }
  const onDiscard = function (key) {
    setDrafts(function (previous) {
      const next = Object.assign({}, previous)
      delete next[key]
      return next
    })
    setRowErrors(function (previous) {
      const next = Object.assign({}, previous)
      delete next[key]
      return next
    })
    setRowNotes(function (previous) {
      const next = Object.assign({}, previous)
      delete next[key]
      return next
    })
  }
  const onSave = function (limit) {
    const raw = drafts[limit.key]
    const invalid = validationKey(raw, limit.saved, keyMinimum(limit.key))
    if (invalid) {
      setRowErrors(function (previous) {
        const next = Object.assign({}, previous)
        next[limit.key] = { key: invalid, details: '' }
        return next
      })
      return
    }
    setRowErrors(function (previous) {
      const next = Object.assign({}, previous)
      delete next[limit.key]
      return next
    })
    setRowNotes(function (previous) {
      const next = Object.assign({}, previous)
      delete next[limit.key]
      return next
    })
    setBusyKeys(function (previous) {
      const next = Object.assign({}, previous)
      next[limit.key] = true
      return next
    })
    saveMutation.mutate(
      { key: limit.key, value: Number(raw) },
      {
        onSuccess: function () {
          onDiscard(limit.key)
          // The note describes what happens to the value JUST saved, keyed on
          // the key class and the loaded payload's regime flag — never on the
          // pre-save row's chip state (same contract as the legacy bundle).
          const isPoolKey = limit.key.indexOf(POOL_KEY_PREFIX) === 0
          const isLiveCap = LIVE_CAP_KEYS.indexOf(limit.key) !== -1
          const note = isPoolKey
            ? 'savePoolSuccess'
            : isLiveCap && data && data.live_caps
              ? 'saveLiveCapSuccess'
              : 'saveRestartSuccess'
          setRowNotes(function (previous) {
            const next = Object.assign({}, previous)
            next[limit.key] = note
            return next
          })
          queryClient.invalidateQueries({ queryKey: LIMITS_QUERY_KEY })
        },
        onError: function (error) {
          setRowErrors(function (previous) {
            const next = Object.assign({}, previous)
            next[limit.key] = describeError(error, 'save')
            return next
          })
        },
        onSettled: function () {
          setBusyKeys(function (previous) {
            const next = Object.assign({}, previous)
            delete next[limit.key]
            return next
          })
        },
      },
    )
  }

  // 언어 선택 → 상태 갱신 후 ctx.storage에 영속. 저장이 막히면(프라이빗 모드 등)
  // 이 페이지에서만 유효함을 피드백으로 알린다 — 레거시 chooseLocale 미러.
  const chooseLocale = function (nextLocale) {
    const safeLocale = normalizeLocale(nextLocale)
    if (!safeLocale) return
    setPageLocale(safeLocale)
    try {
      ctx.storage.set(LOCALE_STORAGE_KEY, safeLocale)
      setLocaleFeedback('savedForNextVisit')
    } catch (_error) {
      setLocaleFeedback('pageOnly')
    }
  }

  const refresh = function () {
    if (view === 'usage') {
      usageQuery.refetch()
    } else if (view === 'outcomes') {
      outcomesQuery.refetch()
    } else {
      limitsQuery.refetch()
    }
  }

  // Issue #27 review: any period-window or purge-scope change invalidates
  // a pending dry-run — its result (and the Confirm button) and its captured
  // scope — so a stale scope, especially a full-history one, can never be
  // committed by a second click.
  const invalidatePurge = function () {
    setPurgeResult(null)
    setPurgeError(null)
    setPurgeScope(null)
  }

  // Apply refetches with the bounded window; empty bounds clear it back to
  // the watermark window. The query key carries the window, so setting it
  // refetches /usage with ?since/&until.
  const applyUsageWindowValues = function (next, preset) {
    setUsageWindow(next.since || next.until ? next : null)
    setUsagePreset(preset)
    invalidatePurge()
  }
  // A manual Apply always falls back to 'custom' so a stale preset never
  // stays selected beside hand-edited bounds (Issue #37).
  const applyUsageWindow = function () {
    applyUsageWindowValues({ since: usageFrom.trim(), until: usageTo.trim() }, 'custom')
  }
  // Issue #37: a preset syncs the From/To drafts and setting the window
  // refetches /usage through the query key; 'custom' only marks the select.
  const chooseUsagePreset = function (value) {
    if (value === 'custom') {
      setUsagePreset('custom')
      return
    }
    const preset = USAGE_PERIOD_PRESETS.filter(function (entry) {
      return entry.value === value
    })[0]
    if (!preset || !preset.days) return
    const window = rollingPeriodWindow(preset.days)
    setUsageFrom(window.since)
    setUsageTo(window.until)
    applyUsageWindowValues(window, value)
  }

  // Issue #27: purge is a mutation — dry-run first (the endpoint deletes
  // nothing without confirm:true), then Confirm re-POSTs with confirm:true.
  // The rendered counts are exactly what the endpoint returns (task_runs and
  // profiles — no sessions field anymore).
  const runPurge = function (confirm) {
    // Synchronous in-flight guard: state updates are async, so a double
    // click in the same tick must not fire two commits.
    if (purgeInFlightRef.current) return
    if (confirm && !purgeScope) return
    purgeInFlightRef.current = true
    setPurgeBusy(true)
    setPurgeError(null)
    // Issue #27 review: Confirm commits the exact scope of the last
    // dry-run; a dry-run captures its scope so the second click can never
    // widen it to a window that changed in between.
    const scope = confirm ? purgeScope : {
      board: usageBoard,
      profile: usageProfile,
      since: (usageWindow && usageWindow.since) || '',
      until: (usageWindow && usageWindow.until) || '',
    }
    purgeMutation.mutate(
      {
        board: scope.board,
        profile: scope.profile,
        since: scope.since,
        until: scope.until,
        confirm: confirm,
      },
      {
        onSuccess: function (payload) {
          setPurgeResult(payload)
          if (!confirm) setPurgeScope({
            board: scope.board,
            profile: scope.profile,
            since: scope.since,
            until: scope.until,
          })
          // A committed purge changed the data the report reads; refetch so
          // the tab never shows pre-purge numbers as current.
          if (confirm) {
            usageQuery.refetch()
            queryClient.invalidateQueries({ queryKey: OUTCOMES_QUERY_KEY })
          }
        },
        onError: function (error) {
          setPurgeError(describeError(error, 'save'))
        },
        onSettled: function () {
          purgeInFlightRef.current = false
          setPurgeBusy(false)
        },
      },
    )
  }

  // One consolidated callout names every restart-gated saved value. Pool keys
  // are adapter-governed (restart_required null) and keep their distinction
  // on the pool card and settings rows instead.
  const poolBackends = {}
  ;(((data && data.usage) || {}).pools || []).forEach(function (pool) {
    poolBackends[String(pool.pool)] = pool.backend
  })
  const restartTitles = limits
    .filter(function (entry) {
      return entry.restart_required === true
    })
    .map(function (entry) {
      return settingTitle(entry, poolBackends, t)
    })

  const unappliedWindow =
    usageFrom.trim() !== ((usageWindow && usageWindow.since) || '') ||
    usageTo.trim() !== ((usageWindow && usageWindow.until) || '')

  let body
  if (limitsQuery.isError && !data) {
    body = jsxs(SectionCard, { title: t('pageTitle'), children: [
      jsx('p', { className: 'text-[0.8125rem]', role: 'alert', children: t('loadFailed') }),
      jsx(TechnicalDetails, { details: describeError(limitsQuery.error, 'load').details, label: t('technicalDetails') }),
      jsx('div', { children: jsx(ActionButton, { onClick: refresh, ariaLabel: t('retryLoad'), children: t('retry') }) }),
    ] })
  } else if (view === 'usage') {
    body = jsxs(Fragment, { children: [
      jsx(UsagePeriodControls, {
        t: t,
        from: usageFrom,
        to: usageTo,
        preset: usagePreset,
        busy: usageQuery.isFetching || purgeBusy,
        // Issue #27 review: editing a bound invalidates any pending
        // dry-run before Apply even lands the new window.
        onFrom: function (value) { setUsageFrom(value); invalidatePurge() },
        onTo: function (value) { setUsageTo(value); invalidatePurge() },
        onPreset: chooseUsagePreset,
        onApply: applyUsageWindow,
      }),
      jsx(UsagePurgePanel, {
        t: t,
        result: purgeResult,
        error: purgeError,
        busy: purgeBusy,
        boards: scopeBoards,
        profiles: scopeProfiles,
        board: usageBoard,
        profile: usageProfile,
        // Issue #27 review: changing either scope invalidates a pending
        // dry-run just like a period-window edit does.
        scope: purgeScope,
        unapplied: unappliedWindow,
        onBoard: function (value) { setUsageBoard(value); invalidatePurge() },
        onProfile: function (value) { setUsageProfile(value); invalidatePurge() },
        onDryRun: function () { runPurge(false) },
        onConfirm: function () { runPurge(true) },
      }),
      jsx(UsageView, { t: t, query: usageQuery, onRetry: function () { usageQuery.refetch() }, window: usageWindow }),
    ] })
  } else if (view === 'outcomes') {
    body = jsxs(Fragment, { children: [
      jsx(UsagePeriodControls, {
        t: t,
        from: usageFrom,
        to: usageTo,
        preset: usagePreset,
        busy: outcomesQuery.isFetching,
        onFrom: function (value) { setUsageFrom(value); invalidatePurge() },
        onTo: function (value) { setUsageTo(value); invalidatePurge() },
        onPreset: chooseUsagePreset,
        onApply: applyUsageWindow,
      }),
      jsx(UsageScopeControls, {
        t: t,
        busy: outcomesQuery.isFetching,
        boards: scopeBoards,
        profiles: scopeProfiles,
        board: usageBoard,
        profile: usageProfile,
        onBoard: function (value) { setUsageBoard(value); invalidatePurge() },
        onProfile: function (value) { setUsageProfile(value); invalidatePurge() },
      }),
      jsx(OutcomesView, { t: t, query: outcomesQuery, onRetry: function () { outcomesQuery.refetch() } }),
    ] })
  } else if (!data && !limitsQuery.isError) {
    // First load: hold the empty-state copy back — CapacityView would flash
    // "unavailable / enforcement unverified / no pools" for one frame before
    // the payload lands. Same loading-card pattern as the usage tab.
    body = jsx(SectionCard, {
      title: t('pageTitle'),
      children: jsx('p', {
        className: 'text-[0.8125rem] text-(--ui-text-tertiary)',
        'aria-live': 'polite',
        children: t('loading'),
      }),
    })
  } else {
    const staleBanner = limitsQuery.isError
      ? jsx(WarningBlock, { text: t('staleRefresh'), children:
          jsx(TechnicalDetails, { details: describeError(limitsQuery.error, 'load').details, label: t('technicalDetails') }) })
      : null
    // The banner names every restart-gated saved value; it shows on both the
    // capacity and settings views (the usage view carries its own states).
    const banner =
      restartTitles.length > 0
        ? jsx(WarningBlock, { text: t('restartBanner', restartTitles.join(' · ')), children: null })
        : null
    body = jsxs(Fragment, { children: [
      staleBanner,
      banner,
      view === 'settings'
        ? jsx(SettingsView, {
            t: t,
            data: data,
            poolBackends: poolBackends,
            drafts: drafts,
            busyKeys: busyKeys,
            rowErrors: rowErrors,
            rowNotes: rowNotes,
            onDraft: onDraft,
            onDiscard: onDiscard,
            onSave: onSave,
          })
        : jsx(CapacityView, { t: t, data: data }),
    ] })
  }

  return jsxs('div', { className: 'flex h-full flex-col gap-3 p-4 text-sm', children: [
    // 헤더 — 좌측 제목/부제, 우측 툴바(언어 셀렉터 → 새로고침). 헤더의 flex-wrap이
    // 좁은 폭에서 제목과 툴바가 겹치지 않게 나눈다(사용자 지정 배치).
    jsxs('header', { className: 'flex flex-wrap items-center gap-2', children: [
      jsxs('div', { className: 'min-w-0 flex-1', children: [
        jsx('h1', { className: 'text-[1rem] font-medium', children: t('pageTitle') }),
        jsx('p', { className: 'text-[0.75rem] text-(--ui-text-tertiary)', children: t('subtitle') }),
      ] }),
      // 우측 툴바 — 셀렉터가 새로고침 버튼 왼쪽에 나란히 놓인다. 헤더와 같은 관례를
      // 따라서(flex-wrap items-center gap-2) 좁은 폭에서 아래로 내려와도 정렬이 유지된다.
      jsxs('div', { className: 'flex flex-wrap items-center gap-2', children: [
        // 언어 셀렉터 — 페이지 로컬 오버라이드(위 헬퍼/핸들러 주석 참조). 라벨 클래스는
        // UsagePurgePanel의 scopeField와 동일 문자열이고, select는 ActionButton과 같은
        // 라인박스(py-1 + leading-4)라 수직 정렬이 어긋나지 않는다. 옵션 라벨은 endonym이라
        // 로케일 번들과 무관하게 항상 네 개가 보인다.
        jsxs('label', {
          className: 'flex items-center gap-1.5 text-[0.8125rem] font-medium',
          htmlFor: 'hkc-desktop-language',
          children: [
            jsx('span', { className: 'text-(--ui-text-tertiary)', children: t('language') }),
            jsx('select', {
              id: 'hkc-desktop-language',
              value: locale,
              'aria-label': t('language'),
              className: 'min-w-0 rounded-[2.5px] border border-(--ui-border) bg-transparent px-2 py-1 text-[0.8125rem] leading-4 outline-hidden focus-visible:border-ring',
              onChange: function (event) { chooseLocale(event.target.value) },
              children: NATIVE_LANGUAGES.map(function (option) {
                return jsx('option', { value: option.value, key: option.value, children: option.label })
              }),
            }),
          ],
        }),
        jsx(ActionButton, { onClick: refresh, disabled: refreshing, children: refreshing ? t('refreshing') : t('refresh') }),
      ] }),
    ] }),
    // 저장/페이지-전용 피드백 — 레거시 hkc-locale-feedback 미러(헤더 툴바의 셀렉터 바로 아래).
    localeFeedback
      ? jsx('p', {
          className: 'text-[0.75rem] text-(--ui-text-tertiary)',
          role: 'status',
          'aria-live': 'polite',
          children: t(localeFeedback),
        })
      : null,
    // 탭 행 — 언어 셀렉터를 헤더 툴바로 옮긴 뒤 복원: 이 한 줄이 곧 role=tablist로 탭 버튼만
    // 담는 단일 행이다(바깥 컨테이너 + 안쪽 div 이중 구조는 셀렉터가 여기 있을 때만 필요했다).
    // 경계선과 좁은 폭 줄바꿈을 행이 직접 갖는다.
    jsx('div', {
      className: 'flex flex-wrap items-center gap-1 border-b border-(--ui-border)',
      role: 'tablist',
      'aria-label': t('pageTitle'),
      children: TAB_VIEWS.map(function (tab) {
        const active = view === tab.id
        return jsx('button', {
          type: 'button',
          role: 'tab',
          key: tab.id,
          'aria-selected': active,
          className: cn(
            'cursor-pointer border-b-2 px-2.5 py-1 text-[0.8125rem] transition-colors',
            active
              ? 'border-(--ui-accent) font-medium text-foreground'
              : 'border-transparent text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover)',
          ),
          onClick: function () {
            setView(tab.id)
          },
          children: t(tab.labelKey),
        })
      }),
    }),
    jsx('div', { className: 'flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto', children: body }),
  ] })
}

export default {
  id: ID,
  name: 'Kanban Capacity',
  description:
    'Worker concurrency caps: used-vs-capacity, saved-vs-effective, restart_required labelling.',
  register(ctx) {
    ctx.i18n.register(LOCALES)
    ctx.registerMany([
      {
        id: 'route',
        area: ROUTES_AREA,
        data: { path: ROUTE },
        render: function () {
          return jsx(CapacityPage, { ctx: ctx })
        },
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: ROUTE, label: 'Kanban Capacity', codicon: 'graph' },
      },
    ])
  },
}
