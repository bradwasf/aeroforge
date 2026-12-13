/**
 * Settings screen: unit conversions, client checks, the loosening preview, unsaved edits with
 * per-key compare-and-swap, the save / conflict / confirmation flows against a mocked API, the
 * UI-preference sync (one-time copy-up, then the service wins), and every control type.
 */
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { queryCache } from '../../src/api/query';
import { ExternalTools, FieldControl, McpConnect, SolverList, type ControlProps } from '../../src/components/settings/controls';
import {
  bestUnit,
  BYTE_UNITS,
  buildRequest,
  checkValue,
  conflicts,
  decideUiSync,
  DURATION_UNITS,
  editDraft,
  fieldErrorsOf,
  formatBytes,
  formatValue,
  fromUnit,
  IMPERIAL_UNITS,
  isVisible,
  loosens,
  budgetShare,
  componentsOf,
  externalTools,
  machineHelp,
  solverLine,
  serviceAddress,
  matchesSearch,
  normalizeSettings,
  parseNumber,
  previewLoosening,
  problemsFor,
  resolveConflict,
  saveSettings,
  storedFieldErrors,
  toUnit,
  uiChanges,
  uiPrefsOf,
  applyLabel,
  type Drafts,
  type FieldDesc,
  mcpClientSnippet,
  normalizeUnits,
  type SettingsDoc,
  type SettingsUpdate,
} from '../../src/lib/settings';
import { themeStore } from '../../src/lib/theme';
import { app } from '../../src/state/app';
import { invalidationsFor } from '../../src/state/events';
import { startUiSync } from '../../src/state/uiprefs';

// --- fixtures ---------------------------------------------------------------------------------
function fd(p: Partial<FieldDesc> & Pick<FieldDesc, 'key' | 'type'>): FieldDesc {
  return {
    section: 'x',
    level: 'advanced',
    label: p.key,
    help: '',
    unit: null,
    nullable: false,
    null_label: null,
    options: [],
    default: null,
    apply: 'live',
    guard: 'human',
    restart_required: false,
    human_only: true,
    visible_if: null,
    ...p,
  } as FieldDesc;
}
const F = {
  workers: fd({ key: 'execution.max_workers', type: 'int', minimum: 1, maximum: 256, default: 4, label: 'Analyses that may run at the same time' }),
  timeout: fd({ key: 'execution.node_timeout_s', type: 'duration', unit: 's', nullable: true, null_label: 'No limit', default: 3600, exclusive_minimum: 0 }),
  memory: fd({ key: 'execution.node_memory_bytes', type: 'bytes', unit: 'B', nullable: true, null_label: 'No limit', minimum: 64 * 1024 ** 2 }),
  upload: fd({ key: 'imports.max_upload_bytes', type: 'bytes', unit: 'B', default: 64 * 1024 ** 2, minimum: 1024 ** 2, maximum: 1024 ** 3 }),
  cases: fd({ key: 'agent.max_cases_per_run', type: 'int', guard: 'agent_limit', default: 1000, minimum: 1, label: 'Experiment cases per run' }),
  tier: fd({
    key: 'agent.tier',
    type: 'enum',
    guard: 'agent_limit',
    default: 'propose',
    options: ['read', 'propose', 'report', 'execute', 'agent'].map((v) => ({ value: v, label: v[0]!.toUpperCase() + v.slice(1), description: `${v} level` })),
  }),
  theme: fd({ key: 'ui.theme', type: 'enum', default: 'system', options: ['system', 'light', 'dark'].map((v) => ({ value: v, label: v, description: '' })) }),
  provider: fd({ key: 'assistant.provider', type: 'enum', nullable: true, null_label: 'Automatic', options: [{ value: 'claude', label: 'Claude Code', description: '' }] }),
  allow: fd({ key: 'agent.run_allowlist', type: 'string_list', guard: 'agent_limit', default: [], visible_if: 'agent.tier>=execute' }),
  roots: fd({ key: 'agent.import_roots', type: 'path_list', guard: 'agent_limit', default: [] }),
  projects: fd({ key: 'agent.projects', type: 'project_list', guard: 'agent_limit', nullable: true, null_label: 'All projects' }),
  enabled: fd({ key: 'assistant.providers.claude.enabled', type: 'bool', nullable: true, null_label: 'Default' }),
  flag: fd({ key: 'x.flag', type: 'bool', default: false }),
  model: fd({ key: 'assistant.custom.model', type: 'string', nullable: true }),
  binary: fd({ key: 'assistant.providers.claude.binary_path', type: 'path', nullable: true, null_label: 'Find automatically' }),
  temp: fd({ key: 'assistant.custom.temperature', type: 'float', nullable: true, null_label: 'Server default', minimum: 0, maximum: 2 }),
  key: fd({ key: 'assistant.custom.api_key', type: 'secret', nullable: true, null_label: 'No key' }),
  units: fd({ key: 'ui.display_units', type: 'unit_map', default: {}, level: 'basic' }),
  budget: fd({ key: 'execution.memory_budget_bytes', type: 'bytes', unit: 'B', nullable: true, null_label: 'No limit', minimum: 64 * 1024 ** 2, maximum: 2 ** 62, label: 'Memory budget per run' }),
  wall: fd({ key: 'assistant.limits.max_wall_s', type: 'duration', unit: 's', guard: 'agent_limit', apply: 'next_chat', default: 3600 }),
};
const byKey = new Map(Object.values(F).map((f) => [f.key, f] as const));

