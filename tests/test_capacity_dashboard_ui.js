// Genuine React/ReactDOM + jsdom regression suite for kanban-capacity.
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const { createRequire } = require('module');

// DASH_REQUIRE_ROOT pins the Core node-deps root (a Core package.json, e.g.
// <core>/web/package.json); there is no repository-local fallback.
const dashRoot = process.env.DASH_REQUIRE_ROOT;
if (!dashRoot) {
  console.error('DASH_REQUIRE_ROOT must point at a Core package.json (e.g. <core>/web/package.json)');
  process.exit(4);
}
const requireCore = createRequire(dashRoot);
const { JSDOM } = requireCore('jsdom');
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://localhost/',
});
global.window = dom.window;
global.document = dom.window.document;
global.navigator = dom.window.navigator;
global.IS_REACT_ACT_ENVIRONMENT = true;
global.window.MouseEvent = dom.window.MouseEvent;

const React = requireCore('react');
const { act } = React;
const { createRoot } = requireCore('react-dom/client');
const BUNDLE_PATH = path.resolve(__dirname, '../dashboard/dist/index.js');
const CSS_PATH = path.resolve(__dirname, '../dashboard/dist/style.css');
const bundleCode = fs.readFileSync(BUNDLE_PATH, 'utf8');
const cssCode = fs.readFileSync(CSS_PATH, 'utf8');
const API = '/api/plugins/hermes-kanban-capacity/limits';
const LOCALE_KEY = 'hermes-kanban-capacity.locale';

