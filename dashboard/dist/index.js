(function () {
  "use strict";

  const SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK || !window.__HERMES_PLUGINS__) return;

  const React = SDK.React;
  const hooks = SDK.hooks;
  const h = React.createElement;
  const API = "/api/plugins/hermes-kanban-capacity";
  const LOCALE_KEY = "hermes-kanban-capacity.locale";
  const GLOBAL_KEY = "kanban.max_in_progress";
  // The concurrency caps a v0.23.6+ dispatcher re-reads every tick (the
  // backend's LIVE_CAP_KEYS — pinned to Core's _LIVE_CAP_PARSERS by
  // tests/test_core_semantics_copy.py and cross-checked against this list
  // by tests/test_capacity_dashboard_plugin.py). The save-note copy picks
  // per-tick vs restart wording from this class plus the payload regime.
  const LIVE_CAP_KEYS = [
    "kanban.max_in_progress",
    "kanban.max_in_progress_per_profile",
    "kanban.max_spawn",
  ];
  const NATIVE_LANGUAGES = [
    { value: "ko", label: "한국어" },
    { value: "zh", label: "中文" },
    { value: "ja", label: "日本語" },
    { value: "en", label: "English" },
  ];

  const TRANSLATIONS = {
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
      usageMetric: "{used} used of {capacity}",
      capacityUnavailableUsage: "{used} used; capacity unavailable",
      zeroCapacityUsage: "{used} used; capacity 0",
      poolsSection: "Worker pool usage",
      profilesSection: "Per-profile running usage",
      settingsSection: "Settings",
      saved: "Saved",
      effective: "Effective",
      effectiveUnavailable: "Effective unavailable",
      restartRequired: "Restart required",
      restartBanner: "A Gateway restart is required for these saved values: {titles}",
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
      enforcementVerified: "Enforcement verified — {count} live gateway adapter(s)",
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
      saveFor: "Save {setting}",
      newValueFor: "New value for {setting}",
      gaugeLabel: "Usage: {used} of {capacity}",
      waitingLabel: "Waiting",
      waitingForWorkers: "{count} waiting for a worker",
      defaultWhenUnset: "Unset default (derived from host memory): {value}",
      currentStatus: "Current saved and effective status",
      retryLoad: "Retry loading limits",
      capacityTab: "Capacity",
      usageTab: "Usage",
      settingsTab: "Settings",
      usageWindowFull: "full history",
      usageWindowSince: "since {when}",
      usageRunsLabel: "runs",
      usageObservedLabel: "observed",
      usageUnobservedLabel: "unobserved",
      usageProcessedLabel: "Processed tokens",
      usageReadLabel: "read",
      usageWriteLabel: "write",
      usageUnobservedValue: "unobserved",
      usagePartialTitle: "Partial aggregation: unobserved usage is not zero.",
      usageReasonPrefix: "Unobserved reason: {reason} × {count}",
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
      usagePurgeWould: "Would purge {runs} runs — profiles: {profiles}",
      usagePurgeDone: "Purged {runs} runs — profiles: {profiles}",
      usagePurgeNoProfiles: "none",
      usagePurgeUnapplied: "Unapplied date edits are not in this purge — press Apply window first.",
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
      usageMetric: "{capacity}개 중 {used}개 사용",
      capacityUnavailableUsage: "사용량 {used}개 · 용량 확인 불가",
      zeroCapacityUsage: "용량 0개 · {used}개 사용",
      poolsSection: "작업자 풀 사용량",
      profilesSection: "프로필별 실행 사용량",
      settingsSection: "설정",
      saved: "저장됨",
      effective: "적용 중",
      effectiveUnavailable: "적용 값 확인 불가",
      restartRequired: "재시작 필요",
      restartBanner: "Gateway 재시작이 필요한 저장된 값: {titles}",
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
      enforcementVerified: "강제 확인됨 — 실행 중인 게이트웨이 어댑터 {count}개",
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
      saveFor: "{setting} 저장",
      newValueFor: "{setting} 새 값",
      gaugeLabel: "사용량: {capacity} 중 {used}",
      waitingLabel: "대기",
      waitingForWorkers: "워커 대기 {count}건",
      defaultWhenUnset: "미설정 시 기본값(호스트 메모리 파생): {value}",
      currentStatus: "현재 저장 및 적용 상태",
      retryLoad: "제한 정보 다시 불러오기",
      capacityTab: "수용량",
      usageTab: "사용량",
      settingsTab: "설정",
      usageWindowFull: "전체 이력",
      usageWindowSince: "{when} 이후",
      usageRunsLabel: "실행",
      usageObservedLabel: "관측",
      usageUnobservedLabel: "미관측",
      usageProcessedLabel: "처리 토큰",
      usageReadLabel: "입력",
      usageWriteLabel: "출력",
      usageUnobservedValue: "미관측",
      usagePartialTitle: "부분 집계: 미관측 사용량은 0이 아닙니다.",
      usageReasonPrefix: "미관측 사유: {reason} × {count}건",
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
      usagePurgeWould: "{runs}회 실행 삭제 예정 — 대상 프로필: {profiles}",
      usagePurgeDone: "{runs}회 실행 삭제 완료 — 대상 프로필: {profiles}",
      usagePurgeNoProfiles: "없음",
      usagePurgeUnapplied: "적용하지 않은 날짜 변경은 이 삭제에 반영되지 않습니다 — 먼저 기간 적용을 누르세요.",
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
      usageMetric: "已使用 {used} / {capacity}",
      capacityUnavailableUsage: "已用 {used}；容量不可用",
      zeroCapacityUsage: "容量为 0；已用 {used}",
      poolsSection: "工作器池用量",
      profilesSection: "按配置档查看运行用量",
      settingsSection: "设置",
      saved: "已保存",
      effective: "当前生效",
      effectiveUnavailable: "生效值不可用",
      restartRequired: "需要重启",
      restartBanner: "需要重启 Gateway 才能生效的已保存值：{titles}",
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
      enforcementVerified: "强制执行已验证 — {count} 个活动网关适配器",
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
      saveFor: "保存{setting}",
      newValueFor: "{setting}的新值",
      gaugeLabel: "用量：{used} / {capacity}",
      waitingLabel: "等待中",
      waitingForWorkers: "{count} 项等待工作器",
      defaultWhenUnset: "未设置时默认值（由主机内存推导）：{value}",
      currentStatus: "当前已保存和生效状态",
      retryLoad: "重新加载限制信息",
      capacityTab: "容量",
      usageTab: "用量",
      settingsTab: "设置",
      usageWindowFull: "全部历史",
      usageWindowSince: "自 {when} 起",
      usageRunsLabel: "运行",
      usageObservedLabel: "已观测",
      usageUnobservedLabel: "未观测",
      usageProcessedLabel: "已处理令牌",
      usageReadLabel: "读取",
      usageWriteLabel: "写入",
      usageUnobservedValue: "未观测",
      usagePartialTitle: "部分聚合：未观测用量不是零。",
      usageReasonPrefix: "未观测原因：{reason} × {count}",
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
      usagePurgeWould: "将清除 {runs} 次运行 — 受影响配置档：{profiles}",
      usagePurgeDone: "已清除 {runs} 次运行 — 受影响配置档：{profiles}",
      usagePurgeNoProfiles: "无",
      usagePurgeUnapplied: "未应用的日期编辑未包含在此次清除中——请先点击应用窗口。",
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
      usageMetric: "{capacity} 件中 {used} 件を使用",
      capacityUnavailableUsage: "使用数 {used} · 容量を利用できません",
      zeroCapacityUsage: "容量 0 · 使用数 {used}",
      poolsSection: "ワーカープールの使用量",
      profilesSection: "プロファイル別の実行使用量",
      settingsSection: "設定",
      saved: "保存済み",
      effective: "有効値",
      effectiveUnavailable: "有効値を確認できません",
      restartRequired: "再起動が必要",
      restartBanner: "Gateway の再起動が必要な保存済み値：{titles}",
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
      enforcementVerified: "強制実行を確認済み — 稼働中のゲートウェイアダプター {count} 個",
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
      saveFor: "{setting}を保存",
      newValueFor: "{setting}の新しい値",
      gaugeLabel: "使用量: {capacity} 中 {used}",
      waitingLabel: "待機中",
      waitingForWorkers: "{count} 件がワーカー待ち",
      defaultWhenUnset: "未設定時の既定値（ホストメモリから算出）: {value}",
      currentStatus: "現在の保存値と有効状態",
      retryLoad: "制限を再読み込み",
      capacityTab: "容量",
      usageTab: "使用量",
      settingsTab: "設定",
      usageWindowFull: "全履歴",
      usageWindowSince: "{when} 以降",
      usageRunsLabel: "実行",
      usageObservedLabel: "観測",
      usageUnobservedLabel: "未観測",
      usageProcessedLabel: "処理トークン",
      usageReadLabel: "入力",
      usageWriteLabel: "出力",
      usageUnobservedValue: "未観測",
      usagePartialTitle: "部分集計：未観測の使用量はゼロではありません。",
      usageReasonPrefix: "未観測理由: {reason} × {count}",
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
      usagePurgeWould: "{runs} 回の実行を削除します — 対象プロファイル：{profiles}",
      usagePurgeDone: "{runs} 回の実行を削除しました — 対象プロファイル：{profiles}",
      usagePurgeNoProfiles: "なし",
      usagePurgeUnapplied: "未適用の日付編集はこの削除に含まれません — 先に期間を適用してください。",
    },
  };

  function normalizeLocale(value) {
    if (typeof value !== "string") return null;
    const language = value.trim().split(/[-_]/)[0].toLowerCase();
    return Object.prototype.hasOwnProperty.call(TRANSLATIONS, language) ? language : null;
  }

  function resolveLocale(stored, host, browser) {
    return normalizeLocale(stored) || normalizeLocale(host) || normalizeLocale(browser) || "en";
  }

  function readStoredLocale() {
    try {
      return window.localStorage.getItem(LOCALE_KEY);
    } catch (_error) {
      return null;
    }
  }

  function text(locale, key, values) {
    const language = TRANSLATIONS[locale] || TRANSLATIONS.en;
    const template = language[key] || TRANSLATIONS.en[key] || key;
    return template.replace(/\{([^}]+)\}/g, function (_match, name) {
      return values && values[name] !== undefined ? String(values[name]) : "";
    });
  }

  function numeric(value) {
    if (value === null || value === undefined || value === "") return null;
    const result = Number(value);
    return Number.isFinite(result) ? result : null;
  }

  function tokenText(value, unobservedLabel) {
    // JSON integers only: mirrors the engine's valid_token and the slash
    // renderer's `type(x) is int` guard — a bool or float never prices a
    // token bucket. Missing counts render as the unobserved label, never 0.
    return typeof value === "number" && Number.isSafeInteger(value)
      ? value.toLocaleString("en-US")
      : unobservedLabel;
  }

  function usageReadSortKey(bucket) {
    // Read-side magnitude sorts numerically; unknown counts stay last,
    // never as zero (same rule as the slash renderer's _read_sort_key).
    for (const key of ["read_tokens", "known_only_read_tokens"]) {
      const value = bucket[key];
      if (typeof value === "number" && Number.isSafeInteger(value)) return value;
    }
    return -1;
  }

  function cacheHitLabel(row, bridgeProviders, t) {
    // Same invariant as the slash renderer's _cache_hit_text: a
    // host-declared bridge row never claims a measured share; a zero or
    // absent cache bucket cannot distinguish "no cache used" from "no cache
    // accounting" and renders unknown, never 0%; a positive mass rounding
    // below one renders <1%, never 0%.
    const provider = String(row.provider || "").trim().toLowerCase();
    if (bridgeProviders.indexOf(provider) >= 0) return t("usageCacheEstimate");
    const read = row.read_tokens;
    const cacheRead = row.cache_read_tokens;
    const readOk = typeof read === "number" && Number.isSafeInteger(read) && read > 0;
    const cacheOk = typeof cacheRead === "number" && Number.isSafeInteger(cacheRead) && cacheRead > 0;
    if (!readOk || !cacheOk) return t("usageCacheUnknown");
    const share = Math.round(cacheRead * 100 / read);
    return share === 0 ? t("usageCacheBelowOne") : share + "%";
  }

  function UsageTable(props) {
    // One track template for the whole table: the table element is the grid
    // that owns the columns and every row is a subgrid of it, so each column
    // is sized once from the widest cell across ALL rows. Per-row `auto`
    // tracks sized every row independently — a longer number widened that
    // row's column and the vertical rules landed at different x positions
    // per row (operator screenshot: ragged grid, READ/WRITE edges merging).
    // The 120px floor on the text column keeps narrow viewports scrolling
    // (the table's overflow-x) instead of collapsing the name column.
    const style = {
      "--hkc-usage-tracks": props.columns.map(function (column) {
        return column.track || (column.numeric ? "minmax(84px, auto)" : "minmax(120px, 1fr)");
      }).join(" "),
    };
    return h("div", { className: "hkc-usage-table", role: "table", style },
      h("div", { className: "hkc-usage-row hkc-usage-head", role: "row" },
        props.columns.map(function (column) {
          return h("span", {
            role: "columnheader",
            key: column.id,
            className: column.numeric ? "hkc-usage-numeric" : undefined,
          }, column.label);
        })),
      props.rows.map(function (row, index) {
        return h("div", { className: "hkc-usage-row", role: "row", key: String(row.key === undefined ? index : row.key) },
          props.columns.map(function (column) {
            return h("span", {
              role: "cell",
              key: column.id,
              className: "hkc-usage-cell" + (column.numeric ? " hkc-usage-numeric" : ""),
            },
              // 좁은 화면 스택용 컬럼 라벨(기본 은닉, 899px 이하에서 인라인
              // 표시) — 헤드 행의 로컬라이즈된 라벨을 그대로 재사용한다.
              h("span", { className: "hkc-usage-cell-label" }, column.label),
              column.cell(row));
          }));
      }));
  }

  function UsageReport(props) {
    const t = props.t;
    const envelope = props.envelope;
    if (!envelope) {
      return h("section", { className: "hkc-card hkc-load-state", "aria-live": "polite" },
        props.loading
          ? h("p", null, t("loading"))
          : h(React.Fragment, null,
              h("p", { className: "hkc-error" }, t("usageLoadFailed")),
              h("button", { type: "button", onClick: props.onRetry }, t("retryUsage"))));
    }
    if (!envelope.report) {
      return h("section", { className: "hkc-card" },
        h("p", { className: "hkc-error", role: "alert" }, t("usageUnavailableTitle")),
        envelope.error
          ? h(TechnicalDetails, { error: { message: String(envelope.error) }, label: t("technicalDetails") })
          : null,
        h("p", null, h("button", { type: "button", onClick: props.onRetry }, t("retryUsage"))));
    }
    const report = envelope.report;
    const overall = report.overall || {};
    const bridge = Array.isArray(envelope.bridge_providers) ? envelope.bridge_providers : [];
    const unobserved = t("usageUnobservedValue");
    const read = overall.known_only_read_tokens;
    const write = overall.known_only_output_tokens;
    const processed = typeof read === "number" && typeof write === "number" ? read + write : null;
    // An applied period window replaces the watermark label; with no explicit
    // window the watermark-based label still renders (full history when the
    // watermark is absent).
    const explicitWindow = props.window && (props.window.since || props.window.until) ? props.window : null;
    const windowLabel = explicitWindow
      ? (explicitWindow.since
          ? t("usageWindowSince", { when: explicitWindow.since })
            + (explicitWindow.until ? " – " + explicitWindow.until : "")
          : String(explicitWindow.until))
      : envelope.watermark && envelope.watermark.set_at
        ? t("usageWindowSince", { when: envelope.watermark.set_at })
        : t("usageWindowFull");
    const entries = function (source, keys) {
      return Object.keys(source || {}).map(function (key) {
        const bucket = source[key] || {};
        return Object.assign({ key: key }, bucket, keys && keys(bucket));
      }).sort(function (a, b) { return usageReadSortKey(b) - usageReadSortKey(a); });
    };
    const profiles = entries(overall.by_profile).map(function (row) {
      return Object.assign({ name: row.key }, row);
    });
    const models = entries(overall.by_model).map(function (row) {
      const name = row.provider && row.model && row.provider !== "unknown"
        ? row.provider + " · " + row.model
        : String(row.model || row.key);
      return Object.assign({ name: name }, row);
    });
    const boards = entries(report.boards).map(function (row) {
      return Object.assign({ name: row.key }, row);
    });
    const missing = overall.missing_reasons || {};
    const reasonLines = Object.keys(missing).map(function (reason) {
      return h("p", { className: "hkc-helper", key: reason }, t("usageReasonPrefix", { reason: reason, count: missing[reason] }));
    });
    return h(React.Fragment, null,
      h("section", { className: "hkc-card hkc-usage-headline" },
        h("h3", { className: "hkc-card-title" }, t("usageProcessedLabel")),
        h("p", { className: "hkc-helper" }, windowLabel),
        h("p", { className: "hkc-usage-total" }, tokenText(processed, unobserved)),
        h("p", { className: "hkc-helper" },
          t("usageReadLabel") + " " + tokenText(read, unobserved)
          + " · " + t("usageWriteLabel") + " " + tokenText(write, unobserved)),
        h("p", { className: "hkc-helper" },
          t("usageRunsLabel") + " " + tokenText(overall.runs, unobserved)
          + " · " + t("usageObservedLabel") + " " + tokenText(overall.known_runs, unobserved)
          + " · " + t("usageUnobservedLabel") + " " + tokenText(overall.unknown_runs, unobserved))),
      overall.coverage === "partial"
        ? h("div", { className: "hkc-warning", role: "alert" },
            h("p", null, t("usagePartialTitle")),
            reasonLines.length ? h("div", null, reasonLines) : null)
        : null,
      h("section", { className: "hkc-section" },
        h("h2", null, t("usageByProfileSection")),
        h("div", { className: "hkc-card" }, profiles.length ? h(UsageTable, {
          rows: profiles,
          columns: [
            { id: "profile", label: t("usageProfileColumn"), cell: function (r) { return r.name; } },
            { id: "read", label: t("usageReadColumn"), numeric: true, cell: function (r) { return tokenText(r.read_tokens, unobserved); } },
            { id: "write", label: t("usageWriteColumn"), numeric: true, cell: function (r) { return tokenText(r.write_tokens, unobserved); } },
            { id: "runs", label: t("usageRunsColumn"), numeric: true, cell: function (r) { return tokenText(r.runs, unobserved); } },
          ],
        }) : h("p", { className: "hkc-helper" }, t("usageNoProfiles")))),
      h("section", { className: "hkc-section" },
        h("h2", null, t("usageByModelSection")),
        h("div", { className: "hkc-card" }, models.length ? h(UsageTable, {
          rows: models,
          columns: [
            { id: "model", label: t("usageModelColumn"), cell: function (r) { return r.name; } },
            { id: "read", label: t("usageReadColumn"), numeric: true, cell: function (r) { return tokenText(r.read_tokens, unobserved); } },
            { id: "write", label: t("usageWriteColumn"), numeric: true, cell: function (r) { return tokenText(r.write_tokens, unobserved); } },
            { id: "cache", label: t("usageCacheColumn"), numeric: true, cell: function (r) { return cacheHitLabel(r, bridge, t); } },
            { id: "obs", label: t("usageObservedColumn"), numeric: true, cell: function (r) { return tokenText(r.known_observations, unobserved) + " / " + tokenText(r.observations, unobserved); } },
          ],
        }) : h("p", { className: "hkc-helper" }, t("usageNoModels")))),
      h("section", { className: "hkc-section" },
        h("h2", null, t("usageByBoardSection")),
        h("div", { className: "hkc-card" }, boards.length ? h(UsageTable, {
          rows: boards,
          columns: [
            { id: "board", label: t("usageBoardColumn"), cell: function (r) { return r.name; } },
            { id: "read", label: t("usageReadColumn"), numeric: true, cell: function (r) { return tokenText(r.known_only_read_tokens, unobserved); } },
            { id: "write", label: t("usageWriteColumn"), numeric: true, cell: function (r) { return tokenText(r.known_only_output_tokens, unobserved); } },
            { id: "runs", label: t("usageObservedColumn"), numeric: true, cell: function (r) { return tokenText(r.known_runs, unobserved) + " / " + tokenText(r.runs, unobserved); } },
          ],
        }) : h("p", { className: "hkc-helper" }, t("usageNoBoards")))));
  }

  // Issue #27: period-scoped read controls for the Usage tab. From/To are
  // native datetime-local pickers — the engine's parse_since reads
  // YYYY-MM-DDTHH:MM, and the browser sanitizes anything else to empty, so
  // invalid bounds simply drop out of the query. Apply refetches /usage
  // with only the non-empty bounds. The watermark window label still renders
  // when no explicit window is applied.
  // Issue #37: rolling period presets. The window ends now and starts
  // `days` earlier, formatted as the datetime-local values the From/To
  // inputs already speak (local time, seconds truncated by the input).
  function formatDateTimeLocalValue(date) {
    const pad = function (part) { return String(part).padStart(2, "0"); };
    return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate())
      + "T" + pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function rollingPeriodWindow(days) {
    const until = new Date();
    const since = new Date(until.getTime() - days * 24 * 60 * 60 * 1000);
    return { since: formatDateTimeLocalValue(since), until: formatDateTimeLocalValue(until) };
  }

  const USAGE_PERIOD_PRESETS = [
    { value: "1", days: 1, labelKey: "usagePeriodLast1Day" },
    { value: "7", days: 7, labelKey: "usagePeriodLast7Days" },
    { value: "30", days: 30, labelKey: "usagePeriodLast30Days" },
    { value: "custom", labelKey: "usagePeriodCustom" },
  ];

  function UsagePeriodControls(props) {
    return h("section", { className: "hkc-card hkc-usage-period" },
      h("div", { className: "hkc-usage-period-fields" },
        h("label", { className: "hkc-usage-period-field", htmlFor: "hkc-usage-from" },
          h("span", null, props.t("usagePeriodFrom")),
          h("input", {
            id: "hkc-usage-from",
            type: "datetime-local",
            value: props.from,
            "aria-label": props.t("usagePeriodFrom"),
            disabled: props.busy,
            onChange: function (event) { props.onFrom(event.target.value); },
          })),
        h("label", { className: "hkc-usage-period-field", htmlFor: "hkc-usage-to" },
          h("span", null, props.t("usagePeriodTo")),
          h("input", {
            id: "hkc-usage-to",
            type: "datetime-local",
            value: props.to,
            "aria-label": props.t("usagePeriodTo"),
            disabled: props.busy,
            onChange: function (event) { props.onTo(event.target.value); },
          })),
        h("label", { className: "hkc-usage-period-field", htmlFor: "hkc-usage-preset" },
          h("span", null, props.t("usagePeriodPreset")),
          h("select", {
            id: "hkc-usage-preset",
            value: props.preset,
            "aria-label": props.t("usagePeriodPreset"),
            disabled: props.busy,
            onChange: function (event) { props.onPreset(event.target.value); },
          },
            USAGE_PERIOD_PRESETS.map(function (preset) {
              return h("option", { value: preset.value, key: preset.value }, props.t(preset.labelKey));
            }))),
        h("button", {
          type: "button",
          disabled: props.busy,
          onClick: props.onApply,
        }, props.t("usagePeriodApply"))));
  }

  // Issue #27: the purge control. The board/profile dropdowns (best-effort
  // lists from /usage/scopes; the leading "All" option leaves that dimension
  // unscoped) and the applied period window scope the POST body. Dry-run
  // first (the endpoint deletes nothing without confirm:true), then a second
  // click commits. The counts rendered are exactly the endpoint's task_runs
  // and profiles — never fabricated, never zero-filled; errors[] render
  // verbatim when the endpoint returns them.
  function UsagePurgePanel(props) {
    const t = props.t;
    const result = props.result;
    const errors = result && Array.isArray(result.errors) ? result.errors : [];
    const boards = Array.isArray(props.boards) ? props.boards : [];
    const profileOptions = Array.isArray(props.profiles) ? props.profiles : [];
    const profilesText = result && Array.isArray(result.profiles) && result.profiles.length
      ? result.profiles.join(", ")
      : t("usagePurgeNoProfiles");
    const scopeField = function (id, labelKey, value, options, onChange) {
      return h("label", { className: "hkc-usage-period-field", htmlFor: id },
        h("span", null, t(labelKey)),
        h("select", {
          id: id,
          value: value,
          "aria-label": t(labelKey),
          disabled: props.busy,
          onChange: function (event) { onChange(event.target.value); },
        },
          h("option", { value: "" }, t("usageScopeAll")),
          options.map(function (option) {
            return h("option", { value: option, key: option }, option);
          })));
    };
    return h("section", { className: "hkc-card hkc-usage-purge" },
      h("div", { className: "hkc-usage-period-fields" },
        scopeField("hkc-usage-board", "usageScopeBoard", props.board, boards, props.onBoard),
        scopeField("hkc-usage-profile", "usageScopeProfile", props.profile, profileOptions, props.onProfile)),
      h("div", { className: "hkc-editor-actions" },
        h("button", {
          type: "button",
          disabled: props.busy,
          onClick: props.onDryRun,
        }, t("usagePurge")),
        result && result.commit === false
          ? h("button", {
              type: "button",
              disabled: props.busy || props.unapplied,
              onClick: props.onConfirm,
            }, t("usagePurgeConfirm"))
          : null),
      props.unapplied
        ? h("p", { className: "hkc-helper", role: "status" }, t("usagePurgeUnapplied"))
        : null,
      result && result.commit === false && props.scope
        ? h("p", { className: "hkc-helper" },
            t("usageScopeBoard") + ": " + (props.scope.board || t("usageScopeAll"))
            + " · " + t("usageScopeProfile") + ": " + (props.scope.profile || t("usageScopeAll"))
            + " · " + t("usagePeriodFrom") + ": " + (props.scope.since || "—")
            + " · " + t("usagePeriodTo") + ": " + (props.scope.until || "—"))
        : null,
      result
        ? h("p", { className: "hkc-helper", role: "status" },
            result.commit === true
              ? t("usagePurgeDone", { runs: result.task_runs, profiles: profilesText })
              : t("usagePurgeWould", { runs: result.task_runs, profiles: profilesText }))
        : null,
      errors.length
        ? h("div", { className: "hkc-error", role: "alert" },
            errors.map(function (entry, index) {
              return h("p", { key: String(index) }, String(entry));
            }))
        : null,
      props.error
        ? h("div", { className: "hkc-error", role: "alert" },
            h("span", null, t(props.error.key)),
            h(TechnicalDetails, { error: props.error, label: t("technicalDetails") }))
        : null);
  }

  function settingLabel(key) {
    if (key === "kanban.max_in_progress") return "settingGlobal";
    if (key === "kanban.max_in_progress_per_profile") return "settingPerProfile";
    if (key === "kanban.max_spawn") return "settingSpawn";
    if (key === "kanban.dispatch_interval_seconds") return "settingInterval";
    if (key === "kanban.failure_limit") return "settingFailureLimit";
    if (key === "kanban.dispatch_stale_timeout_seconds") return "settingStaleTimeout";
    return "settingPool";
  }

  // Mirror of the plugin API's KEY_MINIMUMS: stale timeout's 0 is a real
  // value ("disable stale detection"); every other key floors at 1.
  function keyMinimum(key) {
    return key === "kanban.dispatch_stale_timeout_seconds" ? 0 : 1;
  }

  function validationKey(raw, saved, minimum) {
    const floor = minimum === undefined ? 1 : minimum;
    if (raw === undefined || raw === "") return null;
    if (!/^\d+$/.test(String(raw)) || !Number.isSafeInteger(Number(raw)) || Number(raw) < floor) {
      return floor === 0 ? "validationIntegerZero" : "validationInteger";
    }
    if (saved !== null && saved !== undefined && Number(raw) === Number(saved)) {
      return "validationDifferent";
    }
    return null;
  }

  function describeError(error, action) {
    const details = String((error && error.message) || error || "");
    const statusMatch = details.match(/(?:^|\D)(\d{3})(?=\D|$)/);
    const status = statusMatch ? Number(statusMatch[1]) : null;
    let key;
    if (action === "load") {
      key = "loadFailed";
    } else if (status === 401) {
      key = "saveErrorAuth";
    } else if (status === 403) {
      key = "saveErrorForbidden";
    } else if (status === 503 && /externally managed/i.test(details)) {
      key = "saveErrorManaged";
    } else if (status === 400) {
      key = "saveErrorRejected";
    } else if (status !== null) {
      key = "saveErrorGeneric";
    } else {
      key = "networkError";
    }
    return { key: key, details: details };
  }

  function StatusChip(props) {
    // tone (optional) maps to hkc-chip--live/warning/danger; default stays neutral.
    const chipClass = "hkc-chip" + (props.tone ? " hkc-chip--" + props.tone : "");
    if (props.label !== undefined) {
      return h("span", { className: chipClass },
        h("span", { className: "hkc-chip-label" }, props.label),
        h("span", { className: "hkc-chip-value" }, props.value));
    }
    return h("span", { className: chipClass }, props.children);
  }

  function TechnicalDetails(props) {
    if (!props.error || !props.error.details) return null;
    return h("details", { className: "hkc-technical" },
      h("summary", null, props.label),
      h("pre", null, props.error.details));
  }

  // Issue #6: the single consolidated callout for every restart-gated saved
  // value — replaces the helper paragraph that repeated on every card.
  function RestartBanner(props) {
    return h("div", { className: "hkc-warning hkc-restart-banner", role: "status" },
      h(StatusChip, { tone: "warning" }, props.label),
      h("p", null, props.text));
  }

  function UsageMetric(props) {
    const used = numeric(props.used);
    const capacity = numeric(props.capacity);
    if (used === null || capacity === null) {
      return h("div", { className: "hkc-metric" },
        h("strong", { className: "hkc-metric-value" }, used === null ? props.unavailable : String(used)),
        h("span", { className: "hkc-helper" }, used === null ? props.label : props.capacityUnavailableLabel(used)));
    }
    const over = used > capacity;
    const percent = capacity > 0 ? Math.max(0, Math.min(100, Math.round((used / capacity) * 100))) : (used > 0 ? 100 : 0);
    const metric = capacity === 0 ? String(used) : String(used) + " / " + String(capacity);
    return h("div", { className: "hkc-metric" },
      h("strong", { className: "hkc-metric-value" }, metric),
      h("div", { className: "hkc-gauge", role: "img", "aria-label": props.ariaLabel(used, capacity) },
        h("div", { className: "hkc-gauge-track" },
          h("div", { className: "hkc-gauge-fill", style: { width: percent + "%" } }))),
      h("span", { className: "hkc-helper" }, capacity === 0 ? props.zeroCapacityLabel(used) : props.label),
      over ? h(StatusChip, { tone: "danger" }, props.overLabel) : null);
  }

  function EffectiveStatus(props) {
    const limit = props.limit || {};
    const saved = numeric(limit.saved);
    const effective = numeric(limit.effective);
    const savedValue = saved !== null
      ? String(saved)
      : (props.limit && limit.saved === null ? props.unset : props.unavailable);
    return h("div", { className: "hkc-status-list", "aria-label": props.ariaLabel },
      h(StatusChip, {
        label: props.savedLabel + ": ",
        value: savedValue,
      }),
      effective === null
        ? (limit.restart_required === true
            // The restart chip right below already states that the saved
            // value is not live; a second "unknown" chip is noise. Where no
            // restart marker is present (unverified pool rows), the unknown
            // chip stays — it is the only uncertainty signal.
            ? null
            : h(StatusChip, { tone: "warning" }, props.limit ? props.effectiveUnavailable : props.unavailable))
        : h(StatusChip, { label: props.effectiveLabel + ": ", value: String(effective) }),
      limit.restart_required === true
        ? h(StatusChip, { tone: "warning" }, props.restartLabel)
        : null);
  }

  function GlobalSummary(props) {
    const total = props.usage && props.usage.total;
    const backlog = props.usage && props.usage.backlog;
    const waiting = backlog ? numeric(backlog.total) : null;
    const limit = props.limits.find(function (entry) { return entry.key === GLOBAL_KEY; });
    const savedCap = limit ? limit.saved : undefined;
    const derivedDefault = limit && limit.saved === null ? numeric(limit.default_when_unset) : null;
    return h("article", { className: "hkc-card hkc-global-card" },
      // Issue #6: one heading per card — the section label is the title.
      h("h2", { className: "hkc-card-title" }, props.title),
      h(UsageMetric, {
        used: total && total.used,
        capacity: savedCap,
        unavailable: props.unavailable,
        capacityUnavailableLabel: props.capacityUnavailableLabel,
        zeroCapacityLabel: props.zeroCapacityLabel,
        label: props.savedCapLabel,
        overLabel: props.overLabel,
        ariaLabel: props.gaugeLabel,
      }),
      waiting !== null
        ? h("p", { className: "hkc-helper hkc-waiting" }, props.waitingForWorkers(waiting))
        : null,
      h(EffectiveStatus, {
        limit: limit,
        ariaLabel: props.statusLabel,
        savedLabel: props.savedLabel,
        effectiveLabel: props.effectiveLabel,
        effectiveUnavailable: props.effectiveUnavailable,
        restartLabel: props.restartLabel,
        unavailable: props.unavailable,
        unset: props.unset,
      }),
      derivedDefault !== null
        ? h("p", { className: "hkc-helper" }, props.defaultWhenUnset(derivedDefault))
        : null);
  }

  function enforcementChip(props) {
    const enf = props.enforcement || {};
    const state = enf.state;
    if (state === "verified") {
      const count = Array.isArray(enf.live_instances) ? enf.live_instances.length : 0;
      return h(StatusChip, { tone: "live" }, props.enforcementVerified(count));
    }
    if (state === "degraded") return h(StatusChip, { tone: "danger" }, props.enforcementDegraded);
    if (state === "disabled") return h(StatusChip, { tone: "danger" }, props.enforcementDisabled);
    return h(StatusChip, { tone: "warning" }, props.enforcementUnverified);
  }

  function PoolSummary(props) {
    const usage = props.usage || {};
    const pools = Array.isArray(usage.pools) ? usage.pools : [];
    if (usage.pools_available === false) {
      return h("article", { className: "hkc-card hkc-pool-card" },
        h("h2", { className: "hkc-card-title" }, props.title),
        h("div", { className: "hkc-status-list" }, enforcementChip(props)),
        h("p", { className: "hkc-empty" }, props.unavailable));
    }
    if (pools.length === 0) {
      return h("article", { className: "hkc-card hkc-pool-card" },
        h("h2", { className: "hkc-card-title" }, props.title),
        h("p", { className: "hkc-empty" }, props.empty));
    }
    return h("article", { className: "hkc-card hkc-pool-card" },
      h("h2", { className: "hkc-card-title" }, props.title),
      h("div", { className: "hkc-status-list" }, enforcementChip(props)),
      h("div", { className: "hkc-pool-list" }, pools.map(function (pool) {
        const limitKey = "kanban.worker_resources." + pool.pool + ".capacity";
        const limit = props.limits.find(function (entry) { return entry.key === limitKey; });
        return h("div", { className: "hkc-pool-row", key: String(pool.pool) },
          h("div", { className: "hkc-pool-heading" },
            h("strong", { className: "hkc-value-title" }, String(pool.pool || props.unavailable)),
            String(pool.backend) !== String(pool.pool)
              ? h("span", { className: "hkc-identifier" }, "[" + String(pool.backend || props.unavailable) + "]")
              : null),
          h(UsageMetric, {
            used: pool.used,
            capacity: limit && limit.saved === null ? null : pool.capacity,
            unavailable: props.unavailable,
            label: props.usageLabel,
            capacityUnavailableLabel: props.capacityUnavailableLabel,
            zeroCapacityLabel: props.zeroCapacityLabel,
            overLabel: props.overLabel,
            ariaLabel: props.gaugeLabel,
          }),
          h("div", { className: "hkc-status-list" },
            h(StatusChip, {
              label: props.savedLabel + ": ",
              value: limit && limit.saved === null
                ? props.unset
                : (limit && numeric(limit.saved) !== null ? String(limit.saved) : props.unavailable),
            }),
            null),
          purposeText(props, pool.backend));
      })));
  }

  function purposeText(props, backend) {
    const text = props.poolPurpose ? props.poolPurpose(backend) : null;
    return text ? h("p", { className: "hkc-helper hkc-pool-purpose" }, text) : null;
  }

  // One spec drives the header, every data cell, and the grid track list
  // (via --hkc-profile-tracks). Adding a column here is the only edit a
  // new column needs — the CSS row rule consumes the custom property, so
  // a hand-synced column count in style.css cannot drift (Issue #17:
  // a 4th cell shipped while the CSS grid stayed at 3 tracks).
  const PROFILE_COLUMNS = [
    {
      id: "profile",
      labelKey: "profileLabel",
      track: "minmax(0, 2fr)",
      cellClassName: "hkc-profile-id",
      cell: function (row) {
        return h("span", null, String(row.profile));
      },
    },
    {
      id: "running",
      labelKey: "runningLabel",
      track: "minmax(64px, 1fr)",
      cell: function (row, props) {
        return h("span", { className: "hkc-numeric" }, numeric(row.used) === null ? props.unavailable : String(row.used));
      },
    },
    {
      id: "waiting",
      labelKey: "waitingLabel",
      track: "minmax(64px, 1fr)",
      cell: function (row, props) {
        return h("span", { className: "hkc-numeric" }, numeric(row.waiting) === null ? props.unavailable : String(row.waiting));
      },
    },
    {
      id: "cap",
      labelKey: "capLabel",
      track: "minmax(0, 1.25fr)",
      cellClassName: "hkc-profile-cap",
      cell: function (row, props) {
        return h(React.Fragment, null,
          h("span", { className: "hkc-numeric" }, numeric(row.capacity) === null
            ? (row.capacity === null ? props.unset : props.unavailable)
            : String(row.capacity)),
          h("span", { className: "hkc-status-list" },
            row.restart_required === true
              ? h(StatusChip, { tone: "warning" }, props.restartLabel)
              : (row.capacity_effective !== null && row.capacity_effective !== undefined
                  ? null
                  : h(StatusChip, { tone: "warning" }, props.effectiveUnavailable))));
      },
    },
  ];
  const PROFILE_TRACKS_STYLE = {
    "--hkc-profile-tracks": PROFILE_COLUMNS.map(function (column) {
      return column.track;
    }).join(" "),
  };

  function ProfileSummary(props) {
    const rows = Array.isArray(props.usage && props.usage.per_profile) ? props.usage.per_profile : [];
    const usageUnavailable = Array.isArray(props.usageErrors) && props.usageErrors.some(function (error) {
      return typeof error === "string" && error.indexOf("per-profile usage unavailable:") === 0;
    });
    return h("article", { className: "hkc-card" },
      h("h2", { className: "hkc-card-title" }, props.title),
      rows.length === 0
        ? h("p", { className: "hkc-empty" }, usageUnavailable ? props.usageUnavailable : props.empty)
        : h("div", { className: "hkc-profile-table", role: "table" },
            h("div", { className: "hkc-profile-row hkc-profile-head", role: "row", style: PROFILE_TRACKS_STYLE },
              PROFILE_COLUMNS.map(function (column) {
                return h("span", { role: "columnheader", key: column.id }, props[column.labelKey]);
              })),
            rows.map(function (row) {
              return h("div", { className: "hkc-profile-row", role: "row", key: String(row.profile), style: PROFILE_TRACKS_STYLE },
                PROFILE_COLUMNS.map(function (column) {
                  return h("span", {
                    role: "cell",
                    key: column.id,
                    className: "hkc-profile-cell" + (column.cellClassName ? " " + column.cellClassName : ""),
                  },
                    h("span", { className: "hkc-cell-label" }, props[column.labelKey]),
                    column.cell(row, props));
                }));
            })));
  }

  function SettingEditor(props) {
    const limit = props.limit;
    const label = props.title;
    const draft = props.draft === undefined ? "" : String(props.draft);
    const minimum = keyMinimum(limit.key);
    const validation = validationKey(draft, limit.saved, minimum);
    // Issue #6: the saved value rides along as the input placeholder — the
    // draft itself stays blank, so an untouched field is never a save.
    const savedValue = numeric(limit.saved);
    // Mirror the per-key floor in the input attributes and hint copy: the
    // stale-timeout key accepts 0 ("disable stale detection"); the rest of
    // the whitelist floors at 1.
    const inputHint = props.t(minimum === 0 ? "inputHintZero" : "inputHint");
    const rowError = props.rowError;
    const rowNote = props.rowNote;
    return h("article", { className: "hkc-setting-card" },
      h("div", { className: "hkc-setting-summary" },
        h("h3", { className: "hkc-setting-title" }, label),
        h("code", { className: "hkc-key" }, limit.key),
        h(EffectiveStatus, {
          limit: limit,
          ariaLabel: props.statusLabel,
          savedLabel: props.savedLabel,
          effectiveLabel: props.effectiveLabel,
          effectiveUnavailable: props.effectiveUnavailable,
          restartLabel: props.restartLabel,
          unavailable: props.unavailable,
          unset: props.unset,
        }),
        limit.saved === null && numeric(limit.default_when_unset) !== null
          ? h("p", { className: "hkc-helper" }, props.defaultWhenUnset(numeric(limit.default_when_unset)))
          : null,
        props.purposeHint
          ? h("p", { className: "hkc-helper hkc-purpose-hint" }, props.purposeHint)
          : null),
      h("div", { className: "hkc-setting-controls" },
        h("input", {
          id: props.inputId,
          type: "number",
          min: String(minimum),
          step: "1",
          inputMode: "numeric",
          value: draft,
          placeholder: savedValue !== null ? String(savedValue) : props.unset,
          "aria-label": props.t("newValueFor", { setting: label }),
          "aria-describedby": props.hintId + (validation ? " " + props.validationId : ""),
          "aria-invalid": Boolean(validation),
          disabled: props.busy,
          onChange: function (event) { props.onDraft(limit.key, event.target.value); },
        }),
        h("span", { id: props.hintId, className: "hkc-helper" }, inputHint),
        validation ? h("span", { id: props.validationId, className: "hkc-inline-message", role: "status" }, props.t(validation)) : null,
        rowError ? h("div", { className: "hkc-error", role: "alert" },
          h("span", null, props.t(rowError.key)),
          h(TechnicalDetails, { error: rowError, label: props.technicalLabel })) : null,
        rowNote ? h("p", { className: "hkc-success", role: "status" }, props.t(rowNote)) : null,
        h("div", { className: "hkc-editor-actions" },
          h("button", {
            type: "button",
            disabled: props.busy || Boolean(validation) || draft === "",
            "aria-label": props.t("saveFor", { setting: label }),
            onClick: function () { props.onSave(limit.key); },
          }, props.busy ? props.savingLabel : props.saveLabel),
          draft !== "" ? h("button", {
            type: "button",
            disabled: props.busy,
            onClick: function () { props.onDiscard(limit.key); },
          }, props.discardLabel) : null)));
  }

  // One spec drives the tab strip; the header refresh button follows the
  // active view (Usage owns /usage; Capacity and Settings share /limits).
  const TAB_VIEWS = [
    { id: "capacity", labelKey: "capacityTab" },
    { id: "usage", labelKey: "usageTab" },
    { id: "settings", labelKey: "settingsTab" },
  ];

  function LimitsPage() {
    const hostContext = SDK.useI18n();
    const hostLocale = hostContext && typeof hostContext.locale === "string" ? hostContext.locale : null;
    const browserLocale = window.navigator && window.navigator.language;
    const [locale, setLocale] = hooks.useState(function () {
      return resolveLocale(readStoredLocale(), hostLocale, browserLocale);
    });
    const [localeFeedback, setLocaleFeedback] = hooks.useState("");
    const [data, setData] = hooks.useState(null);
    const [loadError, setLoadError] = hooks.useState(null);
    const [loading, setLoading] = hooks.useState(false);
    const [drafts, setDrafts] = hooks.useState({});
    const [busyKeys, setBusyKeys] = hooks.useState({});
    const [rowErrors, setRowErrors] = hooks.useState({});
    const [rowNotes, setRowNotes] = hooks.useState({});
    const [view, setView] = hooks.useState("capacity");
    const [usageEnvelope, setUsageEnvelope] = hooks.useState(null);
    const [usageError, setUsageError] = hooks.useState(null);
    const [usageLoading, setUsageLoading] = hooks.useState(false);
    // Issue #27: period-window drafts + the applied window, the purge scope
    // dropdown selections, and the purge control's result/busy/error state.
    const [usageFrom, setUsageFrom] = hooks.useState("");
    const [usageTo, setUsageTo] = hooks.useState("");
    // Issue #37: the preset behind the current From/To drafts; "custom"
    // until a preset is chosen or a manual window is applied.
    const [usagePreset, setUsagePreset] = hooks.useState("custom");
    const [usageWindow, setUsageWindow] = hooks.useState(null);
    const [usageBoard, setUsageBoard] = hooks.useState("");
    const [usageProfile, setUsageProfile] = hooks.useState("");
    // Issue #27: the scope dropdown option lists from /usage/scopes, loaded
    // with the Usage tab (null until the first load lands).
    const [usageScopes, setUsageScopes] = hooks.useState(null);
    const [purgeResult, setPurgeResult] = hooks.useState(null);
    const [purgeBusy, setPurgeBusy] = hooks.useState(false);
    const [purgeError, setPurgeError] = hooks.useState(null);
    // Issue #27 review: the scope captured by the last dry-run; Confirm
    // re-sends exactly this scope, never a window that changed in between.
    const [purgeScope, setPurgeScope] = hooks.useState(null);
    const purgeInFlightRef = hooks.useRef(false);

    const t = function (key, values) { return text(locale, key, values); };

    const load = hooks.useCallback(function () {
      setLoading(true);
      return SDK.fetchJSON(API + "/limits").then(function (payload) {
        setData(payload);
        setLoadError(null);
      }).catch(function (error) {
        setLoadError(describeError(error, "load"));
      }).finally(function () {
        setLoading(false);
      });
    }, []);

    hooks.useEffect(function () { load(); }, [load]);

    // Issue #27: an applied period window bounds the read via ?since/&until
    // (only non-empty bounds are sent); the watermark is never moved by a
    // read, so the same window can be re-applied on refresh. 보드/프로필
    // 선택도 조회 조건이다 — 빈 문자열(All)이면 파라미터를 싣지 않는다.
    const loadUsage = hooks.useCallback(function (window, board, profile) {
      setUsageLoading(true);
      const params = [];
      if (window && window.since) params.push("since=" + encodeURIComponent(window.since));
      if (window && window.until) params.push("until=" + encodeURIComponent(window.until));
      if (board) params.push("board=" + encodeURIComponent(board));
      // 프로필 와이어 키는 usage_profile — 게이트웨이가 ?profile=를 플러그인 요청의
      // 프로필 스코프 선택기로 쓰므로(보드와 달리) 그대로 보내면 보조 프로필을 고를
      // 때 그 스코프로 hijack돼 user 플러그인이 거부된다(404 "Plugin not found").
      if (profile) params.push("usage_profile=" + encodeURIComponent(profile));
      return SDK.fetchJSON(API + "/usage" + (params.length ? "?" + params.join("&") : "")).then(function (payload) {
        setUsageEnvelope(payload);
        setUsageError(null);
      }).catch(function (error) {
        setUsageError(describeError(error, "load"));
      }).finally(function () {
        setUsageLoading(false);
      });
    }, []);

    // Issue #27: the purge scope dropdowns are best-effort lists; a failed
    // read simply offers no options beyond "All" (the endpoint itself never
    // errors on an unreadable board set or profiles dir).
    const loadScopes = hooks.useCallback(function () {
      return SDK.fetchJSON(API + "/usage/scopes").then(function (payload) {
        setUsageScopes({
          boards: Array.isArray(payload && payload.boards) ? payload.boards : [],
          profiles: Array.isArray(payload && payload.profiles) ? payload.profiles : [],
        });
      }).catch(function () {
        setUsageScopes({ boards: [], profiles: [] });
      });
    }, []);

    hooks.useEffect(function () {
      if (view === "usage" && usageScopes === null) loadScopes();
    }, [view, usageScopes, loadScopes]);

    // The header refresh button follows the active tab: the Usage tab owns
    // its own report endpoint, so refreshing there must reload /usage with
    // the current window plus board/profile query scope.
    const refreshActive = hooks.useCallback(function () {
      if (view === "usage") return loadUsage(usageWindow, usageBoard, usageProfile);
      return load();
    }, [view, load, loadUsage, usageWindow, usageBoard, usageProfile]);

    // The usage engine scans every board DB and profile state DB; it loads
    // on first use of the tab, never alongside the capacity view.
    hooks.useEffect(function () {
      if (view === "usage" && usageEnvelope === null && !usageLoading && !usageError) loadUsage(usageWindow, usageBoard, usageProfile);
    }, [view, usageEnvelope, usageLoading, usageError, loadUsage, usageWindow, usageBoard, usageProfile]);

    // Issue #27 review: any period-window or purge-scope change invalidates
    // a pending dry-run — its result (and the Confirm button) and its
    // captured scope — so a stale scope, especially a full-history one, can
    // never be committed by a second click.
    const invalidatePurge = function () {
      setPurgeResult(null);
      setPurgeError(null);
      setPurgeScope(null);
    };
    // Apply refetches with the bounded window; empty bounds clear it back to
    // the watermark window. 보드/프로필 선택은 유지된 조회 조건이다.
    const applyUsageWindowValues = function (next, preset) {
      const bounded = next.since || next.until ? next : null;
      setUsageWindow(bounded);
      setUsagePreset(preset);
      invalidatePurge();
      return loadUsage(bounded, usageBoard, usageProfile);
    };
    // A manual Apply always falls back to "custom" so a stale preset never
    // stays selected beside hand-edited bounds (Issue #37).
    const applyUsageWindow = function () {
      return applyUsageWindowValues(
        { since: usageFrom.trim(), until: usageTo.trim() }, "custom");
    };
    // Issue #37: a preset syncs the From/To drafts and queries immediately;
    // "custom" only marks the select — the user edits and Applies as before.
    const chooseUsagePreset = function (value) {
      if (value === "custom") {
        setUsagePreset("custom");
        return;
      }
      const preset = USAGE_PERIOD_PRESETS.filter(function (entry) {
        return entry.value === value;
      })[0];
      if (!preset || !preset.days) return;
      const window = rollingPeriodWindow(preset.days);
      setUsageFrom(window.since);
      setUsageTo(window.until);
      return applyUsageWindowValues(window, value);
    };

    // Issue #27: purge is a mutation — dry-run first (the endpoint deletes
    // nothing without confirm:true), then Confirm re-POSTs with confirm:true.
    // The body scopes to the board/profile dropdown selections plus the
    // applied period window; the rendered counts are exactly what the
    // endpoint returns (task_runs and profiles — no sessions field anymore).
    const runPurge = function (confirm) {
      // Synchronous in-flight guard: state updates are async, so a double
      // click in the same tick must not fire two commits.
      if (purgeInFlightRef.current) return;
      if (confirm && !purgeScope) return;
      purgeInFlightRef.current = true;
      setPurgeBusy(true);
      setPurgeError(null);
      // Issue #27 review: Confirm commits the exact scope of the last
      // dry-run; a dry-run captures its scope so the second click can never
      // widen it to a window that changed in between.
      const scope = confirm ? purgeScope : {
        board: usageBoard,
        profile: usageProfile,
        since: (usageWindow && usageWindow.since) || "",
        until: (usageWindow && usageWindow.until) || "",
      };
      const body = {};
      if (scope.board) body.board = scope.board;
      if (scope.profile) body.profile = scope.profile;
      if (scope.since) body.since = scope.since;
      if (scope.until) body.until = scope.until;
      if (confirm) body.confirm = true;
      return SDK.fetchJSON(API + "/usage/purge", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }).then(function (payload) {
        setPurgeResult(payload);
        if (!confirm) setPurgeScope({
          board: scope.board,
          profile: scope.profile,
          since: scope.since,
          until: scope.until,
        });
        // A committed purge changed the data the report reads; refetch so the
        // tab never shows pre-purge numbers as current (현재 조회 조건 유지).
        if (confirm) loadUsage(usageWindow, usageBoard, usageProfile);
      }).catch(function (error) {
        setPurgeError(describeError(error, "save"));
      }).finally(function () {
        purgeInFlightRef.current = false;
        setPurgeBusy(false);
      });
    };

    const chooseLocale = function (nextLocale) {
      const safeLocale = normalizeLocale(nextLocale);
      if (!safeLocale) return;
      setLocale(safeLocale);
      try {
        window.localStorage.setItem(LOCALE_KEY, safeLocale);
        setLocaleFeedback("savedForNextVisit");
      } catch (_error) {
        setLocaleFeedback("pageOnly");
      }
    };

    const setDraft = function (key, value) {
      setDrafts(function (previous) {
        const next = Object.assign({}, previous);
        next[key] = value;
        return next;
      });
      setRowErrors(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
      setRowNotes(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
    };

    const discardDraft = function (key) {
      setDrafts(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
      setRowErrors(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
    };

    const save = function (key) {
      const raw = drafts[key];
      const limit = (data && Array.isArray(data.limits) ? data.limits : []).find(function (entry) { return entry.key === key; });
      const invalid = validationKey(raw === undefined ? "" : String(raw), limit && limit.saved,
        keyMinimum(limit ? limit.key : ""));
      if (!limit || invalid || raw === undefined || raw === "") return;
      const value = Number(raw);
      setBusyKeys(function (previous) {
        const next = Object.assign({}, previous);
        next[key] = true;
        return next;
      });
      setRowErrors(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
      setRowNotes(function (previous) {
        const next = Object.assign({}, previous);
        delete next[key];
        return next;
      });
      return SDK.fetchJSON(API + "/limits", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: key, value: value }),
      }).then(function () {
        setDrafts(function (previous) {
          const next = Object.assign({}, previous);
          delete next[key];
          return next;
        });
        setRowNotes(function (previous) {
          const next = Object.assign({}, previous);
          // The note describes what happens to the value JUST saved, keyed
          // on the key class and the loaded payload's regime flag — never
          // on the pre-save row's chip state: a boot-fresh cap row in the
          // boot-loaded regime would otherwise mislabel the note (the write
          // itself re-arms the restart requirement), pool copy must not leak
          // onto global keys, and the timing keys stay restart-worded in
          // every regime (they are boot-loaded even on a live-cap core).
          const isPoolKey = key.indexOf("kanban.worker_resources.") === 0;
          const isLiveCap = LIVE_CAP_KEYS.indexOf(key) !== -1;
          next[key] = isPoolKey
            ? "savePoolSuccess"
            : (isLiveCap && data && data.live_caps ? "saveLiveCapSuccess" : "saveRestartSuccess");
          return next;
        });
        return load();
      }).catch(function (error) {
        const described = describeError(error, "save");
        setRowErrors(function (previous) {
          const next = Object.assign({}, previous);
          next[key] = described;
          return next;
        });
      }).finally(function () {
        setBusyKeys(function (previous) {
          const next = Object.assign({}, previous);
          delete next[key];
          return next;
        });
      });
    };

    const limits = data && Array.isArray(data.limits) ? data.limits : [];
    const usage = data && data.usage ? data.usage : {};
    const savedLabel = t("saved");
    const effectiveLabel = t("effective");
    const unavailable = t("unavailable");
    const unset = t("unset");
    const effectiveUnavailable = t("effectiveUnavailable");
    const restartLabel = t("restartRequired");
    const overLabel = t("overCapacity");
    const statusLabel = t("currentStatus");
    const gaugeLabel = function (used, capacity) { return t("gaugeLabel", { used: used, capacity: capacity }); };
    const capacityUnavailableLabel = function (used) {
      return t("capacityUnavailableUsage", { used: used });
    };
    const zeroCapacityLabel = function (used) {
      return t("zeroCapacityUsage", { used: used });
    };
    const poolBackends = {};
    (((data && data.usage) || {}).pools || []).forEach(function (pool) {
      poolBackends[String(pool.pool)] = pool.backend;
    });
    const poolPurpose = function (backend) {
      if (backend === "local") return t("poolHintLocal");
      if (backend === "cloud") return t("poolHintCloud");
      return null;
    };
    // Pool rows share one config-key shape; the title must say which backend
    // the pool guards (hardware vs quota), resolved the same way as the
    // purpose hint: live usage classification first, config-declared fallback.
    const settingTitle = function (limit) {
      const poolMatch = /^kanban\.worker_resources\.(.+)\.capacity$/.exec(limit.key);
      if (poolMatch) {
        const backend = poolBackends[poolMatch[1]] || limit.backend;
        if (backend === "local") return t("settingPoolLocal");
        if (backend === "cloud") return t("settingPoolCloud");
        return t("settingPool");
      }
      return t(settingLabel(limit.key));
    };
    const settingPurpose = function (limit) {
      const key = limit.key;
      if (key === GLOBAL_KEY) return t("globalHint");
      if (key === "kanban.max_in_progress_per_profile") return t("perProfileHint");
      if (key === "kanban.max_spawn") return t("spawnHint");
      if (key === "kanban.dispatch_interval_seconds") return t("intervalHint");
      if (key === "kanban.failure_limit") return t("failureLimitHint");
      if (key === "kanban.dispatch_stale_timeout_seconds") return t("staleTimeoutHint");
      const poolMatch = /^kanban\.worker_resources\.(.+)\.capacity$/.exec(key);
      if (poolMatch) {
        // usage.pools is empty when pool usage is unavailable; the
        // limit entry always carries the config-declared backend.
        return poolPurpose(poolBackends[poolMatch[1]] || limit.backend);
      }
      return null;
    };
    // Issue #6: one consolidated callout names every restart-gated saved
    // value. Pool keys are adapter-governed (restart_required null) and keep
    // their distinction on the pool card and settings rows instead.
    const restartTitles = limits
      .filter(function (entry) { return entry.restart_required === true; })
      .map(settingTitle);

    const unappliedWindow =
      usageFrom.trim() !== ((usageWindow && usageWindow.since) || "")
      || usageTo.trim() !== ((usageWindow && usageWindow.until) || "");

    return h("main", { className: "hkc" },
      h("header", { className: "hkc-header" },
        h("div", { className: "hkc-title-block" },
          h("h1", null, t("pageTitle")),
          h("p", { className: "hkc-helper" }, t("subtitle"))),
        h("div", { className: "hkc-header-actions" },
          h("label", { className: "hkc-language-field", htmlFor: "hkc-language" },
            h("span", null, t("language")),
            h("select", {
              id: "hkc-language",
              value: locale,
              onChange: function (event) { chooseLocale(event.target.value); },
            }, NATIVE_LANGUAGES.map(function (option) {
              return h("option", { value: option.value, key: option.value }, option.label);
            }))),
          h("button", {
            type: "button",
            onClick: refreshActive,
            disabled: loading || usageLoading,
            "aria-label": t(view === "usage" ? "retryUsage" : "retryLoad"),
          }, loading || usageLoading ? t("refreshing") : t("refresh")))),
      // Issue #6: the tab strip owns its own row instead of competing with
      // the title and the header actions in one crowded line.
      h("div", { className: "hkc-tabs", role: "tablist", "aria-label": t("pageTitle") },
        TAB_VIEWS.map(function (tab) {
          return h("button", {
            type: "button",
            role: "tab",
            key: tab.id,
            "aria-selected": view === tab.id,
            className: "hkc-tab" + (view === tab.id ? " hkc-tab-active" : ""),
            onClick: function () { setView(tab.id); },
          }, t(tab.labelKey));
        })),
      localeFeedback ? h("p", { className: "hkc-helper hkc-locale-feedback", role: "status", "aria-live": "polite" }, t(localeFeedback)) : null,
      view === "usage" && usageError && usageEnvelope ? h("div", { className: "hkc-warning", role: "alert" },
        h("p", null, t("staleRefresh")),
        h(TechnicalDetails, { error: usageError, label: t("technicalDetails") })) : null,
      view === "usage"
        ? h(React.Fragment, null,
            h(UsagePeriodControls, {
              t: t,
              from: usageFrom,
              to: usageTo,
              preset: usagePreset,
              busy: usageLoading || purgeBusy,
              // Issue #27 review: editing a bound invalidates any pending
              // dry-run before Apply even lands the new window.
              onFrom: function (value) { setUsageFrom(value); invalidatePurge(); },
              onTo: function (value) { setUsageTo(value); invalidatePurge(); },
              onPreset: chooseUsagePreset,
              onApply: applyUsageWindow,
            }),
            h(UsagePurgePanel, {
              t: t,
              result: purgeResult,
              error: purgeError,
              busy: purgeBusy,
              boards: usageScopes ? usageScopes.boards : [],
              profiles: usageScopes ? usageScopes.profiles : [],
              board: usageBoard,
              profile: usageProfile,
              scope: purgeScope,
              unapplied: unappliedWindow,
              // Issue #27 review: changing either scope invalidates a pending
              // dry-run just like a period-window edit does. 보드/프로필은
              // 삭제 스코프 역할과 함께 리포트 조회 조건에도 즉시 반영한다.
              onBoard: function (value) { setUsageBoard(value); invalidatePurge(); loadUsage(usageWindow, value, usageProfile); },
              onProfile: function (value) { setUsageProfile(value); invalidatePurge(); loadUsage(usageWindow, usageBoard, value); },
              onDryRun: function () { runPurge(false); },
              onConfirm: function () { runPurge(true); },
            }),
            h(UsageReport, {
              t: t,
              envelope: usageEnvelope,
              loading: usageLoading,
              onRetry: function () { loadUsage(usageWindow, usageBoard, usageProfile); },
              window: usageWindow,
            }))
        : h(React.Fragment, null,
            loadError && data ? h("div", { className: "hkc-warning", role: "alert" },
              h("p", null, t("staleRefresh")),
              h(TechnicalDetails, { error: loadError, label: t("technicalDetails") })) : null,
            !data
              ? h("section", { className: "hkc-card hkc-load-state", "aria-live": "polite" },
                  loading
                    ? h("p", null, t("loading"))
                    : h(React.Fragment, null,
                        h("p", { className: "hkc-error" }, t(loadError ? loadError.key : "loadFailed")),
                        h("button", { type: "button", onClick: load }, t("retry")),
                        h(TechnicalDetails, { error: loadError, label: t("technicalDetails") })))
              : h(React.Fragment, null,
                  restartTitles.length > 0
                    ? h(RestartBanner, {
                        label: restartLabel,
                        text: t("restartBanner", { titles: restartTitles.join(" · ") }),
                      })
                    : null,
                  view === "settings"
                    ? h("article", { className: "hkc-card hkc-settings-card" },
                        h("h2", { className: "hkc-card-title" }, t("settingsSection")),
                        limits.map(function (limit, index) {
                          const keyId = "hkc-setting-" + index;
                          return h(SettingEditor, {
                            key: limit.key,
                            inputId: keyId,
                            hintId: keyId + "-hint",
                            validationId: keyId + "-validation",
                            limit: limit,
                            draft: drafts[limit.key],
                            busy: Boolean(busyKeys[limit.key]),
                            rowError: rowErrors[limit.key],
                            rowNote: rowNotes[limit.key],
                            t: t,
                            savedLabel: savedLabel,
                            effectiveLabel: effectiveLabel,
                            effectiveUnavailable: effectiveUnavailable,
                            restartLabel: restartLabel,
                            unavailable: unavailable,
                            unset: unset,
                            statusLabel: statusLabel,
                            technicalLabel: t("technicalDetails"),
                            title: settingTitle(limit),
                            defaultWhenUnset: function (value) { return t("defaultWhenUnset", { value: value }); },
                            purposeHint: settingPurpose(limit),
                            saveLabel: t("save"), savingLabel: t("saving"),
                            discardLabel: t("discard"),
                            onDraft: setDraft, onDiscard: discardDraft, onSave: save,
                          });
                        }))
                    : h("div", { className: "hkc-monitor-grid" },
                        h(GlobalSummary, {
                          title: t("globalSection"), usage: usage, limits: limits,
                          savedCapLabel: t("savedCap"), unavailable: unavailable,
                          capacityUnavailableLabel: capacityUnavailableLabel,
                          zeroCapacityLabel: zeroCapacityLabel,
                          savedLabel: savedLabel, effectiveLabel: effectiveLabel,
                          effectiveUnavailable: effectiveUnavailable, restartLabel: restartLabel,
                          overLabel: overLabel,
                          statusLabel: statusLabel, gaugeLabel: gaugeLabel, unset: unset,
                          waitingForWorkers: function (count) { return t("waitingForWorkers", { count: count }); },
                          defaultWhenUnset: function (value) { return t("defaultWhenUnset", { value: value }); },
                        }),
                        h(ProfileSummary, {
                          title: t("profilesSection"), usage: usage, empty: t("noProfiles"),
                          usageErrors: data && data.usage_errors,
                          usageUnavailable: t("profileUsageUnavailable"),
                          profileLabel: t("profile"), runningLabel: t("running"),
                          waitingLabel: t("waitingLabel"),
                          capLabel: t("savedCap"), unavailable: unavailable,
                          effectiveUnavailable: effectiveUnavailable, restartLabel: restartLabel,
                        }),
                        h(PoolSummary, {
                          title: t("poolsSection"), usage: usage, limits: limits,
                          empty: t("noPools"), unavailable: t("poolUsageUnavailable"),
                          capacityUnavailableLabel: capacityUnavailableLabel, unset: unset,
                          zeroCapacityLabel: zeroCapacityLabel,
                          savedLabel: savedLabel, effectiveLabel: effectiveLabel,
                          restartLabel: restartLabel,
                          enforcement: data && data.enforcement,
                          enforcementVerified: function (count) { return t("enforcementVerified", { count: count }); },
                          enforcementDegraded: t("enforcementDegraded"),
                          enforcementDisabled: t("enforcementDisabled"),
                          enforcementUnverified: t("enforcementUnverified"),
                          usageLabel: t("used") + " / " + t("capacity"),
                          overLabel: overLabel, gaugeLabel: gaugeLabel,
                          poolPurpose: poolPurpose,
                        })))));
  }

  window.__HERMES_PLUGINS__.register("hermes-kanban-capacity", LimitsPage);
})();