function doc(values: Record<string, unknown> = {}, errors: SettingsDoc['errors'] = []): SettingsDoc {
  return normalizeSettings({
    execution: { max_workers: 4, memory_budget_bytes: null },
    hardware: { platform: 'test', cpu_count: 8, cpu_count_source: 'test', total_memory_bytes: 16 * 1024 ** 3, total_memory_source: 'test' },
    sections: [{ id: 'x', level: 'advanced', title: 'X', description: '', fields: Object.values(F) }],
    values: { 'ui.theme': 'system', 'ui.display_units': {}, ...values },
    errors,
  });
}

/** What `api.putSettings` throws (ApiError's shape: status, message, body). */
function apiError(status: number, code: string, message: string, fields: unknown[]) {
  return Object.assign(new Error(message), { status, body: { error: { code, message, details: { fields } } } });
}

// --- units ------------------------------------------------------------------------------------
describe('durations and sizes', () => {
  it('pick the largest unit the value is a whole number of', () => {
    expect(bestUnit(3600, DURATION_UNITS).id).toBe('h');
    expect(bestUnit(600, DURATION_UNITS).id).toBe('min');
    expect(bestUnit(90, DURATION_UNITS).id).toBe('s');
    expect(bestUnit(0.5, DURATION_UNITS).id).toBe('s');
    expect(bestUnit(64 * 1024 ** 2, BYTE_UNITS).id).toBe('MiB');
    expect(bestUnit(1024 ** 3, BYTE_UNITS).id).toBe('GiB');
    expect(bestUnit(1536 * 1024 ** 2, BYTE_UNITS).id).toBe('MiB');
  });
  it('round-trip exactly through what is shown and typed', () => {
    for (const v of [1, 0.5, 59, 60, 90, 600, 3600, 5400, 86400, 1e-3, 7200.25])
      for (const u of DURATION_UNITS) expect(fromUnit(Number(String(toUnit(v, u))), u, 'duration'), `${v} in ${u.id}`).toBe(v);
    for (const v of [1024 ** 2, 64 * 1024 ** 2, 1024 ** 3, 1536 * 1024 ** 2, 1_000_000, 123_456_789])
      for (const u of BYTE_UNITS) expect(fromUnit(Number(String(toUnit(v, u))), u, 'bytes'), `${v} in ${u.id}`).toBe(v);
  });
  it('typed fractions of a unit become exact stored values', () => {
    expect(fromUnit(1.5, DURATION_UNITS[1]!, 'duration')).toBe(90);
    expect(fromUnit(0.1, DURATION_UNITS[2]!, 'duration')).toBe(360);
    expect(fromUnit(1.5, BYTE_UNITS[1]!, 'bytes')).toBe(1536 * 1024 ** 2);
    expect(fromUnit(0.3, BYTE_UNITS[0]!, 'bytes')).toBe(314573); // whole bytes
  });
  it('parse plain numbers only', () => {
    expect(parseNumber(' 42 ')).toBe(42);
    expect(parseNumber('1 000')).toBe(1000);
    expect(parseNumber('1e3')).toBe(1000);
    expect(parseNumber('-2.5')).toBe(-2.5);
    for (const bad of ['', 'abc', '5 min', '1,5', 'Infinity', 'NaN', '0x10']) expect(parseNumber(bad), bad).toBeNull();
  });
  it('format values for sentences', () => {
    expect(formatValue(F.timeout, 3600)).toBe('1 h');
    expect(formatValue(F.timeout, null)).toBe('No limit');
    expect(formatValue(F.upload, 64 * 1024 ** 2)).toBe('64 MiB');
    expect(formatValue(F.cases, 20000)).toBe('20 000');
    expect(formatValue(F.tier, 'execute')).toBe('Execute');
    expect(formatValue(F.provider, null)).toBe('Automatic');
    expect(formatValue(F.flag, true)).toBe('On');
    expect(formatValue(F.roots, [])).toBe('none');
    expect(formatValue(F.units, { m: 'ft' })).toBe('1 custom');
    expect(formatBytes(16 * 1024 ** 3)).toBe('16 GiB');
    expect(formatBytes(1.5 * 1024 ** 3)).toBe('1.5 GiB');
  });
});