function makePayload() {
  return {
    limits: [
      { key: 'kanban.max_in_progress', saved: 16, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.max_in_progress_per_profile', saved: 8, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.max_spawn', saved: 8, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.dispatch_interval_seconds', saved: 30, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.failure_limit', saved: 3, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.dispatch_stale_timeout_seconds', saved: 900, effective: null, restart_required: true, reason: 'boot-loaded' },
      { key: 'kanban.worker_resources.local-serial-llm.capacity', saved: 5, effective: null, restart_required: null, reason: 'enforcement requires a gateway-side admission adapter; this plugin reports saved values only', backend: 'local' },
      { key: 'kanban.worker_resources.cloud-parallel-llm.capacity', saved: 12, effective: null, restart_required: null, reason: 'enforcement requires a gateway-side admission adapter; this plugin reports saved values only', backend: 'cloud' },
    ],
    usage: {
      total: { used: 17, capacity: 16, capacity_effective: null, restart_required: true },
      pools: [
        { pool: 'local-serial-llm', backend: 'local', used: 5, capacity: 5 },
        { pool: 'cloud-parallel-llm', backend: 'cloud', used: 4, capacity: 12 },
      ],
      per_profile: [
        { profile: 'tester-1', used: 2, waiting: 3, capacity: 8, capacity_effective: null, restart_required: true },
      ],
      backlog: { ready: 2, review: 1, total: 3 },
      pools_available: true,
    },
    layers_independent: true,
    enforcement: {
      state: 'verified',
      live_instances: [{
        profile: null, gateway_pid: 4242, proc_start_ticks: 999, state: 'ok',
        adapter_version: '0.1.0', core_version: '0.23.5',
        installed_at: '2026-11-29T00:00:00Z', marker: 'default.json',
      }],
      stale_markers: 0,
      errors: [],
    },
  };
}

function setupEnvironment(options = {}) {
  let registeredComponent = null;
  const apiCalls = [];
  const handler = options.fetchJSON || (async (url, init) => {
    if (init && init.method === 'PATCH') return { ok: true };
    return makePayload();
  });
  Object.defineProperty(window.navigator, 'language', {
    configurable: true,
    value: options.browserLocale || 'en-US',
  });
  window.__HERMES_PLUGINS__ = {
    register: (name, component) => {
      assert.strictEqual(name, 'hermes-kanban-capacity');
      registeredComponent = component;
    },
  };
  window.__HERMES_PLUGIN_SDK__ = {
    React,
    hooks: React,
    useI18n: () => ({ locale: options.hostLocale || 'en' }),
    fetchJSON: (url, init) => {
      apiCalls.push({ url, init: init || null });
      return handler(url, init || {});
    },
  };
  new Function(bundleCode)();
  assert(registeredComponent, 'Limits page registers with the manifest identity');
  return { Component: registeredComponent, apiCalls };
}

function setInputValue(input, value) {
  const tracker = input._valueTracker;
  if (tracker) tracker.setValue('');
  const set = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  set.call(input, value);
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
}

function buttonByLabel(label) {
  return [...document.querySelectorAll('button')].find(button => button.getAttribute('aria-label') === label);
}

function buttonByText(label) {
  return [...document.querySelectorAll('button')].find(button => button.textContent === label);
}

async function openTab(label) {
  await act(async () => buttonByText(label).dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
}

async function mount(options = {}) {
  if (!options.preserveStorage) window.localStorage.clear();
  const { Component, apiCalls } = setupEnvironment(options);
  const root = createRoot(document.getElementById('root'));
  await act(async () => root.render(React.createElement(Component)));
  return { root, apiCalls };
}

async function unmount(root) {
  await act(async () => root.unmount());
  document.getElementById('root').replaceChildren();
}

function extractTranslations() {
  const startToken = 'const TRANSLATIONS = ';
  const endToken = ';\n\n  function normalizeLocale';
  const start = bundleCode.indexOf(startToken);
  const end = bundleCode.indexOf(endToken, start);
  assert(start >= 0 && end > start, 'Plugin-local translation map is present');
  const expression = bundleCode.slice(start + startToken.length, end);
  return new Function('return (' + expression + ');')();
}

// Minimal CSS specificity counter for the flat selectors in style.css:
// ids, classes/attributes/pseudo-classes, element names. :not(x) contributes
// its argument's specificity. Scoped to what this stylesheet needs — this is
// not a general CSS parser.
function specificityOf(selector) {
  const normalized = selector.replace(/:not\(([^)]*)\)/g, (_match, inner) => ' ' + inner.trim() + ' ');
  let a = 0;
  let b = 0;
  let c = 0;
  const tokenRe = /#[\w-]+|\.[\w-]+|\[[^\]]*\]|::[\w-]+|:[\w-]+|[a-zA-Z][\w-]*|[>+~*]/g;
  let token;
  while ((token = tokenRe.exec(normalized)) !== null) {
    const value = token[0];
    if (value.startsWith('#')) a += 1;
    else if (value.startsWith('.') || value.startsWith('[')) b += 1;
    else if (value.startsWith('::')) c += 1;
    else if (value.startsWith(':')) b += 1;
    else if (value === '*' || value === '>' || value === '+' || value === '~') { /* no contribution */ }
    else c += 1;
  }
  return [a, b, c];
}

function beatsSpecificity(candidate, rival) {
  for (let i = 0; i < 3; i += 1) {
    if (candidate[i] !== rival[i]) return candidate[i] > rival[i];
  }
  return false;
}

function minimalUsagePayload() {
  return {
    watermark: { since: 1795972042, set_at: '2026-11-30T02:07:22' },
    bridge_providers: [],
    error: null,
    report: {
      schema_id: 'kanban-usage-read-v3',
      read_only: true,
      overall: {
        runs: 1, known_runs: 1, unknown_runs: 0, coverage: 'complete',
        known_only_read_tokens: 100, known_only_output_tokens: 10,
        by_profile: { 'tester-1': { runs: 1, read_tokens: 100, write_tokens: 10 } },
        by_model: { 'host/model-x': { provider: 'host', model: 'model-x', observations: 1, known_observations: 1, read_tokens: 100, write_tokens: 10 } },
      },
      boards: { 'test-board': { runs: 1, known_runs: 1, known_only_read_tokens: 100, known_only_output_tokens: 10 } },
    },
  };
}

async function runTests() {
  console.log('Running kanban-capacity real React ' + React.version + ' regression suite...');

  // Identity, route, product copy and preserved usage relationships.
  {
    const { root, apiCalls } = await mount({ hostLocale: 'en-US' });
    assert.strictEqual(apiCalls.length, 1);
    assert.strictEqual(apiCalls[0].url, API);
    assert(document.body.textContent.includes('Kanban Capacity'));
    assert(document.body.textContent.includes('17 / 16'), 'Global usage remains distinct from pool sums');
    assert(document.body.textContent.includes('Over capacity'), 'Usage above a shrunken cap stays visible');
    assert(document.body.textContent.includes('local-serial-llm'));
    assert(document.body.textContent.includes('[local]'));
    assert(document.body.textContent.includes('cloud-parallel-llm'));
    assert(document.body.textContent.includes('tester-1'));
    assert(document.body.textContent.includes('3 waiting for a worker'), 'Queue backlog is surfaced');
    assert(document.body.textContent.includes('Waiting'), 'Per-profile waiting column');
    assert(document.body.textContent.includes('bound concurrent workers on host hardware'), 'local pool states the resource it bounds');
    assert(document.body.textContent.includes('bound API quota and cost'), 'cloud pool states the resource it bounds');
    assert(document.body.textContent.includes('Restart required'));
    const profileCapCell = document.querySelector('.hkc-profile-cap');
    assert(profileCapCell && profileCapCell.textContent.includes('Restart required')
      && !profileCapCell.textContent.includes('Effective unavailable'),
      'profile cap cell states restart without a duplicate unknown chip');
    assert(document.body.textContent.includes('Saved: 5'));
    assert(document.body.textContent.includes('Enforcement verified — 1 live gateway adapter(s)'), 'pool badge from live markers');
    assert(!document.body.textContent.includes('Live · next claim'), 'the fabricated live-claim chip is gone');
    // Issue #6: one heading per monitoring card, and one consolidated
    // restart callout instead of a helper paragraph repeated per card.
    assert.deepStrictEqual(
      [...document.querySelectorAll('h2')].map(heading => heading.textContent),
      ['Global running usage', 'Per-profile running usage', 'Worker pool usage'],
      'Monitoring cards carry a single heading each; settings live in their own tab'
    );
    assert.strictEqual(document.querySelectorAll('h3').length, 0, 'no nested card-title headings shadow the section headings');
    const banner = document.querySelector('.hkc-restart-banner');
    assert(banner, 'the consolidated restart callout renders once');
    assert(banner.textContent.includes('Global concurrency limit')
      && banner.textContent.includes('Stale reclaim timeout (seconds)'),
      'the callout names the restart-gated saved values');
    assert(!banner.textContent.includes('worker pool capacity'), 'adapter-governed pool keys stay out of the callout');
    assert(!document.body.textContent.includes('A Gateway restart is required for this saved value to apply.'),
      'the repeated per-card helper paragraph is gone');
    // Issue #6: configuration moved to its own tab; the setting-row
    // contracts hold inside the Settings view.
    await openTab('Settings');
    assert(document.body.textContent.includes('Per-board concurrency cap'), 'max_spawn is a per-board concurrency cap, not a per-tick budget (Core _tick_spawn_budget docstring)');
    assert(document.body.textContent.includes('NOT a per-tick batch size'), 'spawn hint negates the per-tick misreading');
    assert(document.body.textContent.includes('across every board on this host'), 'global cap hint says host-level across boards, not profiles');
    assert(document.body.textContent.includes('Local worker pool capacity') && document.body.textContent.includes('Cloud worker pool capacity'),
      'pool setting titles name the backend each pool guards');
    assert(document.body.textContent.includes('Effective unavailable'));
    // Redundant-unknown rule: a boot-loaded row whose restart chip already
    // states "saved is not live" must not also carry an unknown-effective
    // chip; an unverified pool row (restart_required null) keeps it alone.
    const globalSettingRow = [...document.querySelectorAll('.hkc-setting-card')]
      .find(card => card.querySelector('.hkc-key') && card.querySelector('.hkc-key').textContent === 'kanban.max_in_progress');
    assert(globalSettingRow, 'global cap setting row renders');
    assert(globalSettingRow.textContent.includes('Restart required'), 'boot-loaded row states the restart requirement');
    assert(!globalSettingRow.textContent.includes('Effective unavailable'),
      'boot-loaded row drops the redundant unknown chip behind the restart chip');
    const poolSettingRow = [...document.querySelectorAll('.hkc-setting-card')]
      .find(card => card.querySelector('.hkc-key') && card.querySelector('.hkc-key').textContent.includes('worker_resources'));
    assert(poolSettingRow && poolSettingRow.textContent.includes('Effective unavailable'),
      'unverified pool row keeps the only uncertainty chip');

    // Explicit locale selection re-renders immediately and persists, without an API request.
    const selector = document.querySelector('#hkc-language');
    for (const [locale, title] of [
      ['en', 'Kanban Capacity'],
      ['zh', 'Kanban Capacity'],
      ['ja', 'Kanban Capacity'],
      ['ko', 'Kanban Capacity'],
    ]) {
      selector.value = locale;
      await act(async () => selector.dispatchEvent(new window.Event('change', { bubbles: true })));
      assert.strictEqual(selector.value, locale);
      assert(document.body.textContent.includes(title));
      assert.strictEqual(window.localStorage.getItem(LOCALE_KEY), locale);
      assert.strictEqual(apiCalls.length, 1, 'Changing language does not call the limits API');
    }
    assert(!JSON.stringify(apiCalls).includes(LOCALE_KEY), 'Locale never enters API requests');
    await unmount(root);

    // A stored selection wins on the next visit even if host/browser locales differ.
    const next = await mount({ hostLocale: 'zh-CN', browserLocale: 'ja-JP', preserveStorage: true });
    assert.strictEqual(document.querySelector('#hkc-language').value, 'ko');
    assert(document.body.textContent.includes('Kanban Capacity'));
    await unmount(next.root);
    console.log('Identity, usage semantics and explicit locale persistence passed.');
  }

  // Memory-derived default cap is shown when the global cap is unset, and
  // only then (Issue #9: "Unset" must not read as "unlimited").
  {
    const { root } = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url, init) => {
        if (init && init.method === 'PATCH') return { ok: true };
        const payload = makePayload();
        payload.limits[0] = {
          key: 'kanban.max_in_progress', saved: null, effective: null,
          restart_required: true, reason: 'boot-loaded', default_when_unset: 6,
        };
        payload.usage.total = { used: 4, capacity: null, capacity_effective: null, restart_required: true };
        return payload;
      },
    });
    assert(document.body.textContent.includes('Saved: Unset'));
    assert(document.body.textContent.includes('Unset default (derived from host memory): 6'),
      'The Core memory-derived default for unset is surfaced as the default, not the live value');
    await unmount(root);

    const configured = await mount({ hostLocale: 'en-US' });
    assert(!document.body.textContent.includes('Unset default'),
      'A configured cap never shows the derived-default hint');
    await unmount(configured.root);
    console.log('Memory-derived default-for-unset display passed.');
  }

  // First-use browser fallback, invalid-storage fallback, host precedence and regional subtags.
  {
    window.localStorage.clear();
    let mounted = await mount({ hostLocale: 'fr-FR', browserLocale: 'zh-CN' });
    assert.strictEqual(document.querySelector('#hkc-language').value, 'zh');
    assert(document.body.textContent.includes('Kanban Capacity'));
    await unmount(mounted.root);

    mounted = await mount({ hostLocale: 'ja-JP', browserLocale: 'ko-KR' });
    assert.strictEqual(document.querySelector('#hkc-language').value, 'ja');
    assert(document.body.textContent.includes('Kanban Capacity'));
    await unmount(mounted.root);

    window.localStorage.setItem(LOCALE_KEY, 'not-a-supported-locale');
    mounted = await mount({ hostLocale: 'ko-KR', browserLocale: 'en-US', preserveStorage: true });
    assert.strictEqual(document.querySelector('#hkc-language').value, 'ko');
    assert(document.body.textContent.includes('Kanban Capacity'));
    await unmount(mounted.root);

    window.localStorage.setItem(LOCALE_KEY, 'ja-JP');
    mounted = await mount({ hostLocale: 'ko-KR', browserLocale: 'zh-CN', preserveStorage: true });
    assert.strictEqual(document.querySelector('#hkc-language').value, 'ja');
    assert(document.body.textContent.includes('Kanban Capacity'));
    await unmount(mounted.root);
    console.log('First-use, host/browser ordering, invalid stored locale and regional fallback passed.');
  }

  // Storage failures do not prevent the in-page locale switch.
  {
    const originalSetItem = window.Storage.prototype.setItem;
    const mounted = await mount({ hostLocale: 'en', browserLocale: 'en' });
    window.Storage.prototype.setItem = function () { throw new Error('storage disabled'); };
    const selector = document.querySelector('#hkc-language');
    selector.value = 'zh';
    await act(async () => selector.dispatchEvent(new window.Event('change', { bubbles: true })));
    assert.strictEqual(selector.value, 'zh');
    assert(document.body.textContent.includes('Kanban Capacity'));
    assert(document.body.textContent.includes('仅此页面'));
    assert.strictEqual(mounted.apiCalls.length, 1);
    window.Storage.prototype.setItem = originalSetItem;
    await unmount(mounted.root);
    console.log('Storage failure fallback passed.');
  }

  // Translation coverage is exhaustive and key parity is exact across supported locales.
  {
    const translations = extractTranslations();
    assert.deepStrictEqual(Object.keys(translations).sort(), ['en', 'ja', 'ko', 'zh']);
    const expected = Object.keys(translations.en).sort();
    for (const locale of ['ko', 'zh', 'ja']) {
      assert.deepStrictEqual(Object.keys(translations[locale]).sort(), expected, locale + ' translation key parity');
    }
    console.log('Four-locale translation key parity passed.');
  }

  // Empty and unavailable usage are distinct and never rendered as fabricated zeroes.
  {
    const emptyPayload = makePayload();
    emptyPayload.limits[0].saved = null;
    emptyPayload.usage.total = { used: null, capacity: null };
    emptyPayload.usage.pools = [];
    emptyPayload.usage.per_profile = [];
    const empty = await mount({ fetchJSON: async () => emptyPayload });
    assert(document.body.textContent.includes('Unavailable'));
    assert(document.body.textContent.includes('No worker resource pools configured.'));
    assert(document.body.textContent.includes('No profiles are currently running.'));
    assert(!document.body.textContent.includes('0 / 0'));
    // Issue #6: with no pool rows rendered, the config-declared purpose
    // hints live on the Settings tab rows.
    await openTab('Settings');
    assert(document.body.textContent.includes('bound concurrent workers on host hardware'),
      'pool purpose hint survives unavailable usage via the config-declared backend');
    assert(document.body.textContent.includes('bound API quota and cost'),
      'cloud pool hint survives unavailable usage via the config-declared backend');
    await unmount(empty.root);

    // Boot-applied observation: when the dispatcher lock holder demonstrably
    // booted the current config, rows publish the effective value and carry
    // neither a restart claim nor an unknown chip.
    const bootFreshPayload = makePayload();
    bootFreshPayload.limits.find(row => row.key === 'kanban.max_in_progress').effective = 16;
    bootFreshPayload.limits.find(row => row.key === 'kanban.max_in_progress').restart_required = false;
    bootFreshPayload.usage.total.capacity_effective = 16;
    bootFreshPayload.usage.total.restart_required = false;
    bootFreshPayload.usage.per_profile.forEach(row => {
      row.capacity_effective = row.capacity;
      row.restart_required = false;
    });
    const bootFresh = await mount({ fetchJSON: async () => bootFreshPayload });
    {
      const freshProfileCap = document.querySelector('.hkc-profile-cap');
      assert(freshProfileCap && !freshProfileCap.textContent.includes('Restart required')
        && !freshProfileCap.textContent.includes('Effective unavailable'),
        'boot-applied profile cap cell carries no status chips');
      await openTab('Settings');
      const globalRow = [...document.querySelectorAll('.hkc-setting-card')]
        .find(card => card.querySelector('.hkc-key') && card.querySelector('.hkc-key').textContent === 'kanban.max_in_progress');
      assert(globalRow.textContent.includes('Effective: 16'), 'boot-applied row publishes the observed effective value');
      assert(!globalRow.textContent.includes('Restart required'), 'boot-applied row drops the stale restart claim');
      assert(!globalRow.textContent.includes('Effective unavailable'), 'boot-applied row carries no unknown chip');
    }
    await unmount(bootFresh.root);

    const unconfiguredPoolPayload = makePayload();
    unconfiguredPoolPayload.limits.find(row => row.key === 'kanban.worker_resources.local-serial-llm.capacity').saved = null;
    unconfiguredPoolPayload.limits.find(row => row.key === 'kanban.worker_resources.local-serial-llm.capacity').effective = null;
    unconfiguredPoolPayload.usage.pools[0].capacity = null;
    unconfiguredPoolPayload.usage.pools[0].used = 0;
    unconfiguredPoolPayload.usage.per_profile[0].capacity = null;
    const unconfiguredPool = await mount({ fetchJSON: async () => unconfiguredPoolPayload });
    assert(document.body.textContent.includes('0 used; capacity unavailable'));
    assert(document.body.textContent.includes('Saved: Unset'));
    assert(!document.body.textContent.includes('0 / 0'));
    await openTab('Settings');
    assert(document.body.textContent.includes('Effective unavailable'),
      'the unverified pool settings row keeps the only uncertainty chip');
    await unmount(unconfiguredPool.root);

    const zeroCapacityPayload = makePayload();
    zeroCapacityPayload.limits.find(row => row.key === 'kanban.worker_resources.local-serial-llm.capacity').saved = 0;
    zeroCapacityPayload.usage.pools[0].capacity = 0;
    zeroCapacityPayload.usage.pools[0].used = 0;
    const zeroCapacity = await mount({ fetchJSON: async () => zeroCapacityPayload });
    assert(document.body.textContent.includes('0 used; capacity 0'));
    assert(document.body.textContent.includes('Saved: 0'));
    assert(document.body.textContent.includes('Enforcement verified'), 'zero-capacity pool still reports marker-observed enforcement');
    assert(!document.body.textContent.includes('0 / 0'));
    await unmount(zeroCapacity.root);

    const profileErrorPayload = makePayload();
    profileErrorPayload.usage.per_profile = [];
    profileErrorPayload.usage_errors = ['per-profile usage unavailable: RuntimeError: internal-path'];
    const profileError = await mount({ fetchJSON: async () => profileErrorPayload });
    assert(document.body.textContent.includes('Profile usage is unavailable.'));
    assert(!document.body.textContent.includes('internal-path'), 'Backend usage errors are mapped, not shown as primary copy');
    await unmount(profileError.root);

    const unavailablePayload = makePayload();
    unavailablePayload.usage.pools = [];
    unavailablePayload.usage.pools_available = false;
    const unavailable = await mount({ fetchJSON: async () => unavailablePayload });
    assert(document.body.textContent.includes('Pool usage is unavailable.'));
    assert(!document.body.textContent.includes('No worker resource pools configured.'));
    await unmount(unavailable.root);
    console.log('Empty, partial and unavailable usage rendering passed.');
  }

  // Issue #15 — live-cap regime (v0.23.6+): the three concurrency caps carry
  // neither a restart claim nor an unknown chip, the consolidated callout
  // names only the still-boot-loaded timing keys, and save outcomes key on
  // the key class plus the payload's regime flag — never the pool copy on a
  // global key, never a restart claim on a live cap.
  {
    const livePayload = makePayload();
    livePayload.live_caps = true;
    for (const row of livePayload.limits) {
      if (['kanban.max_in_progress', 'kanban.max_in_progress_per_profile', 'kanban.max_spawn'].includes(row.key)) {
        row.effective = row.saved;
        row.restart_required = false;
        row.reason = 'live-cap: re-read every dispatcher tick';
      }
    }
    livePayload.usage.total.capacity_effective = livePayload.usage.total.capacity;
    livePayload.usage.total.restart_required = false;
    livePayload.usage.per_profile.forEach(row => {
      row.capacity_effective = row.capacity;
      row.restart_required = false;
    });
    const liveMounted = await mount({ hostLocale: 'en-US', fetchJSON: async () => livePayload });
    assert(document.body.textContent.includes('Effective: 16'),
      'live cap publishes the saved value as effective');
    const liveProfileCap = document.querySelector('.hkc-profile-cap');
    assert(liveProfileCap && !liveProfileCap.textContent.includes('Restart required')
      && !liveProfileCap.textContent.includes('Effective unavailable'),
      'live-regime profile cap cell carries no status chips');
    const liveBanner = document.querySelector('.hkc-restart-banner');
    assert(liveBanner, 'the callout still renders for the boot-loaded timing keys');
    assert(liveBanner.textContent.includes('Dispatch interval (seconds)')
      && liveBanner.textContent.includes('Consecutive failure limit')
      && liveBanner.textContent.includes('Stale reclaim timeout (seconds)'),
      'the callout names the still-boot-loaded timing keys');
    assert(!liveBanner.textContent.includes('Global concurrency limit')
      && !liveBanner.textContent.includes('Per-board concurrency cap'),
      'live caps never enter the restart callout');
    await openTab('Settings');
    const capRow = [...document.querySelectorAll('.hkc-setting-card')]
      .find(card => card.querySelector('.hkc-key')
        && card.querySelector('.hkc-key').textContent === 'kanban.max_in_progress');
    assert(capRow.textContent.includes('Effective: 16'), 'live cap row publishes the effective value');
    assert(!capRow.textContent.includes('Restart required'), 'live cap row drops the restart claim');
    assert(!capRow.textContent.includes('Effective unavailable'), 'live cap row carries no unknown chip');
    const timingRow = [...document.querySelectorAll('.hkc-setting-card')]
      .find(card => card.querySelector('.hkc-key')
        && card.querySelector('.hkc-key').textContent === 'kanban.failure_limit');
    assert(timingRow.textContent.includes('Restart required'),
      'timing keys stay restart-gated in the live regime');
    await unmount(liveMounted.root);

    // Save outcomes per key class under the live flag: cap -> per-tick
    // application, timing key -> restart, pool key -> adapter copy.
    let current = livePayload;
    const savedMount = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (_url, init) => {
        if (init && init.method === 'PATCH') {
          const body = JSON.parse(init.body);
          const row = current.limits.find(entry => entry.key === body.key);
          if (row) {
            row.saved = body.value;
            if (row.effective !== null && row.effective !== undefined) row.effective = body.value;
          }
          return { ok: true };
        }
        return JSON.parse(JSON.stringify(current));
      },
    });
    await openTab('Settings');
    const capInput = document.querySelector('input[aria-label="New value for Global concurrency limit"]');
    const capSave = buttonByLabel('Save Global concurrency limit');
    await act(async () => setInputValue(capInput, '20'));
    await act(async () => capSave.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes(
      'Saved. Core re-reads this cap on every dispatcher tick and applies it without a Gateway restart.'),
      'a live-regime cap save announces per-tick application');
    assert(!document.body.textContent.includes('Saved to config. Enforcement requires a gateway-side adapter'),
      'pool adapter copy never leaks onto a global cap save');
    const timingInput = document.querySelector('input[aria-label="New value for Consecutive failure limit"]');
    const timingSave = buttonByLabel('Save Consecutive failure limit');
    await act(async () => setInputValue(timingInput, '4'));
    await act(async () => timingSave.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Saved. A Gateway restart is required for this value to apply.'),
      'a timing-key save still announces the restart');
    const poolInput = document.querySelector('input[aria-label="New value for Local worker pool capacity"]');
    const poolSave = buttonByLabel('Save Local worker pool capacity');
    await act(async () => setInputValue(poolInput, '6'));
    await act(async () => poolSave.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Saved to config. Enforcement requires a gateway-side adapter'),
      'a pool save keeps the adapter copy');
    await unmount(savedMount.root);
    console.log('Issue #15 live-cap regime rendering and per-class save outcomes passed.');
  }

  // Per-setting validation, canonical one-key PATCH, outcome message and API boundary.
  {
    let current = makePayload();
    const { root, apiCalls } = await mount({
      fetchJSON: async (_url, init) => {
        if (init && init.method === 'PATCH') {
          const body = JSON.parse(init.body);
          assert.deepStrictEqual(Object.keys(body).sort(), ['key', 'value']);
          assert.strictEqual(body.key, 'kanban.worker_resources.local-serial-llm.capacity');
          assert.strictEqual(body.value, 6);
          current.limits.find(row => row.key === body.key).saved = body.value;
          current.usage.pools[0].capacity = body.value;
          return { ok: true };
        }
        return JSON.parse(JSON.stringify(current));
      },
    });
    await openTab('Settings');
    const input = document.querySelector('input[aria-label="New value for Local worker pool capacity"]');
    const save = buttonByLabel('Save Local worker pool capacity');
    assert(input && save);
    assert.strictEqual(input.value, '', 'New-value input starts blank');
    assert(save.disabled, 'Save is disabled before a valid value is entered');

    await act(async () => setInputValue(input, '5'));
    assert(document.body.textContent.includes('Enter a value different from the saved value.'));
    assert(save.disabled);
    await act(async () => setInputValue(input, '0'));
    assert(document.body.textContent.includes('Enter an integer of 1 or greater.'));
    assert(save.disabled);
    assert.strictEqual(apiCalls.length, 1, 'Invalid drafts do not call the API');

    await act(async () => setInputValue(input, '6'));
    assert(!save.disabled);
    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(apiCalls.length, 3, 'One GET, one PATCH and one post-save GET');
    assert.strictEqual(apiCalls[1].url, API);
    assert.strictEqual(apiCalls[1].init.method, 'PATCH');
    assert(document.body.textContent.includes('Saved to config. Enforcement requires a gateway-side adapter'));
    assert.strictEqual(window.localStorage.getItem(LOCALE_KEY), null, 'Default locale is not persisted implicitly');
    assert(!JSON.stringify(apiCalls).includes(LOCALE_KEY), 'Locale is absent from GET/PATCH requests');
    await unmount(root);
    console.log('Per-setting validation, one-key PATCH and honest save outcome passed.');
  }

  // Dispatcher timing keys (Issue #11): labels and hints render, and the
  // stale timeout's documented 0 ("disable") is accepted while every other
  // key still floors at 1.
  {
    let current = makePayload();
    const { root, apiCalls } = await mount({
      fetchJSON: async (_url, init) => {
        if (init && init.method === 'PATCH') {
          const body = JSON.parse(init.body);
          assert.strictEqual(body.key, 'kanban.dispatch_stale_timeout_seconds');
          assert.strictEqual(body.value, 0);
          current.limits.find(row => row.key === body.key).saved = 0;
          return { ok: true };
        }
        return JSON.parse(JSON.stringify(current));
      },
    });
    await openTab('Settings');
    assert(document.body.textContent.includes('Dispatch interval (seconds)'));
    assert(document.body.textContent.includes('Consecutive failure limit'));
    assert(document.body.textContent.includes('Stale reclaim timeout (seconds)'));
    assert(document.body.textContent.includes('0 disables stale detection'));

    const staleInput = document.querySelector('input[aria-label="New value for Stale reclaim timeout (seconds)"]');
    const staleSave = buttonByLabel('Save Stale reclaim timeout (seconds)');
    assert(staleInput && staleSave);
    await act(async () => setInputValue(staleInput, '0'));
    assert(!staleSave.disabled, '0 is the documented disable value for the stale timeout');
    await act(async () => staleSave.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(apiCalls.some(call => call.init && call.init.method === 'PATCH'), 'stale=0 reaches the API');

    const spawnInput = document.querySelector('input[aria-label="New value for Per-board concurrency cap"]');
    const spawnSave = buttonByLabel('Save Per-board concurrency cap');
    await act(async () => setInputValue(spawnInput, '0'));
    assert(spawnSave.disabled, 'every other key still floors at 1');
    await unmount(root);
    console.log('Dispatcher timing settings and per-key validation floors passed.');
  }

  // Busy state is row-scoped and boot-loaded saves retain restart-required messaging.
  {
    const finishPatch = {};
    const mounted = await mount({
      fetchJSON: async (_url, init) => {
        if (init && init.method === 'PATCH') {
          const body = JSON.parse(init.body);
          return new Promise(resolve => { finishPatch[body.key] = resolve; });
        }
        return makePayload();
      },
    });
    await openTab('Settings');
    const input = document.querySelector('input[aria-label="New value for Global concurrency limit"]');
    const save = buttonByLabel('Save Global concurrency limit');
    const otherInput = document.querySelector('input[aria-label="New value for Per-profile concurrency limit"]');
    const otherSave = buttonByLabel('Save Per-profile concurrency limit');
    await act(async () => setInputValue(input, '20'));
    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(save.textContent, 'Saving…');
    assert(input.disabled, 'Only the saving row is disabled');
    assert(!otherInput.disabled, 'Other settings remain editable while one row saves');
    await act(async () => setInputValue(otherInput, '9'));
    await act(async () => otherSave.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(otherSave.textContent, 'Saving…');
    assert(otherInput.disabled);
    await act(async () => {
      finishPatch['kanban.max_in_progress']({ ok: true });
      await Promise.resolve();
      await Promise.resolve();
    });
    assert(otherInput.disabled, 'Finishing one concurrent save does not unlock another row');
    assert.strictEqual(otherSave.textContent, 'Saving…');
    await act(async () => {
      finishPatch['kanban.max_in_progress_per_profile']({ ok: true });
      await Promise.resolve();
      await Promise.resolve();
    });
    assert(document.body.textContent.includes('Saved. A Gateway restart is required for this value to apply.'));
    assert(!otherInput.disabled, 'Each row unlocks when its own request finishes');
    await unmount(mounted.root);
    console.log('Row-scoped busy state and restart-required save outcome passed.');
  }

  // Backend error text is mapped to localized primary copy and kept only in technical details.
  {
    let patchCount = 0;
    const { root } = await mount({
      fetchJSON: async (_url, init) => {
        if (init && init.method === 'PATCH') {
          patchCount += 1;
          if (patchCount === 1) throw new Error('400: {"detail":"value must be >= 1"}');
          if (patchCount === 2) throw new Error('Connection reset by peer');
          if (patchCount === 3) throw new Error('401: {"detail":"authentication required"}');
          if (patchCount === 4) throw new Error('403: {"detail":"verified dashboard identity required"}');
          if (patchCount === 5) throw new Error('503: {"detail":"configuration is externally managed"}');
          return { ok: true };
        }
        return makePayload();
      },
    });
    await openTab('Settings');
    const input = document.querySelector('input[aria-label="New value for Global concurrency limit"]');
    const save = buttonByLabel('Save Global concurrency limit');
    await act(async () => setInputValue(input, '4'));
    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('The setting was rejected. Check the value and try again.'),
      'Every server 400 maps to the rejection copy - the API has no running-cap rejection (Issue #12)');
    assert(document.querySelector('details pre').textContent.includes('value must be >= 1'));
    assert.strictEqual(input.value, '4', 'Rejected request retains the draft');

    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('The network request failed. Check the connection and retry.'));
    assert(document.querySelector('details pre').textContent.includes('Connection reset by peer'));
    assert.strictEqual(input.value, '4', 'Network failure retains the draft');

    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Authentication is required to save this setting.'));
    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('The dashboard identity is not authorized to save this setting.'));
    await act(async () => save.dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Configuration is externally managed, so this setting cannot be saved here.'));
    await unmount(root);
    console.log('Localized auth/config/rejection mapping and draft-preserving network errors passed.');
  }

  // Initial load has a retryable error; refresh failures preserve cached data and warn.
  {
    let completeLoad;
    const pendingLoad = new Promise(resolve => { completeLoad = resolve; });
    window.localStorage.clear();
    const loadingEnv = setupEnvironment({ fetchJSON: async () => pendingLoad });
    const loadingRoot = createRoot(document.getElementById('root'));
    await act(async () => loadingRoot.render(React.createElement(loadingEnv.Component)));
    assert(document.body.textContent.includes('Loading limits…'));
    await act(async () => {
      completeLoad(makePayload());
      await pendingLoad;
      await Promise.resolve();
    });
    assert(document.body.textContent.includes('17 / 16'));
    await unmount(loadingRoot);

    let gets = 0;
    const mounted = await mount({
      fetchJSON: async () => {
        gets += 1;
        if (gets === 1) throw new Error('503: unavailable');
        return makePayload();
      },
    });
    assert(document.body.textContent.includes('Limits could not be loaded.'));
    await act(async () => buttonByText('Retry').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('17 / 16'));
    assert.strictEqual(gets, 2);
    await unmount(mounted.root);

    let refreshCount = 0;
    const stale = await mount({
      fetchJSON: async () => {
        refreshCount += 1;
        if (refreshCount > 1) throw new Error('503: temporary failure');
        return makePayload();
      },
    });
    await act(async () => buttonByLabel('Retry loading limits').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Refresh failed; showing the last loaded values.'));
    assert(document.body.textContent.includes('17 / 16'), 'Cached values stay visible after refresh failure');
    await unmount(stale.root);
    console.log('Initial-load retry and stale-data refresh behavior passed.');
  }

  // Deterministic responsive and focus contract assertions (browser visual acceptance remains separate).
  {
    for (const breakpoint of ['max-width: 479px', 'max-width: 899px', 'min-width: 900px) and (max-width: 1439px', 'min-width: 1440px']) {
      assert(cssCode.includes(breakpoint), 'Responsive breakpoint is present: ' + breakpoint);
    }
    const compactLayoutQuery = cssCode.match(/@media \(max-width: 899px\) \{([\s\S]*?)^\}/m);
    assert(compactLayoutQuery, 'Compact/tablet layout query is present');
    for (const viewportWidth of [899, 720]) {
      assert(viewportWidth >= 480 && viewportWidth <= 899, 'Viewport is in the compact/tablet range');
      for (const selector of ['.hkc-profile-row', '.hkc-setting-card']) {
        const selectorRule = compactLayoutQuery[1].match(
          new RegExp(selector.replace('.', '\\.') + '\\s*\\{([^}]*)\\}')
        );
        assert(selectorRule, selector + ' has a compact/tablet layout rule');
        assert(
          /grid-template-columns:\s*minmax\(0,\s*1fr\)\s*;/.test(selectorRule[1]),
          selector + ' resolves to one column at ' + viewportWidth + 'px'
        );
      }
    }
    assert(cssCode.includes('grid-template-columns: minmax(0, 2fr) minmax(0, 3fr)'));
    assert(/\.hkc-monitor-grid\s*>\s*\.hkc-pool-card\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/.test(cssCode),
      'the pool card spans the full monitoring grid width');
    assert(!cssCode.includes('hkc-bottom-grid'), 'the settings-adjacent bottom grid is gone');
    assert(cssCode.includes('outline: 2px solid currentColor'));
    assert(cssCode.includes('outline-offset: 2px'));
    assert(cssCode.includes('min-height: 44px'));
    assert(!cssCode.includes('opacity: 0.65'), 'Disabled controls retain inherited text contrast');
    assert(cssCode.includes('.hkc-chip-value {') && cssCode.includes('font-size: 16px;\n  line-height: 24px;\n  font-weight: 600;'));
    assert(!/#(?:[0-9a-f]{3,8})\b/i.test(cssCode), 'Styles inherit host colors without hard-coded palette colors');
    // Usage 테이블 스택(모바일): 프로필 행과 동일한 패턴 — 899px 이하에서
    // 헤드가 숨고 행은 단일 컬럼으로 서브그리드를 오버라이드하며 셀 라벨이
    // 인라인 표시된다. 데스크톱(기본 규칙)에서는 라벨이 은닉된다.
    assert(/\.hkc \.hkc-usage-table\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/.test(compactLayoutQuery[1]),
      'the usage table collapses to one column at the compact breakpoint');
    assert(/\.hkc \.hkc-usage-row\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/.test(compactLayoutQuery[1]),
      'usage rows override their subgrid tracks to a single column when stacked');
    assert(/\.hkc \.hkc-usage-head\s*\{\s*display:\s*none;\s*\}/.test(compactLayoutQuery[1]),
      'the usage head hides when rows stack');
    assert(/\.hkc \.hkc-usage-row > span > \.hkc-usage-cell-label\s*\{[^}]*display:\s*inline/.test(compactLayoutQuery[1]),
      'usage cell labels show inline when rows stack');
    assert(/\.hkc \.hkc-usage-cell-label\s*\{\s*display:\s*none;\s*\}/.test(cssCode),
      'usage cell labels stay hidden on desktop (the head row is the label there)');
    // Issue #25: the open option list is UA-painted; inherited host text on the
    // UA canvas collapsed contrast. The list must stay on the system-color pair.
    assert(/\.hkc select option\s*\{[^}]*color:\s*CanvasText;[^}]*background-color:\s*Canvas;/.test(cssCode),
      'Select option list keeps the Canvas/CanvasText contrast pairing');
    console.log('Responsive profile/settings stacking at 899px and 720px, layout hierarchy, theme inheritance and focus contract passed.');
  }

  // Profile table single-source invariant (Issue #17 class): header cells,
  // data cells and grid tracks all derive from the JS column spec. Scope:
  // the current spec is uniform minmax tracks; this is not a CSS parser.
  {
    const mounted = await mount();
    const head = document.querySelector('.hkc-profile-head');
    assert(head, 'profile table header row renders');
    const headCount = head.children.length;
    const dataRows = [...document.querySelectorAll('.hkc-profile-row')]
      .filter(row => !row.classList.contains('hkc-profile-head'));
    assert(dataRows.length > 0, 'profile table data rows render');
    for (const dataRow of dataRows) {
      assert.strictEqual(dataRow.children.length, headCount, 'every data row has one cell per column header');
      const tracks = dataRow.style.getPropertyValue('--hkc-profile-tracks');
      assert(tracks, 'grid track spec reaches the row from the column spec');
      assert.strictEqual((tracks.match(/minmax\(/g) || []).length, headCount,
        'exactly one grid track per column — the column count is never hand-synced in CSS');
    }
    assert(/\.hkc-profile-row\s*\{[^}]*grid-template-columns:\s*var\(--hkc-profile-tracks\)/.test(cssCode),
      'the .hkc-profile-row rule consumes the column-derived custom property instead of a literal template');
    await unmount(mounted.root);
    console.log('Profile table column single-source invariant passed.');
  }

  // Enforcement badge states (Issue #19): observed from markers only.
  {
    const unverifiedPayload = makePayload();
    delete unverifiedPayload.enforcement;
    const unverified = await mount({ fetchJSON: async () => unverifiedPayload });
    assert(document.body.textContent.includes('Enforcement unverified — no live gateway adapter observed'),
      'missing enforcement block renders unverified, never enforced');
    await unmount(unverified.root);

    const degradedPayload = makePayload();
    degradedPayload.enforcement = { state: 'degraded', live_instances: [], stale_markers: 0, errors: [] };
    const degraded = await mount({ fetchJSON: async () => degradedPayload });
    assert(document.body.textContent.includes('Enforcement degraded'));
    await unmount(degraded.root);

    const disabledPayload = makePayload();
    disabledPayload.enforcement = { state: 'disabled', live_instances: [], stale_markers: 0, errors: [] };
    const disabled = await mount({ fetchJSON: async () => disabledPayload });
    assert(document.body.textContent.includes('Enforcement disabled'));
    await unmount(disabled.root);

    const poolsGonePayload = makePayload();
    poolsGonePayload.enforcement = { state: 'unverified', live_instances: [], stale_markers: 0, errors: [] };
    poolsGonePayload.usage.pools_available = false;
    poolsGonePayload.usage.pools = [];
    const poolsGone = await mount({ fetchJSON: async () => poolsGonePayload });
    assert(document.body.textContent.includes('Enforcement unverified'),
      'the badge survives pools-usage failure: enforcement is config-independent');
    await unmount(poolsGone.root);
    console.log('Enforcement badge states (verified/unverified/degraded/disabled) passed.');
  }

  // Usage tab: envelope rendering and the cache-hit honesty invariants.
  {
    const usagePayload = {
      watermark: { since: 1795972042, set_at: '2026-11-30T02:07:22' },
      bridge_providers: ['antigravity-acp'],
      error: null,
      report: {
        schema_id: 'kanban-usage-read-v3',
        read_only: true,
        overall: {
          runs: 566, known_runs: 318, unknown_runs: 248, coverage: 'partial',
          known_only_read_tokens: 1424909649, known_only_output_tokens: 5299875,
          missing_reasons: { worker_session_id_missing: 241, zero_usage_unattributed: 5 },
          by_profile: {
            'kanban-developer': { runs: 117, read_tokens: 1123288311, write_tokens: 3071463 },
            'kanban-main': { runs: 254, read_tokens: null, write_tokens: null },
          },
          by_model: {
            'antigravity-acp/gemini-4-hydrogen-high': {
              provider: 'antigravity-acp', model: 'gemini-4-hydrogen-high',
              observations: 48, known_observations: 48,
              read_tokens: 927191095, write_tokens: 1498213, cache_read_tokens: 0,
            },
            'basalt/qwen3.8-flash-next': {
              provider: 'basalt', model: 'qwen3.8-flash-next',
              observations: 104, known_observations: 104,
              read_tokens: 250125554, write_tokens: 2585129, cache_read_tokens: 239944717,
            },
            'tiny/tiny-model': {
              provider: 'tiny', model: 'tiny-model',
              observations: 3, known_observations: 3,
              read_tokens: 5000000, write_tokens: 100, cache_read_tokens: 10000,
            },
            'unknown/gemini-4-hydrogen-high': {
              provider: 'unknown', model: 'gemini-4-hydrogen-high',
              observations: 5, known_observations: 0,
              read_tokens: null, write_tokens: null, cache_read_tokens: null,
            },
          },
        },
        boards: {
          'ctrl-hangul': { runs: 254, known_runs: 160, known_only_read_tokens: 629096959, known_only_output_tokens: 2752807 },
          'empty-board': { runs: 0, known_runs: 0, known_only_read_tokens: null, known_only_output_tokens: null },
        },
      },
    };
    const routeJSON = async (url) => (url.endsWith('/usage') ? usagePayload : makePayload());
    const mounted = await mount({ hostLocale: 'en-US', fetchJSON: routeJSON });
    assert(!document.body.textContent.includes('Processed tokens'),
      'the usage engine is not read until the tab is opened');
    assert.strictEqual(mounted.apiCalls.filter(c => c.url.endsWith('/usage')).length, 0,
      'no /usage fetch before the tab is opened');

    await act(async () => {
      buttonByText('Usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    });
    assert(document.body.textContent.includes('Processed tokens'), 'usage headline renders');
    assert(document.body.textContent.includes('1,430,209,524'), 'processed = read + write');
    assert(document.body.textContent.includes('since 2026-11-30T02:07:22'), 'watermark window label');
    assert(document.body.textContent.includes('Partial aggregation: unobserved usage is not zero.'));
    assert(document.body.textContent.includes('worker_session_id_missing × 241'), 'unobserved reasons');
    assert(document.body.textContent.includes('96%'), 'measured cache share renders');
    assert(document.body.textContent.includes('unknown (estimate)'),
      'host-declared bridge row never renders a measured share');
    assert(document.body.textContent.includes('<1%'),
      'a positive share rounding below one renders <1%, never 0%');
    assert(document.body.textContent.includes('antigravity-acp · gemini-4-hydrogen-high'));
    assert(document.body.textContent.includes('1,123,288,311'), 'profile read rollup renders');
    assert(document.body.textContent.includes('629,096,959'), 'board read rollup renders');
    const usageText = document.body.textContent;
    assert(!/(^|[^\d.])0(%| percent)/.test(usageText.split('By model')[1] || ''),
      'no measured 0% claim inside the model table');
    await unmount(mounted.root);

    const noWatermark = JSON.parse(JSON.stringify(usagePayload));
    noWatermark.watermark = { since: null, set_at: null };
    const fullHistory = await mount({ hostLocale: 'en-US', fetchJSON: async (url) => (url.endsWith('/usage') ? noWatermark : makePayload()) });
    await act(async () => {
      buttonByText('Usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    });
    assert(document.body.textContent.includes('full history'), 'absent watermark reads full history');
    await unmount(fullHistory.root);

    const failedReport = JSON.parse(JSON.stringify(usagePayload));
    failedReport.report = null;
    failedReport.error = 'sqlite3.Error: source database unavailable';
    const failed = await mount({ hostLocale: 'en-US', fetchJSON: async (url) => (url.endsWith('/usage') ? failedReport : makePayload()) });
    await act(async () => {
      buttonByText('Usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    });
    assert(document.body.textContent.includes('The usage report source was unavailable; missing data is not zero.'),
      'a failed engine read is visible, never a zeroed report');
    assert(document.body.textContent.includes('Retry loading usage'));
    await unmount(failed.root);
    console.log('Usage tab envelope, cache-hit invariants and fail-open rendering passed.');
  }

  // Issue #27 — Usage tab period window and purge control: From/To are
  // native datetime-local pickers; Apply refetches /usage with only the
  // non-empty bounds; the board/profile dropdowns come from /usage/scopes
  // and scope the purge; Purge dry-runs first and shows the endpoint's
  // task_runs count and affected profiles (no sessions field anymore),
  // Confirm re-POSTs the captured scope with confirm:true; errors[] render
  // verbatim when present.
  {
    const purgeBodies = [];
    const usageUrls = [];
    const mounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url, init) => {
        if (url.endsWith('/usage/purge')) {
          const body = JSON.parse(init.body || '{}');
          purgeBodies.push(body);
          return {
            schema_id: 'kanban-usage-purge-v1',
            commit: body.confirm === true,
            scope: {
              board: body.board || null,
              profile: body.profile || null,
              since: body.since || null,
              until: body.until || null,
            },
            boards: ['test-board'],
            task_runs: 3,
            profiles: ['tester-1'],
            errors: body.confirm === true ? ['test-board: sqlite3.Error: disk I/O error'] : [],
          };
        }
        if (url.endsWith('/usage/scopes')) {
          return { boards: ['test-board', 'other-board'], profiles: ['tester-1', 'tester-2'] };
        }
        if (url.indexOf('/usage') >= 0) {
          usageUrls.push(url);
          return minimalUsagePayload();
        }
        return makePayload();
      },
    });
    await openTab('Usage');
    const fromInput = document.getElementById('hkc-usage-from');
    const toInput = document.getElementById('hkc-usage-to');
    assert(fromInput && toInput, 'From/To period inputs render');
    assert.strictEqual(fromInput.getAttribute('type'), 'datetime-local', 'From is a native datetime-local picker');
    assert.strictEqual(toInput.getAttribute('type'), 'datetime-local', 'To is a native datetime-local picker');
    const boardSelect = document.getElementById('hkc-usage-board');
    const profileSelect = document.getElementById('hkc-usage-profile');
    assert(boardSelect && profileSelect, 'board/profile scope dropdowns render');
    assert.deepStrictEqual(
      [...boardSelect.options].map((option) => option.value),
      ['', 'test-board', 'other-board'],
      'the board dropdown leads with All and lists the /usage/scopes boards');
    assert.deepStrictEqual(
      [...profileSelect.options].map((option) => option.value),
      ['', 'tester-1', 'tester-2'],
      'the profile dropdown leads with All and lists the /usage/scopes profiles');
    assert.strictEqual(boardSelect.value, '', 'board starts unscoped (All)');
    assert(buttonByText('Apply window'), 'Apply button renders');
    assert(document.body.textContent.includes('since 2026-11-30T02:07:22'),
      'watermark window label renders with no explicit window');
    await act(async () => setInputValue(fromInput, '2026-11-28T09:00'));
    await act(async () => setInputValue(toInput, '2026-12-01T18:30'));
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    const bounded = usageUrls[usageUrls.length - 1];
    assert(bounded.indexOf('since=2026-11-28T09%3A00') >= 0 && bounded.indexOf('until=2026-12-01T18%3A30') >= 0,
      'Apply sends both datetime-local bounds: ' + bounded);
    assert(document.body.textContent.includes('since 2026-11-28T09:00'),
      'explicit window label replaces the watermark label');
    // Scope the purge to one board and profile, then dry-run. The dropdowns
    // double as report query scope: each change refetches /usage carrying the
    // selected board/profile (empty means All — the parameter is omitted).
    await act(async () => {
      boardSelect.value = 'other-board';
      boardSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    const scopedBoardUrl = usageUrls[usageUrls.length - 1];
    assert(scopedBoardUrl.indexOf('board=other-board') >= 0 && scopedBoardUrl.indexOf('usage_profile=') < 0,
      'changing the board dropdown refetches /usage with only the board scope: ' + scopedBoardUrl);
    await act(async () => {
      profileSelect.value = 'tester-2';
      profileSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    const scopedBothUrl = usageUrls[usageUrls.length - 1];
    assert(scopedBothUrl.indexOf('board=other-board') >= 0 && scopedBothUrl.indexOf('usage_profile=tester-2') >= 0,
      'changing the profile dropdown keeps the board scope and adds the profile: ' + scopedBothUrl);
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    const purgeStatus = document.querySelector('.hkc-usage-purge [role="status"]');
    assert(purgeStatus && purgeStatus.textContent.includes('Would purge 3 runs')
      && purgeStatus.textContent.includes('tester-1'),
      'the dry-run shows the task_runs count and the affected profiles');
    assert(purgeStatus && !purgeStatus.textContent.includes('session'),
      'the purge result renders no sessions count');
    assert.strictEqual(purgeBodies.length, 1);
    assert.strictEqual(purgeBodies[0].confirm, undefined, 'dry-run omits confirm');
    assert.strictEqual(purgeBodies[0].board, 'other-board', 'the dry-run sends the board scope');
    assert.strictEqual(purgeBodies[0].profile, 'tester-2', 'the dry-run sends the profile scope');
    assert.strictEqual(purgeBodies[0].since, '2026-11-28T09:00');
    assert.strictEqual(purgeBodies[0].until, '2026-12-01T18:30', 'purge scopes to the applied window');
    assert(buttonByText('Confirm purge'), 'Confirm purge appears after a dry run');
    await act(async () => buttonByText('Confirm purge').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Purged 3 runs'),
      'committed counts render verbatim');
    assert.strictEqual(purgeBodies.length, 2);
    assert.strictEqual(purgeBodies[1].confirm, true, 'confirm re-POSTs with confirm:true');
    assert.strictEqual(purgeBodies[1].board, 'other-board', 'confirm re-sends the captured board scope');
    assert.strictEqual(purgeBodies[1].profile, 'tester-2', 'confirm re-sends the captured profile scope');
    assert.strictEqual(purgeBodies[1].since, '2026-11-28T09:00', 'confirm re-sends the captured window');
    assert(document.body.textContent.includes('test-board: sqlite3.Error: disk I/O error'),
      'errors[] render when present');
    await unmount(mounted.root);
    console.log('Issue #27 period window and purge control passed.');
  }

  // Issue #27 review regression: changing the period window or either purge
  // scope invalidates a pending dry-run — the Confirm purge button
  // disappears so a stale scope (especially full history or a widened
  // board) can never be committed by a second click.
  {
    const purgeBodies = [];
    const mounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url, init) => {
        if (url.endsWith('/usage/purge')) {
          const body = JSON.parse(init.body || '{}');
          purgeBodies.push(body);
          return {
            schema_id: 'kanban-usage-purge-v1',
            commit: body.confirm === true,
            scope: {
              board: body.board || null,
              profile: body.profile || null,
              since: body.since || null,
              until: body.until || null,
            },
            boards: ['test-board'],
            task_runs: 3,
            profiles: ['tester-1'],
            errors: [],
          };
        }
        if (url.endsWith('/usage/scopes')) {
          return { boards: ['test-board', 'other-board'], profiles: ['tester-1', 'tester-2'] };
        }
        if (url.indexOf('/usage') >= 0) return minimalUsagePayload();
        return makePayload();
      },
    });
    await openTab('Usage');
    const fromInput = document.getElementById('hkc-usage-from');
    const toInput = document.getElementById('hkc-usage-to');
    const boardSelect = document.getElementById('hkc-usage-board');
    const profileSelect = document.getElementById('hkc-usage-profile');
    await act(async () => setInputValue(fromInput, '2026-11-28T09:00'));
    await act(async () => setInputValue(toInput, '2026-12-01T18:30'));
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByText('Confirm purge'), 'Confirm purge appears after a dry run');
    // Editing the From bound invalidates the pending dry-run before Apply.
    await act(async () => setInputValue(fromInput, '2026-11-28T09:30'));
    assert(!buttonByText('Confirm purge'),
      'changing the period window removes the Confirm purge button');
    // A fresh dry-run under the same applied window restores it, still
    // scoped to the applied window (the draft edit was never applied).
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByText('Confirm purge'), 'Confirm purge reappears after a fresh dry run');
    assert.strictEqual(purgeBodies[1].since, '2026-11-28T09:00',
      'the fresh dry-run scopes to the applied window, not the draft edit');
    // Changing either scope dropdown invalidates the pending dry-run too.
    await act(async () => {
      boardSelect.value = 'other-board';
      boardSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    assert(!buttonByText('Confirm purge'),
      'changing the board scope removes the Confirm purge button');
    await act(async () => {
      profileSelect.value = 'tester-2';
      profileSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    assert(!buttonByText('Confirm purge'),
      'changing the profile scope removes the Confirm purge button');
    // A fresh dry-run carries the new scope into the next confirm.
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByText('Confirm purge'), 'Confirm purge reappears after the scope change');
    assert.strictEqual(purgeBodies[2].board, 'other-board');
    assert.strictEqual(purgeBodies[2].profile, 'tester-2');
    // Clearing the window entirely removes it again: a full-history scope
    // can never be committed from a stale dry-run.
    await act(async () => setInputValue(fromInput, ''));
    await act(async () => setInputValue(toInput, ''));
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(!buttonByText('Confirm purge'),
      'clearing the period window removes the Confirm purge button');
    await unmount(mounted.root);
    console.log('Issue #27 stale-dry-run invalidation passed.');
  }

  // Issue #43 — purge confirmation states the captured effective scope,
  // unapplied date edits warn instead of silently joining the purge, and a
  // synchronous in-flight guard keeps a same-tick double-click from
  // committing twice.
  {
    const purgeBodies = [];
    const mounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url, init) => {
        if (url.endsWith('/usage/purge')) {
          const body = JSON.parse(init.body || '{}');
          purgeBodies.push(body);
          return {
            schema_id: 'kanban-usage-purge-v1',
            commit: body.confirm === true,
            scope: {
              board: body.board || null,
              profile: body.profile || null,
              since: body.since || null,
              until: body.until || null,
            },
            boards: ['test-board'],
            task_runs: 3,
            profiles: ['tester-1'],
            errors: [],
          };
        }
        if (url.endsWith('/usage/scopes')) {
          return { boards: ['test-board', 'other-board'], profiles: ['tester-1', 'tester-2'] };
        }
        if (url.indexOf('/usage') >= 0) return minimalUsagePayload();
        return makePayload();
      },
    });
    await openTab('Usage');
    const fromInput = document.getElementById('hkc-usage-from');
    const toInput = document.getElementById('hkc-usage-to');
    await act(async () => setInputValue(fromInput, '2026-11-28T09:00'));
    await act(async () => setInputValue(toInput, '2026-12-01T18:30'));
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByText('Confirm purge'), 'Confirm purge appears after a dry run');
    assert(document.body.textContent.includes(
      'Board: All · Profile: All · From: 2026-11-28T09:00 · To: 2026-12-01T18:30'),
      'the confirmation shows the exact captured effective scope');
    assert(!document.body.textContent.includes('Unapplied date edits'),
      'no unapplied-edit warning while drafts match the applied window');
    // Editing a date without Apply warns and invalidates the pending dry-run;
    // the dry-run itself stays available and still scopes to the applied window.
    await act(async () => setInputValue(fromInput, '2026-11-28T09:30'));
    assert(document.body.textContent.includes('Unapplied date edits are not in this purge'),
      'an unapplied date edit renders the warning');
    assert(!buttonByText('Confirm purge'), 'unapplied edits invalidate the pending Confirm');
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByText('Confirm purge'), 'a fresh dry run restores Confirm');
    assert.strictEqual(purgeBodies[purgeBodies.length - 1].since, '2026-11-28T09:00',
      'the fresh dry run still scopes to the applied window, not the draft');
    // Applying the edit clears the warning (Confirm is invalidated again).
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(!document.body.textContent.includes('Unapplied date edits'),
      'Apply clears the unapplied-edit warning');
    await act(async () => buttonByText('Purge usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes(
      'Board: All · Profile: All · From: 2026-11-28T09:30 · To: 2026-12-01T18:30'),
      'the captured scope now reflects the applied edit');
    // Two clicks in the same tick fire exactly one confirm POST.
    const confirmsBefore = purgeBodies.filter((b) => b.confirm === true).length;
    await act(async () => {
      buttonByText('Confirm purge').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
      buttonByText('Confirm purge').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    });
    assert.strictEqual(purgeBodies.filter((b) => b.confirm === true).length, confirmsBefore + 1,
      'the in-flight guard prevents a duplicate confirm from a same-tick double-click');
    await unmount(mounted.root);
    console.log('Issue #43 purge scope display, unapplied-edit warning and double-submit guard passed.');
  }

  // Issue #37 — period preset select immediately left of Apply: a rolling
  // preset syncs From/To and queries immediately; a manual edit followed by
  // Apply falls back to Custom; the toolbar row wraps instead of overflowing.
  {
    const usageUrls = [];
    const mounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url) => {
        if (url.endsWith('/usage/scopes')) {
          return { boards: [], profiles: [] };
        }
        if (url.indexOf('/usage') >= 0) {
          usageUrls.push(url);
          return minimalUsagePayload();
        }
        return makePayload();
      },
    });
    await openTab('Usage');
    const fromInput = document.getElementById('hkc-usage-from');
    const toInput = document.getElementById('hkc-usage-to');
    const presetSelect = document.getElementById('hkc-usage-preset');
    assert(presetSelect, 'period preset select renders');
    assert.deepStrictEqual(
      [...presetSelect.options].map((option) => option.value),
      ['1', '7', '30', 'custom'],
      'preset options are exactly the three rolling windows plus Custom');
    assert.deepStrictEqual(
      [...presetSelect.options].map((option) => option.textContent),
      ['Last 1 day', 'Last 7 days', 'Last 30 days', 'Custom']);
    assert.strictEqual(presetSelect.value, 'custom', 'empty bounds start on Custom');
    const applyButton = buttonByText('Apply window');
    assert(applyButton && applyButton.previousElementSibling
      && applyButton.previousElementSibling.querySelector('#hkc-usage-preset'),
      'the preset select sits immediately left of the Apply button');
    assert(/\.hkc-usage-period-fields\s*\{[^}]*flex-wrap:\s*wrap/.test(cssCode),
      'the period toolbar wraps on narrow viewports instead of overflowing');
    const assertPresetQuery = async (value, days) => {
      await act(async () => {
        presetSelect.value = value;
        presetSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
      });
      assert.strictEqual(presetSelect.value, value, 'preset stays selected after choosing ' + value);
      assert(fromInput.value && toInput.value, 'preset ' + value + ' syncs both bounds');
      const span = new Date(toInput.value) - new Date(fromInput.value);
      assert(Math.abs(span - days * 24 * 60 * 60 * 1000) <= 120000,
        'preset ' + value + ' spans ' + days + ' days: ' + fromInput.value + ' -> ' + toInput.value);
      const last = usageUrls[usageUrls.length - 1];
      assert(last.indexOf('since=' + encodeURIComponent(fromInput.value)) >= 0
        && last.indexOf('until=' + encodeURIComponent(toInput.value)) >= 0,
        'preset ' + value + ' queries immediately with the synced bounds: ' + last);
    };
    await assertPresetQuery('7', 7);
    await assertPresetQuery('30', 30);
    await assertPresetQuery('1', 1);
    // Choosing Custom marks the select only — no query until the user Applies.
    const urlsBeforeCustom = usageUrls.length;
    await act(async () => {
      presetSelect.value = 'custom';
      presetSelect.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    assert.strictEqual(presetSelect.value, 'custom');
    assert.strictEqual(usageUrls.length, urlsBeforeCustom, 'Custom selection alone does not query');
    // Hand-editing the bounds then Applying drops the stale preset.
    await act(async () => setInputValue(fromInput, '2026-11-28T09:00'));
    await act(async () => setInputValue(toInput, '2026-12-01T18:30'));
    await act(async () => buttonByText('Apply window').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(presetSelect.value, 'custom',
      'manual Apply falls back to Custom instead of keeping the last preset');
    const manual = usageUrls[usageUrls.length - 1];
    assert(manual.indexOf('since=2026-11-28T09%3A00') >= 0 && manual.indexOf('until=2026-12-01T18%3A30') >= 0,
      'manual Apply still sends the hand-edited bounds: ' + manual);
    await unmount(mounted.root);
    console.log('Issue #37 period preset select passed.');
  }

  // Issue #5 review regressions: scoped tab specificity, tab-aware header
  // refresh with a stale-data banner, per-key input floors, compact profile
  // stacking, semantic chip tones, pool tag dedup, usage numeric headers,
  // and the Korean window copy.
  {
    // 1) Tab rules are scoped under .hkc so they outrank the shared button
    //    control rules instead of losing the specificity fight.
    assert(!/(^|\n)\.hkc-tab(-active)?\s*[,{]/.test(cssCode), 'no unscoped .hkc-tab rules remain');
    assert(cssCode.includes('.hkc .hkc-tab {'), 'scoped tab base rule present');
    assert(cssCode.includes('.hkc .hkc-tab:hover:not(:disabled) {'), 'scoped tab hover rule present');
    assert(cssCode.includes('.hkc .hkc-tab-active,'), 'scoped tab active rule present');
    assert(cssCode.includes('.hkc .hkc-tab-active:hover:not(:disabled) {'), 'scoped tab active hover rule present');
    const buttonBase = specificityOf('.hkc button');
    const buttonHover = specificityOf('.hkc button:hover:not(:disabled)');
    assert(beatsSpecificity(specificityOf('.hkc .hkc-tab'), buttonBase), 'tab base outranks button base');
    assert(beatsSpecificity(specificityOf('.hkc .hkc-tab:hover:not(:disabled)'), buttonHover), 'tab hover outranks button hover');
    assert(beatsSpecificity(specificityOf('.hkc .hkc-tab-active'), buttonBase), 'tab active outranks button base');
    assert(beatsSpecificity(specificityOf('.hkc .hkc-tab-active:hover:not(:disabled)'), buttonHover), 'tab active hover outranks button hover');
    // Disabled buttons dim through the muted foreground color, never the
    // banned opacity value (the existing disabled-contrast contract holds).
    assert(/\.hkc button:disabled\s*\{[^}]*color:\s*var\(--color-muted-foreground/.test(cssCode),
      'disabled buttons dim through muted foreground color');
    assert(!cssCode.includes('opacity: 0.65'), 'disabled controls never use the banned opacity');

    // 2) Compact profile stacking lives entirely in the 899px block: the
    //    head hides and cell labels show exactly when rows stack.
    const compactQuery = cssCode.match(/@media \(max-width: 899px\) \{([\s\S]*?)^\}/m);
    assert(compactQuery, 'compact layout query present');
    assert(/\.hkc-profile-head\s*\{\s*display:\s*none;\s*\}/.test(compactQuery[1]),
      'profile head hides when rows stack');
    assert(/\.hkc-cell-label\s*\{\s*display:\s*inline;/.test(compactQuery[1]),
      'cell labels show when rows stack');
    const narrowQuery = cssCode.match(/@media \(max-width: 479px\) \{([\s\S]*?)^\}/m);
    assert(narrowQuery && !/\.hkc-profile-head/.test(narrowQuery[1]) && !/\.hkc-cell-label/.test(narrowQuery[1]),
      '479px block does not duplicate profile stacking rules');

    // 3) Per-key input floors: the stale timeout input accepts 0 with the
    //    zero-floor hint; every other key keeps min=1 and the 1-floor hint.
    const floorMounted = await mount({ hostLocale: 'en-US' });
    await openTab('Settings');
    const staleInput = document.querySelector('input[aria-label="New value for Stale reclaim timeout (seconds)"]');
    assert.strictEqual(staleInput.getAttribute('min'), '0', 'stale timeout input accepts 0');
    const staleHint = document.getElementById(staleInput.getAttribute('aria-describedby').split(' ')[0]);
    assert(staleHint.textContent.includes('0 or greater'), 'stale timeout hint states the zero floor');
    assert(staleHint.textContent.includes('0 disables stale detection'), 'stale timeout hint explains the zero value');
    const spawnInput = document.querySelector('input[aria-label="New value for Per-board concurrency cap"]');
    assert.strictEqual(spawnInput.getAttribute('min'), '1', 'other keys floor at 1');
    const spawnHint = document.getElementById(spawnInput.getAttribute('aria-describedby').split(' ')[0]);
    assert(spawnHint.textContent.includes('1 or greater'), 'other-key hint keeps the 1 floor');
    await unmount(floorMounted.root);

    // 4) Tab-aware header refresh: the Usage tab reloads /usage (never
    //    /limits), the aria-label follows the active tab, and a failed
    //    refresh over loaded data surfaces the stale-data banner.
    const refreshCalls = [];
    let usageFails = 0;
    const refreshMounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url) => {
        refreshCalls.push(url);
        if (url.endsWith('/usage')) {
          if (usageFails > 0) { usageFails -= 1; throw new Error('503: usage engine unavailable'); }
          return minimalUsagePayload();
        }
        return makePayload();
      },
    });
    await act(async () => buttonByText('Usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    const usageBefore = refreshCalls.filter((url) => url.endsWith('/usage')).length;
    const limitsBefore = refreshCalls.length - usageBefore;
    assert.strictEqual(usageBefore, 1, 'usage loads on first tab use');
    await act(async () => buttonByLabel('Retry loading usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(refreshCalls.filter((url) => url.endsWith('/usage')).length, usageBefore + 1,
      'Usage-tab refresh reloads /usage');
    assert.strictEqual(refreshCalls.length - refreshCalls.filter((url) => url.endsWith('/usage')).length, limitsBefore,
      'Usage-tab refresh never calls /limits');
    usageFails = 1;
    await act(async () => buttonByLabel('Retry loading usage').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(document.body.textContent.includes('Refresh failed; showing the last loaded values.'),
      'failed usage refresh surfaces the stale-data banner');
    assert(document.querySelector('.hkc-warning details pre').textContent.includes('usage engine unavailable'),
      'banner keeps the server text in technical details');
    await act(async () => buttonByText('Capacity').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert(buttonByLabel('Retry loading limits'), 'refresh aria-label follows the active tab');
    // Issue #6: the Settings tab shares the limits refresh with Capacity.
    await openTab('Settings');
    const limitsBeforeSettingsRefresh = refreshCalls.length;
    await act(async () => buttonByLabel('Retry loading limits').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    assert.strictEqual(refreshCalls.length, limitsBeforeSettingsRefresh + 1, 'Settings-tab refresh reloads /limits');
    assert.strictEqual(refreshCalls[refreshCalls.length - 1], API, 'Settings-tab refresh hits the limits endpoint');
    await unmount(refreshMounted.root);

    // 5) Semantic chip tones render from observed state, and the CSS rules
    //    for all three tones exist.
    const toneMounted = await mount({ hostLocale: 'en-US' });
    assert(document.querySelector('.hkc-chip--live'), 'verified enforcement carries the live tone');
    assert(document.querySelector('.hkc-chip--warning'), 'restart-required carries the warning tone');
    assert(document.querySelector('.hkc-chip--danger'), 'over-capacity carries the danger tone');
    for (const tone of ['live', 'warning', 'danger']) {
      assert(cssCode.includes('.hkc-chip--' + tone + ' {'), 'semantic tone rule present: ' + tone);
    }
    await unmount(toneMounted.root);

    // 6) The pool heading drops the bracket tag when backend equals the
    //    pool name; a distinct backend still renders it.
    const sameName = makePayload();
    sameName.usage.pools = [{ pool: 'local', backend: 'local', used: 1, capacity: 2 }];
    const dedupMounted = await mount({ fetchJSON: async () => sameName });
    const heading = document.querySelector('.hkc-pool-heading');
    assert(heading.textContent.includes('local'), 'pool name renders');
    assert(!heading.textContent.includes('[local]'), 'duplicate backend tag omitted');
    await unmount(dedupMounted.root);

    // 7) Usage table numeric headers carry the numeric class, and the
    //    Korean empty copy says 집계 기간 (window), never 창구 (counter).
    const emptyModels = minimalUsagePayload();
    emptyModels.report.overall.by_model = {};
    const usageMounted = await mount({
      hostLocale: 'ko-KR',
      fetchJSON: async (url) => (url.endsWith('/usage') ? emptyModels : makePayload()),
    });
    await act(async () => buttonByText('사용량').dispatchEvent(new window.MouseEvent('click', { bubbles: true })));
    const numericHeads = document.querySelectorAll('.hkc-usage-head .hkc-usage-numeric');
    assert(numericHeads.length >= 3, 'numeric usage headers carry the numeric class');
    assert(document.body.textContent.includes('이 집계 기간에 모델 관측이 없습니다'), 'Korean empty copy uses 집계 기간');
    assert(!document.body.textContent.includes('창구'), 'Korean mistranslation 창구 is gone');
    await unmount(usageMounted.root);

    console.log('Issue #5 review regressions (tab specificity, refresh routing, input floors, tones, copy) passed.');
  }

  // Issue #6 regressions: the tab strip separation, the callout lifecycle,
  // placeholder current values, and the balanced-grid CSS contracts.
  {
    const { root } = await mount({ hostLocale: 'en-US' });
    const tabs = [...document.querySelectorAll('[role="tab"]')];
    assert.deepStrictEqual(tabs.map(tab => tab.textContent), ['Capacity', 'Usage', 'Settings'],
      'the tab strip offers Capacity, Usage and Settings');
    assert(!document.querySelector('.hkc-setting-card'), 'settings rows never render inside the monitoring view');
    assert(document.querySelector('.hkc-monitor-grid'), 'the monitoring grid renders');
    await unmount(root);

    // The callout disappears when nothing is restart-gated.
    const fresh = makePayload();
    fresh.limits.forEach(entry => { entry.restart_required = false; });
    const freshMounted = await mount({ fetchJSON: async () => fresh });
    assert(!document.querySelector('.hkc-restart-banner'), 'no callout without restart-gated values');
    await unmount(freshMounted.root);

    // Settings tab: one heading, placeholder current values, no repeated
    // boilerplate labels; switching back restores the monitoring-only view.
    const settingsMounted = await mount({ hostLocale: 'en-US' });
    await openTab('Settings');
    assert.deepStrictEqual(
      [...document.querySelectorAll('h2')].map(heading => heading.textContent),
      ['Settings'], 'the settings view carries exactly one heading');
    const settingsTabButton = [...document.querySelectorAll('[role="tab"]')]
      .find(tab => tab.textContent === 'Settings');
    assert.strictEqual(settingsTabButton.getAttribute('aria-selected'), 'true', 'the active tab is marked');
    const globalInput = document.querySelector('input[aria-label="New value for Global concurrency limit"]');
    assert.strictEqual(globalInput.getAttribute('placeholder'), '16', 'the input shows the saved value as a placeholder');
    assert.strictEqual(globalInput.value, '', 'the placeholder never pre-fills the value');
    const poolInput = document.querySelector('input[aria-label="New value for Local worker pool capacity"]');
    assert.strictEqual(poolInput.getAttribute('placeholder'), '5', 'pool rows show their saved value too');
    assert.strictEqual(document.querySelectorAll('.hkc-setting-card label').length, 0, 'repeated field labels are gone');
    assert(!document.body.textContent.includes('Configuration key'), 'the repeated configuration-key label is gone');
    await openTab('Capacity');
    assert(!document.querySelector('.hkc-setting-card'), 'switching back restores the monitoring-only view');
    await unmount(settingsMounted.root);

    // Grid contracts: balanced first row, full-width pool row, flat pool rows.
    assert(cssCode.includes('grid-template-columns: minmax(0, 2fr) minmax(0, 3fr)'));
    assert(/\.hkc-monitor-grid\s*>\s*\.hkc-pool-card\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/.test(cssCode));
    assert(!/\.hkc-pool-row\s*\{[^}]*border:\s*1px/.test(cssCode), 'pool rows are flat list rows, not nested bordered cards');
    console.log('Issue #6 IA regressions (tab separation, callout lifecycle, placeholders, grid) passed.');
  }

  // Usage-table ruling + column alignment: the table element is the single
  // grid owning the column tracks; every row is a subgrid of it, so the
  // column rules land at the same x position in every row. Row rules use
  // the theme variable and the last row drops its trailing rule; row
  // spacing lives in the row padding (the table carries only the subgrid
  // column gap, never a row gap).
  {
    assert(/\.hkc-usage-row\s*\{[^}]*border-bottom:\s*1px solid var\(--color-border/.test(cssCode),
      'usage rows are separated by theme-variable row rules');
    assert(/\.hkc-usage-row:last-child\s*\{[^}]*border-bottom:\s*0/.test(cssCode),
      'the last usage row drops the trailing rule');
    assert(/\.hkc-usage-table\s*\{[^}]*display:\s*grid/.test(cssCode),
      'the usage table is the grid that owns the column tracks');
    assert(/\.hkc-usage-table\s*\{[^}]*grid-template-columns:\s*var\(--hkc-usage-tracks\)/.test(cssCode),
      'the table declares the shared track template');
    assert(!/\.hkc-usage-table\s*\{[^}]*row-gap/.test(cssCode),
      'rows stack without a table-level row gap; spacing comes from row padding');
    assert(/\.hkc-usage-row\s*\{[^}]*grid-template-columns:\s*subgrid/.test(cssCode),
      'every usage row is a subgrid of the table tracks so columns align across rows');
    assert(/\.hkc-usage-row\s*\{[^}]*grid-column:\s*1\s*\/\s*-1/.test(cssCode),
      'every usage row spans all table tracks');
    assert(!/\.hkc-usage-row\s*\{[^}]*min-width:\s*480px/.test(cssCode),
      'the per-row 480px min-width is gone — narrow viewports scroll via the text-column floor');
    // Column ruling: adjacent right-aligned numbers merge without vertical
    // boundaries; every cell after the first carries a full-height rule.
    assert(/\.hkc-usage-row > span \+ span\s*\{[^}]*border-left:\s*1px solid var\(--color-border/.test(cssCode),
      'usage-table columns carry vertical separators after the first column');
    assert(/\.hkc-usage-row\s*\{[^}]*align-items:\s*stretch/.test(cssCode),
      'stretched cells let column separators span the full row height');
    // DOM contract: the track template lives on the table element; rows carry
    // no inline track style — they subgrid the table's tracks.
    const alignedMounted = await mount({
      hostLocale: 'en-US',
      fetchJSON: async (url) => (url.endsWith('/usage') ? minimalUsagePayload() : makePayload()),
    });
    await openTab('Usage');
    const usageTableEl = document.querySelector('.hkc-usage-table');
    assert(usageTableEl && (usageTableEl.getAttribute('style') || '').includes('--hkc-usage-tracks'),
      'the table element carries the shared track template');
    const usageRowEl = document.querySelector('.hkc-usage-row');
    assert(usageRowEl && !(usageRowEl.getAttribute('style') || '').includes('--hkc-usage-tracks'),
      'rows carry no inline track style — they subgrid the table tracks');
    // 스택용 셀 라벨 단정: 각 사용 테이블의 데이터 셀은 값 앞에 헤드 행의
    // 로컬라이즈된 라벨과 동일 텍스트의 .hkc-usage-cell-label 스팬을 담는다
    // (새 로케일 키 없이 재사용 — 4개 언어 패리티가 자동으로 유지된다).
    const usageTables = [...document.querySelectorAll('.hkc-usage-table')];
    assert(usageTables.length > 0, 'usage tables render');
    for (const table of usageTables) {
      const headCells = [...table.querySelectorAll('.hkc-usage-head [role="columnheader"]')];
      assert(headCells.length > 0, 'each usage table keeps its desktop head row');
      const dataRows = [...table.querySelectorAll('.hkc-usage-row:not(.hkc-usage-head)')];
      assert(dataRows.length > 0, 'each usage table renders data rows');
      for (const row of dataRows) {
        const cells = [...row.children];
        assert.strictEqual(cells.length, headCells.length, 'every usage data row carries one cell per column');
        cells.forEach((cell, index) => {
          const label = cell.firstElementChild;
          assert(label && label.classList.contains('hkc-usage-cell-label'),
            'each usage cell leads with its stacked-mode column label span');
          assert.strictEqual(label.textContent, headCells[index].textContent,
            'the stacked label reuses the localized head label verbatim — no new locale keys');
        });
      }
    }
    await unmount(alignedMounted.root);
    console.log('Usage-table ruling and subgrid column alignment passed.');
  }

  // Desktop half (issue #17): the Webapp/Desktop renderer loads
  // desktop/plugin.js uncompiled, so this suite pins its ESM syntax and
  // registration markers; the deep contract lives in pytest
  // (tests/test_desktop_plugin_half.py).
  {
    const os = require('os');
    const { spawnSync } = require('child_process');
    const pluginPath = path.join(__dirname, '..', 'desktop', 'plugin.js');
    const source = fs.readFileSync(pluginPath, 'utf8');
    const workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'hkc-desktop-'));
    const mjsPath = path.join(workDir, 'plugin.mjs');
    fs.writeFileSync(mjsPath, source);
    const check = spawnSync(process.execPath, ['--check', mjsPath], { encoding: 'utf8' });
    fs.rmSync(workDir, { recursive: true, force: true });
    assert.strictEqual(check.status, 0, 'desktop/plugin.js must parse as ESM: ' + String(check.stderr || ''));
    assert(source.includes('area: ROUTES_AREA'), 'desktop half registers the workspace route');
    assert(source.includes('area: SIDEBAR_NAV_AREA'), 'desktop half registers the nav row');
    // Locale interpolator regression (PR #18 review): positional arguments
    // cross locales — every bundle accepts (used, capacity) and renders the
    // same numbers in its own word order. ko/ja once shipped flipped
    // signatures and printed the two numbers backwards.
    const localesStart = source.indexOf('const LOCALES = {');
    assert(localesStart >= 0, 'LOCALES block present');
    const localesEnd = source.indexOf(String.fromCharCode(10) + '}', localesStart);
    assert(localesEnd > localesStart, 'LOCALES block closes');
    const LOCALES = eval('(' + source.slice(localesStart + 'const LOCALES = '.length, localesEnd + 2) + ')');
    const interpolatorCases = {
      en: { usageMetric: '2 used of 16', gaugeLabel: 'Usage: 2 of 16' },
      ko: { usageMetric: '16개 중 2개 사용', gaugeLabel: '사용량: 16 중 2' },
      zh: { usageMetric: '已使用 2 / 16', gaugeLabel: '用量：2 / 16' },
      ja: { usageMetric: '16 件中 2 件を使用', gaugeLabel: '使用量: 16 中 2' },
    };
    for (const [loc, expected] of Object.entries(interpolatorCases)) {
      for (const [key, want] of Object.entries(expected)) {
        const got = LOCALES[loc][key](2, 16);
        assert.strictEqual(got, want,
          loc + '.' + key + '(2, 16) must render as ' + JSON.stringify(want) + ', got ' + JSON.stringify(got));
      }
    }
    console.log('Desktop half syntax + registration markers + locale interpolator order passed.');
  }

  console.log('ALL kanban-capacity UI real React tests PASSED.');
}

runTests().catch(error => {
  console.error('Test run failed:', error);
  process.exit(1);
});