// --- checks -----------------------------------------------------------------------------------
describe('client checks', () => {
  it('bounds and whole numbers', () => {
    expect(checkValue(F.workers, 4)).toBeNull();
    expect(checkValue(F.workers, 0)).toMatch(/from 1 to 256/);
    expect(checkValue(F.workers, 2.5)).toMatch(/whole number/);
    expect(checkValue(F.workers, null)).toMatch(/cannot be empty/);
    expect(checkValue(F.timeout, 0)).toMatch(/above 0/);
    expect(checkValue(F.timeout, null)).toBeNull();
    expect(checkValue(F.memory, 1024)).toMatch(/at least 64 MiB/);
    expect(checkValue(F.upload, 2 * 1024 ** 3)).toMatch(/from 1 MiB to 1 GiB/);
  });
  it('lists and paths', () => {
    expect(checkValue(F.roots, ['/data'])).toBeNull();
    expect(checkValue(F.roots, ['data'])).toMatch(/absolute/);
    expect(checkValue(F.roots, ['/a', ''])).toMatch(/empty/);
    expect(checkValue(F.binary, 'claude')).toMatch(/absolute/);
    expect(checkValue(F.tier, 'root')).toMatch(/options/);
  });
  it('search matches every word of label, help, key or section', () => {
    expect(matchesSearch(F.workers, 'Performance', 'analyses same')).toBe(true);
    expect(matchesSearch(F.workers, 'Performance', 'perf')).toBe(true);
    expect(matchesSearch(F.workers, 'Performance', 'max_workers')).toBe(true);
    expect(matchesSearch(F.workers, 'Performance', 'memory')).toBe(false);
    expect(matchesSearch(F.tier, 'MCP', 'execute')).toBe(true); // option labels count
  });
  it('visible_if by option order', () => {
    expect(isVisible(F.allow, { 'agent.tier': 'execute' }, byKey)).toBe(true);
    expect(isVisible(F.allow, { 'agent.tier': 'agent' }, byKey)).toBe(true);
    expect(isVisible(F.allow, { 'agent.tier': 'report' }, byKey)).toBe(false);
    expect(isVisible(F.workers, {}, byKey)).toBe(true);
  });
  it('apply badges', () => {
    expect(applyLabel(F.workers)).toBeNull();
    expect(applyLabel(F.wall)).toBe('New chats');
    expect(applyLabel({ ...F.tier, apply: 'mcp_reconnect' })).toBe('When clients reconnect');
  });
});

// --- loosening --------------------------------------------------------------------------------
describe('loosening preview', () => {
  it('mirrors the service rules', () => {
    expect(loosens('agent.max_cases_per_run', 1000, 2000)).toBe(true);
    expect(loosens('agent.max_cases_per_run', 1000, 10)).toBe(false);
    expect(loosens('agent.max_cases_per_run', 1000, null)).toBe(true); // limit removed
    expect(loosens('agent.max_cases_per_run', null, 5)).toBe(false); // no limit before
    expect(loosens('agent.tier', 'propose', 'execute')).toBe(true);
    expect(loosens('agent.tier', 'agent', 'read')).toBe(false);
    expect(loosens('assistant.tier', 'propose', 'agent')).toBe(true);
    expect(loosens('agent.import_roots', ['/a'], ['/a', '/b'])).toBe(true);
    expect(loosens('agent.import_roots', ['/a', '/b'], ['/b'])).toBe(false);
    expect(loosens('agent.run_allowlist', [], ['aero.*'])).toBe(true);
    expect(loosens('agent.projects', ['p1'], null)).toBe(true); // all projects
    expect(loosens('agent.projects', null, ['p1'])).toBe(false);
    expect(loosens('agent.projects', ['p1'], ['p1', 'p2'])).toBe(true);
  });
  it('lists only the agent limits an edit raises', () => {
    let d: Drafts = {};
    d = editDraft(d, F.cases.key, 5000, 1000);
    d = editDraft(d, F.workers.key, 16, 4); // human setting: never a loosening
    d = editDraft(d, F.tier.key, 'read', 'propose'); // lower
    const out = previewLoosening([F.cases, F.workers, F.tier], d);
    expect(out).toEqual([{ field: F.cases.key, label: F.cases.label, old: 1000, new: 5000 }]);
  });
});

// --- drafts -----------------------------------------------------------------------------------
describe('unsaved edits', () => {
  it('editing back to the stored value drops the edit', () => {
    let d = editDraft({}, F.workers.key, 8, 4);
    expect(d).toEqual({ [F.workers.key]: { value: 8, base: 4 } });
    d = editDraft(d, F.workers.key, 6, 4);
    expect(d[F.workers.key]).toEqual({ value: 6, base: 4 }); // base stays the first stored value
    expect(editDraft(d, F.workers.key, 4, 4)).toEqual({});
  });
  it('one batch with expected (never for the secret)', () => {
    let d: Drafts = {};
    d = editDraft(d, F.workers.key, 8, 4);
    d = editDraft(d, F.timeout.key, null, 3600);
    d = editDraft(d, F.key.key, 'sk-1', { set: false });
    const body = buildRequest([F.workers.key, F.timeout.key, F.key.key, 'not.edited'], d, byKey);
    expect(body).toEqual({
      changes: { [F.workers.key]: 8, [F.timeout.key]: null, [F.key.key]: 'sk-1' },
      expected: { [F.workers.key]: 4, [F.timeout.key]: 3600 },
    });
    expect(buildRequest([F.workers.key], d, byKey, true).confirm_loosen).toBe(true);
  });
  it('a change in another window is a conflict for that key only', () => {
    let d: Drafts = {};
    d = editDraft(d, F.workers.key, 8, 4);
    d = editDraft(d, F.cases.key, 50, 1000);
    const values = { [F.workers.key]: 6, [F.cases.key]: 1000 };
    expect(conflicts(d, values, byKey)).toEqual([F.workers.key]);
    const mine = resolveConflict(d, F.workers.key, 'mine', 6);
    expect(mine[F.workers.key]).toEqual({ value: 8, base: 6 });
    expect(conflicts(mine, values, byKey)).toEqual([]);
    expect(buildRequest([F.workers.key], mine, byKey).expected).toEqual({ [F.workers.key]: 6 });
    const theirs = resolveConflict(d, F.workers.key, 'theirs', 6);
    expect(F.workers.key in theirs).toBe(false);
  });
});

// --- save outcomes ----------------------------------------------------------------------------
describe('save, conflict and confirmation flows (mocked API)', () => {
  const body: SettingsUpdate = { changes: { [F.cases.key]: 5000 }, expected: { [F.cases.key]: 1000 } };

  it('saved', async () => {
    const put = vi.fn(async () => doc({ [F.cases.key]: 5000 }));
    const out = await saveSettings(put, body);
    expect(put).toHaveBeenCalledWith(body);
    expect(out.kind).toBe('saved');
  });

  it('raising a limit asks first, then sends the same batch with confirm_loosen', async () => {
    const loosen = [{ field: F.cases.key, label: 'Experiment cases per run', old: 1000, new: 5000, consequence: 'AI agents will be able to run experiments with more cases.' }];
    const put = vi.fn(async (b: SettingsUpdate) => {
      if (!b.confirm_loosen) throw apiError(409, 'confirmation_required', 'raising AI agent limits needs your confirmation', loosen);
      return doc({ [F.cases.key]: 5000 });
    });
    const first = await saveSettings(put, body);
    expect(first).toEqual({ kind: 'confirm', message: 'raising AI agent limits needs your confirmation', items: loosen });
    const again = await saveSettings(put, { ...body, confirm_loosen: true });
    expect(again.kind).toBe('saved');
    expect(put).toHaveBeenLastCalledWith({ ...body, confirm_loosen: true });
  });

  it('a stale expected value is a conflict with the current value', async () => {
    const put = vi.fn(async () => {
      throw apiError(409, 'settings_conflict', 'settings changed since they were loaded', [{ field: F.cases.key, label: 'x', expected: 1000, current: 3000 }]);
    });
    const out = await saveSettings(put, body);
    expect(out).toMatchObject({ kind: 'conflict', items: [{ field: F.cases.key, expected: 1000, current: 3000 }] });
  });

  it('field errors map to their keys (service and request validation)', async () => {
    const put = vi.fn(async () => {
      throw apiError(422, 'invalid_settings', '2 settings are invalid', [
        { field: F.workers.key, message: 'Must be a whole number from 1 to 256.' },
        { field: F.cases.key, message: 'Must be at least 1.' },
      ]);
    });
    const out = await saveSettings(put, body);
    expect(out).toEqual({ kind: 'invalid', message: '2 settings are invalid', errors: { [F.workers.key]: 'Must be a whole number from 1 to 256.', [F.cases.key]: 'Must be at least 1.' } });
    expect(fieldErrorsOf({ detail: [{ loc: ['body', 'changes', 'x.y'], msg: 'bad' }, { loc: ['body', 'nope'], msg: 'extra' }] })).toEqual({ 'x.y': 'bad', '': 'extra' });
  });

  it('anything else is a plain error', async () => {
    expect(await saveSettings(async () => Promise.reject(Object.assign(new Error('API unreachable'), { status: 0, body: null })), body)).toEqual({ kind: 'error', message: 'API unreachable' });
    expect(await saveSettings(async () => Promise.reject(new Error('boom')), body)).toEqual({ kind: 'error', message: 'boom' });
  });
});

// --- invalid stored sections ------------------------------------------------------------------
describe('stored-settings problems', () => {
  const problem = { section: 'agent', message: 'agent.bogus: This is not a known setting.', effect: 'AI agents cannot start until this is repaired.', fields: [{ field: 'agent.bogus', message: 'This is not a known setting.' }, { field: F.cases.key, message: 'Must be at least 1.' }] };
  it('are shown on the sections whose keys they concern', () => {
    const d = doc({}, [problem]);
    expect(problemsFor(d, [F.cases.key, F.tier.key])).toHaveLength(1);
    expect(problemsFor(d, [F.workers.key])).toHaveLength(0);
    expect(storedFieldErrors(d)).toEqual({ 'agent.bogus': 'This is not a known setting.', [F.cases.key]: 'Must be at least 1.' });
    const file = doc({}, [{ section: 'file', message: 'not JSON', effect: 'defaults', fields: [] }]);
    expect(problemsFor(file, [F.workers.key])).toHaveLength(1); // an unreadable file concerns every section
  });
});

// --- UI preferences ---------------------------------------------------------------------------
describe('UI preferences sync (decisions)', () => {
  const dflt = { theme: 'system' as const, units: {} };
  it('copies this origin up once when the service has only the defaults', () => {
    expect(decideUiSync(true, dflt, { theme: 'dark', units: { m: 'ft', kg: 'kg' } })).toEqual({ action: 'push', prefs: { theme: 'dark', units: { m: 'ft' } } });
    expect(decideUiSync(true, dflt, dflt)).toEqual({ action: 'pull', prefs: dflt });
    // the service already has preferences, or this origin synced before: the service wins
    expect(decideUiSync(true, { theme: 'light', units: {} }, { theme: 'dark', units: {} }).action).toBe('pull');
    expect(decideUiSync(false, dflt, { theme: 'dark', units: {} }).action).toBe('pull');
  });
  it('sends only what differs', () => {
    expect(uiChanges(dflt, dflt)).toEqual({});
    expect(uiChanges(dflt, { theme: 'dark', units: { m: 'm' } })).toEqual({ 'ui.theme': 'dark' });
    expect(uiChanges(dflt, { theme: 'system', units: IMPERIAL_UNITS as Record<string, string> })).toEqual({ 'ui.display_units': IMPERIAL_UNITS });
  });
  it('keeps only display units the menus offer', () => {
    expect(normalizeUnits('ft')).toEqual({});
    expect(normalizeUnits(['ft'])).toEqual({});
    expect(normalizeUnits(null)).toEqual({});
    expect(normalizeUnits({ m: 'furlong', kg: 'N', s: 'min', Pa: 'Pa', N: 3 })).toEqual({ s: 'min' });
    expect(normalizeUnits(IMPERIAL_UNITS)).toEqual(IMPERIAL_UNITS);
  });
  it('ignores an invalid ui section', () => {
    expect(uiPrefsOf(doc({ 'ui.theme': 'dark' }))).toEqual({ theme: 'dark', units: {} });
    expect(uiPrefsOf(doc({}, [{ section: 'ui', message: 'x', effect: 'y', fields: [] }]))).toBeNull();
    expect(uiPrefsOf(doc({ 'ui.theme': 'neon' }))).toBeNull();
  });
});

describe('UI preferences sync (startUiSync)', () => {
  let store: Map<string, string>;
  beforeEach(() => {
    store = new Map();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
    vi.useFakeTimers();
    queryCache.clear();
    themeStore.set('system');
    app.set((s) => ({ ...s, displayUnits: {} }));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('first run: copies local preferences up when the service has none', async () => {
    themeStore.set('dark');
    app.set((s) => ({ ...s, displayUnits: { m: 'ft' } }));
    const put = vi.fn(async () => doc({ 'ui.theme': 'dark', 'ui.display_units': { m: 'ft' } }));
    const stop = startUiSync({ getSettings: async () => doc(), putSettings: put });
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledTimes(1);
    expect(put).toHaveBeenCalledWith({ changes: { 'ui.theme': 'dark', 'ui.display_units': { m: 'ft' } } });
    expect(store.get('aeroforge.ui.synced')).toBe('1');
    stop();
  });

  it('a failed copy-up keeps the local preferences and is tried again', async () => {
    themeStore.set('dark');
    app.set((s) => ({ ...s, displayUnits: { m: 'ft' } }));
    const unavailable = Object.assign(new Error('Service Unavailable'), { status: 503, body: null });
    const put = vi
      .fn<(b: SettingsUpdate) => Promise<SettingsDoc>>()
      .mockRejectedValueOnce(unavailable)
      .mockImplementation(async (b) => doc({ ...b.changes }));
    const stop = startUiSync({ getSettings: async () => doc(), putSettings: put });
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledTimes(1);
    // not synced, and nothing local was overwritten by the service's defaults
    expect(store.get('aeroforge.ui.synced')).toBeUndefined();
    expect(themeStore.get()).toBe('dark');
    expect(app.get().displayUnits).toEqual({ m: 'ft' });
    // the next settings (a refetch, a reconnect) try the copy-up again
    queryCache.set('settings', doc());
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledTimes(2);
    expect(put).toHaveBeenLastCalledWith({ changes: { 'ui.theme': 'dark', 'ui.display_units': { m: 'ft' } } });
    expect(store.get('aeroforge.ui.synced')).toBe('1');
    stop();
  });

  it('copies up only display units the menus offer', async () => {
    // an old cache held a single unit string; others were hand-edited
    app.set((s) => ({ ...s, displayUnits: 'ft' as unknown as Record<string, string> }));
    themeStore.set('dark');
    const put = vi.fn(async (b: SettingsUpdate) => doc({ ...b.changes }));
    let stop = startUiSync({ getSettings: async () => doc(), putSettings: put });
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledWith({ changes: { 'ui.theme': 'dark' } });
    stop();
    store.clear();
    queryCache.clear();
    themeStore.set('system');
    app.set((s) => ({ ...s, displayUnits: { m: 'furlong', kg: 'lb', s: 'm', rad: 'rad' } }));
    put.mockClear();
    stop = startUiSync({ getSettings: async () => doc(), putSettings: put });
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledWith({ changes: { 'ui.display_units': { kg: 'lb' } } });
    stop();
  });

  it('afterwards the service wins, and local changes are sent', async () => {
    store.set('aeroforge.ui.synced', '1');
    themeStore.set('dark');
    let server = doc({ 'ui.theme': 'light', 'ui.display_units': { kg: 'lb' } });
    const put = vi.fn(async (b: SettingsUpdate) => (server = doc({ ...server.values, ...b.changes })));
    const stop = startUiSync({ getSettings: async () => server, putSettings: put });
    await vi.runAllTimersAsync();
    expect(themeStore.get()).toBe('light');
    expect(app.get().displayUnits).toEqual({ kg: 'lb' });
    expect(put).not.toHaveBeenCalled();
    themeStore.set('dark'); // e.g. the theme button
    await vi.runAllTimersAsync();
    expect(put).toHaveBeenCalledWith({ changes: { 'ui.theme': 'dark' } });
    // a change from another window arrives as a refetch: applied here
    queryCache.set('settings', doc({ 'ui.theme': 'system', 'ui.display_units': {} }));
    expect(themeStore.get()).toBe('system');
    expect(app.get().displayUnits).toEqual({});
    stop();
  });
});

describe('connecting an MCP client', () => {
  const client = { command: 'uv', args: ['--directory', '/src/AeroForge', 'run', 'aeroforge-mcp', '--home', '/data/My "home"'], available: true };
  it('is the mcpServers entry with the command and arguments as given', () => {
    const text = mcpClientSnippet(client);
    expect(JSON.parse(text)).toEqual({ mcpServers: { aeroforge: { command: 'uv', args: client.args } } });
    expect(text).toContain('\n  "mcpServers"'); // indented, to paste as is
  });
  it('is shown read-only with a Copy button, and says when the server is missing', () => {
    const html = renderToStaticMarkup(createElement(McpConnect, { client }));
    expect(html).toContain('Connect a client');
    expect(html).toContain('aeroforge-mcp');
    expect(html).toContain('Copy');
    expect(html).not.toMatch(/<(input|textarea)/);
    expect(html).not.toContain('does not include the MCP server');
    expect(renderToStaticMarkup(createElement(McpConnect, { client: { ...client, available: false } }))).toContain('does not include the MCP server');
  });
});

describe('live updates', () => {
  it('settings.updated refetches the settings and the assistant', () => {
    expect(invalidationsFor({ seq: 1, ts: '', type: 'settings.updated', project: null, run_id: null, data: { fields: ['ui.theme'] } })).toEqual(['settings', 'assistant']);
  });
});

// --- controls ---------------------------------------------------------------------------------
function render(field: FieldDesc, value: unknown, extra: Partial<ControlProps> = {}): string {
  const props: ControlProps = {
    field,
    value,
    stored: value,
    drafted: false,
    onChange: () => undefined,
    onInvalid: () => undefined,
    id: 'c',
    describedBy: 'c-help',
    ...extra,
  };
  return renderToStaticMarkup(createElement(FieldControl, props));
}

describe('run memory budget', () => {
  const GiB = 1024 ** 3;
  it('is a bytes control with "No limit" (unset by default)', () => {
    const none = render(F.budget, null);
    expect(none).toContain('No limit');
    expect(none).toMatch(/type="checkbox"[^>]*checked=""/);
    expect(none).toMatch(/<input[^>]*id="c"[^>]*disabled=""/);
    const set = render(F.budget, 8 * GiB);
    expect(set).toContain('value="8"');
    expect(set).toMatch(/<option value="GiB" selected="">/);
    expect(set).not.toMatch(/type="checkbox"[^>]*checked=""/);
  });
  it('is checked against its floor on the client too', () => {
    expect(checkValue(F.budget, 64 * 1024 ** 2 - 1)).toMatch(/^Must be from 64 MiB to /);
    expect(checkValue(F.budget, 1.5)).not.toBeNull();
    expect(checkValue(F.budget, null)).toBeNull();
    expect(checkValue(F.budget, 8 * GiB)).toBeNull();
    expect(checkValue(F.budget, 2 ** 62)).toBeNull();
    expect(checkValue(F.budget, 2 ** 63)).toMatch(/^Must be from 64 MiB to /);
  });
  it('shows the per-node cap: budget ÷ analyses at the same time, rounded down', () => {
    expect(budgetShare(8 * GiB, 4)).toBe(2 * GiB);
    expect(budgetShare(1000, 3)).toBe(333);
    expect(budgetShare(null, 4)).toBeNull();
    expect(budgetShare(8 * GiB, 0)).toBeNull();
    const d = doc();
    expect(machineHelp(F.budget, d, { 'execution.memory_budget_bytes': 8 * GiB, 'execution.max_workers': 4 })).toBe(
      'With 4 analyses at the same time, each analysis node may use at most 2 GiB. This computer has 16 GiB of memory.',
    );
    // an unsaved worker count is what the cap is computed from
    expect(machineHelp(F.budget, d, { 'execution.memory_budget_bytes': 8 * GiB, 'execution.max_workers': 1 })).toMatch(/^With 1 analysis at the same time, each analysis node may use at most 8 GiB\./);
    // without a budget, only the computer's memory
    expect(machineHelp(F.budget, d, { 'execution.memory_budget_bytes': null, 'execution.max_workers': 4 })).toBe('This computer has 16 GiB of memory.');
  });
  it('a --workers override for this session decides the cap, as it does for runs', () => {
    const d = { ...doc(), overrides: { 'execution.max_workers': { value: 2, source: '--workers' } } };
    expect(machineHelp(F.budget, d, { 'execution.memory_budget_bytes': 8 * GiB, 'execution.max_workers': 4 })).toMatch(/^With 2 analyses .* at most 4 GiB\./);
  });
});

describe('controls by registry type', () => {
  it('int: a number input with bounds feedback left to the row', () => {
    const html = render(F.workers, 4);
    expect(html).toContain('id="c"');
    expect(html).toContain('value="4"');
    expect(html).toContain('inputMode="numeric"');
  });
  it('float, nullable: "Server default" ticks off the input', () => {
    const html = render(F.temp, null);
    expect(html).toMatch(/type="checkbox"[^>]*checked=""/);
    expect(html).toContain('Server default');
    expect(html).toMatch(/<input[^>]*id="c"[^>]*disabled=""/);
  });
  it('duration: number + s/min/h, shown in the largest whole unit', () => {
    const html = render(F.wall, 3600);
    expect(html).toContain('value="1"');
    expect(html).toMatch(/<option value="h" selected="">/);
    expect(render(F.wall, 90)).toMatch(/<option value="s" selected="">/);
  });
  it('bytes: number + MiB/GiB', () => {
    const html = render(F.upload, 64 * 1024 ** 2);
    expect(html).toContain('value="64"');
    expect(html).toMatch(/<option value="MiB" selected="">/);
    expect(html).toContain('GiB');
  });
  it('nullable duration: "No limit" disables the input', () => {
    const html = render(F.timeout, null);
    expect(html).toContain('No limit');
    expect(html).toMatch(/type="checkbox"[^>]*checked=""/);
  });
  it('enum with up to three options: a radio group of buttons', () => {
    const html = render(F.theme, 'dark');
    expect(html).toContain('role="radiogroup"');
    expect(html).toMatch(/role="radio" aria-checked="true"[^>]*>dark</);
    expect(render(F.provider, null)).toMatch(/aria-checked="true"[^>]*>Automatic</); // the null choice
  });
  it('group controls are named by the row label (a <label htmlFor> cannot name a group)', () => {
    const named = (html: string, role: string) => expect(html).toMatch(new RegExp(`role="${role}"[^>]*aria-labelledby="c-label"|aria-labelledby="c-label"[^>]*role="${role}"`));
    named(render(F.theme, 'dark', { labelId: 'c-label' }), 'radiogroup');
    named(render(F.roots, ['/a'], { labelId: 'c-label' }), 'group');
    named(render(F.projects, null, { labelId: 'c-label', projects: [] }), 'group');
    const units = render(F.units, {}, { labelId: 'c-label' });
    named(units, 'group');
    expect(units).toMatch(/role="radiogroup" aria-labelledby="c-label c-preset"/);
    expect(units).toContain('id="c-preset"');
  });
  it('enum with more options: a select with the option description', () => {
    const html = render(F.tier, 'execute');
    expect(html).toContain('<select');
    expect(html).toContain('execute level');
  });
  it('bool, and nullable bool (Default / On / Off)', () => {
    expect(render(F.flag, true)).toMatch(/type="checkbox"[^>]*checked=""/);
    const html = render(F.enabled, null);
    expect(html).toContain('<select');
    expect(html).toMatch(/<option value="" selected="">Default<\/option>/);
  });
  it('string and path: empty means not set (placeholder shows what that means)', () => {
    expect(render(F.model, null)).toContain('value=""');
    expect(render(F.binary, null)).toContain('placeholder="Find automatically"');
    expect(render(F.binary, '/opt/claude')).toContain('value="/opt/claude"');
  });
  it('path and text lists: one row per entry, Remove and Add', () => {
    const html = render(F.roots, ['/data/a', '/data/b']);
    expect(html.match(/>Remove</g)).toHaveLength(2);
    expect(html).toContain('value="/data/b"');
    expect(html).toContain('Add folder');
    expect(render(F.allow, [])).toContain('Add entry');
  });
  it('project list: All projects, or a choice of projects', () => {
    expect(render(F.projects, null, { projects: [{ id: 'p1', name: 'Navion' }] })).toMatch(/checked=""[^>]*>All projects/);
    const html = render(F.projects, ['p1', 'gone'], { projects: [{ id: 'p1', name: 'Navion' }] });
    expect(html).toContain('Navion');
    expect(html).toContain('gone'); // still listed, so it can be removed
  });
  it('secret: never pre-filled and never read back', () => {
    const empty = render(F.key, undefined, { stored: { set: false, origin: null, matches: false } });
    expect(empty).toContain('type="password"');
    // uncontrolled: no value attribute at all, so typed text never reaches the markup
    expect(empty).not.toContain('value=');
    const saved = render(F.key, undefined, { stored: { set: true, origin: 'https://llm.example:8443', matches: true } });
    expect(saved).toContain('Key saved for https://llm.example:8443');
    expect(saved).toContain('Replace');
    expect(saved).not.toContain('type="password"');
    // even while a new key is being typed, the stored state carries no key to show
    const typing = render(F.key, 'sk-secret-123', { drafted: true, stored: { set: false } });
    expect(typing).not.toContain('sk-secret-123');
    expect(typing).not.toContain('value=');
    const other = render(F.key, undefined, { stored: { set: true, origin: 'https://a.example', matches: false } });
    expect(other).toContain('not sent');
  });
  it('display units: presets and a table of quantities', () => {
    const html = render(F.units, { m: 'ft' });
    expect(html).toContain('Imperial');
    expect(html).toContain('Length');
    expect(html).toMatch(/<option value="ft" selected="">ft<\/option>/);
    expect(html).toContain('Custom');
  });
});

describe('service address in About (read-only)', () => {
  it('shows the port the service answers on, whichever port it is', () => {
    expect(serviceAddress({ api_port: 47610, host_app: 'desktop' })?.value).toBe('http://127.0.0.1:47610');
    const fallback = serviceAddress({ api_port: 51234, host_app: 'desktop' });
    expect(fallback?.value).toBe('http://127.0.0.1:51234');
    expect(fallback?.help).toContain('any free port');
    expect(fallback?.help).not.toMatch(/\.json|edit (a|the) file/i);
    expect(serviceAddress({ api_port: 8765, host_app: null })?.help).toContain('started on');
  });
  it('shows nothing without a valid port', () => {
    expect(serviceAddress(null)).toBeNull();
    expect(serviceAddress({})).toBeNull();
    expect(serviceAddress({ api_port: null })).toBeNull();
    expect(serviceAddress({ api_port: 0 })).toBeNull();
    expect(serviceAddress({ api_port: 70000 })).toBeNull();
    expect(serviceAddress({ api_port: 1.5 })).toBeNull();
  });
});

describe('components and solvers (read-only)', () => {
  const listing = {
    installed: [
      { id: 'xfoil', version: '6.99.0', revision: 1, origin: 'remote', kind: 'solver-binary', validation_status: 'validated' },
      { id: 'avl', version: '3.52.0', revision: 1, origin: 'external', kind: 'solver-binary', path: '/opt/avl/bin/avl', detected_version: '3.52' },
      { id: 42 },
      null,
    ],
  };
  it('keeps well-formed entries and finds the user-provided tools', () => {
    const list = componentsOf(listing);
    expect(list.map((c) => c.id)).toEqual(['xfoil', 'avl']);
    expect(externalTools(list).map((c) => c.id)).toEqual(['avl']);
    expect(componentsOf(null)).toEqual([]);
    expect(componentsOf({ installed: 'x' })).toEqual([]);
  });
  it('lists external tools with their program and version, or says there are none', () => {
    const html = renderToStaticMarkup(createElement(ExternalTools, { tools: externalTools(componentsOf(listing)) }));
    expect(html).toContain('avl');
    expect(html).toContain('/opt/avl/bin/avl');
    expect(html).toContain('3.52');
    expect(html).not.toContain('<input');
    expect(renderToStaticMarkup(createElement(ExternalTools, { tools: [] }))).toContain('None registered.');
    expect(renderToStaticMarkup(createElement(ExternalTools, { tools: null }))).toContain('Could not be listed.');
  });
  it('shows each solver as available or why not, read-only', () => {
    expect(solverLine({ available: true, version: '6.99' })).toBe('6.99 · available');
    expect(solverLine({ available: false, reason: 'avl executable not found' })).toBe('not available: avl executable not found');
    const html = renderToStaticMarkup(
      createElement(SolverList, {
        solvers: [
          { id: 'xfoil', name: 'XFOIL', available: true, version: '6.99', reason: '' },
          { id: 'avl', name: 'AVL', available: false, version: null, reason: 'not found' },
        ],
      }),
    );
    expect(html).toContain('XFOIL');
    expect(html).toContain('6.99 · available');
    expect(html).toContain('not available: not found');
    expect(html).toContain('Updates &amp; Data');
    expect(html).not.toMatch(/<(input|button)[^>]*>(?!.*Copy)/);
  });
});
