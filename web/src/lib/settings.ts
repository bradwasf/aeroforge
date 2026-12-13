/**
 * Settings screen logic (no React): the registry sent by `GET /api/settings`, unit conversions
 * for durations and sizes, client-side checks, the loosening preview, unsaved edits with
 * per-key compare-and-swap, and the outcome of a save.
 *
 * The service is authoritative: every check here only gives earlier feedback, and a save is
 * judged by `PUT /api/settings` (field errors, `settings_conflict`, `confirmation_required`).
 * See docs/design/settings.md.
 */
import type { components } from '../api/schema.gen';
import { displayUnitsFor } from './units';

type S = components['schemas'];
/** The named properties of a generated schema type (without its open `[key: string]` part). */
type Known<T> = { [K in keyof T as string extends K ? never : number extends K ? never : K]: T[K] };
type RawDoc = Known<S['SettingsResponse']>;
type RawField = Known<S['SettingFieldOut']>;
type RawProblem = Known<S['SettingsProblem']>;
/** A setting as the registry describes it (lists that the API may omit are filled in). */
export type FieldDesc = Omit<RawField, 'options'> & { options: NonNullable<RawField['options']> };
export type SectionDesc = Omit<Known<S['SettingsSectionOut']>, 'fields'> & { fields: FieldDesc[] };
/** A stored section that cannot be used (or `section: "file"`), with its offending fields. */
export type Problem = Omit<RawProblem, 'fields'> & { fields: NonNullable<RawProblem['fields']> };
export type SettingsDoc = Omit<RawDoc, 'sections' | 'values' | 'errors' | 'overrides'> & {
  sections: SectionDesc[];
  values: Record<string, unknown>;
  errors: Problem[];
  overrides: NonNullable<RawDoc['overrides']>;
};
export type SettingsUpdate = Known<S['SettingsUpdate']>;
export type Level = FieldDesc['level'];

/** `GET/PUT /api/settings` answer with every optional list present (the client applies it). */
export function normalizeSettings(d: S['SettingsResponse']): SettingsDoc {
  return {
    ...d,
    sections: (d.sections ?? []).map((s) => ({ ...s, fields: s.fields.map((f) => ({ ...f, options: f.options ?? [] })) })),
    values: d.values ?? {},
    errors: (d.errors ?? []).map((p) => ({ ...p, fields: p.fields ?? [] })),
    overrides: d.overrides ?? {},
  };
}

/** Config sections of the settings file (the first part of every key). */
export const CONFIG_SECTIONS = ['execution', 'agent', 'assistant', 'imports', 'ui'] as const;
export type ConfigSection = (typeof CONFIG_SECTIONS)[number];
export const configSectionOf = (key: string): string => key.split('.')[0] ?? key;

// ---------------------------------------------------------------------------------------------
// equality
// ---------------------------------------------------------------------------------------------
function stable(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(stable);
  if (v && typeof v === 'object') return Object.fromEntries(Object.keys(v as object).sort().map((k) => [k, stable((v as Record<string, unknown>)[k])]));
  return v;
}
/** JSON equality, independent of object key order. */
export const same = (a: unknown, b: unknown): boolean => JSON.stringify(stable(a ?? null)) === JSON.stringify(stable(b ?? null));

// ---------------------------------------------------------------------------------------------
// units: durations are stored in seconds, sizes in bytes
// ---------------------------------------------------------------------------------------------
export interface UnitChoice {
  id: string;
  factor: number;
}
export const DURATION_UNITS: readonly UnitChoice[] = [
  { id: 's', factor: 1 },
  { id: 'min', factor: 60 },
  { id: 'h', factor: 3600 },
];
export const BYTE_UNITS: readonly UnitChoice[] = [
  { id: 'MiB', factor: 1024 ** 2 },
  { id: 'GiB', factor: 1024 ** 3 },
];
export const unitsFor = (type: FieldDesc['type']): readonly UnitChoice[] | null =>
  type === 'duration' ? DURATION_UNITS : type === 'bytes' ? BYTE_UNITS : null;

/** The largest unit in which `value` is a whole number (else the smallest unit). */
export function bestUnit(value: number, units: readonly UnitChoice[]): UnitChoice {
  for (let i = units.length - 1; i > 0; i--) {
    const u = units[i]!;
    if (value !== 0 && Number.isInteger(value / u.factor)) return u;
  }
  return units[0]!;
}

/** `value` (stored unit) shown in `unit`. */
export const toUnit = (value: number, unit: UnitChoice): number => value / unit.factor;

/**
 * A number typed in `unit` back to the stored unit. Sizes are whole bytes; a duration typed in
 * minutes or hours is rounded to the microsecond, so 1.5 min is exactly 90 s.
 */
export function fromUnit(n: number, unit: UnitChoice, type: FieldDesc['type']): number {
  const v = n * unit.factor;
  if (type === 'bytes' || type === 'int') return Math.round(v);
  if (unit.factor === 1) return v;
  return Math.round(v * 1e6) / 1e6;
}

const NUMBER_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/** Parse typed text as a number: `null` for anything that is not one plain number. */
export function parseNumber(text: string): number | null {
  const t = text.trim().replace(/[\s\u202f\u2009_]/g, '');
  if (!NUMBER_RE.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

const group = (n: number): string => {
  if (!Number.isInteger(n)) return String(n);
  return n.toLocaleString('en-US').replace(/,/g, '\u202f');
};

/** A size in bytes, for reading ("16 GiB", "1.5 GiB", "512 MiB"). */
export function formatBytes(n: number): string {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${Number.isInteger(v) ? v : v.toFixed(1).replace(/\.0$/, '')} ${units[i]}`;
}

/**
 * The hard memory cap of every analysis node under a run memory budget: the budget divided by
 * the analyses that may run at the same time, rounded down (the engine's rule). `null` without
 * a budget or a usable worker count.
 */
export function budgetShare(budget: unknown, workers: unknown): number | null {
  if (typeof budget !== 'number' || !Number.isInteger(budget) || budget <= 0) return null;
  if (typeof workers !== 'number' || !Number.isInteger(workers) || workers < 1) return null;
  return Math.floor(budget / workers);
}

/**
 * Text added to a field's help from what the service knows about this computer, and, for the
 * run memory budget, the per-node cap the edited values give (an override of the worker count
 * for this session counts, as it does when a run starts).
 */
export function machineHelp(f: FieldDesc, doc: Pick<SettingsDoc, 'hardware' | 'overrides'> | undefined, values: Record<string, unknown>): string | null {
  const hw = doc?.hardware;
  if (f.key === 'execution.max_workers') return hw?.cpu_count ? `This computer has ${hw.cpu_count} cores.` : null;
  if (f.key === 'execution.node_memory_bytes') return hw?.total_memory_bytes ? `This computer has ${formatBytes(hw.total_memory_bytes)} of memory.` : null;
  if (f.key === 'execution.memory_budget_bytes') {
    const workers = doc?.overrides?.['execution.max_workers']?.value ?? values['execution.max_workers'];
    const share = budgetShare(values[f.key], workers);
    const mem = hw?.total_memory_bytes ? `This computer has ${formatBytes(hw.total_memory_bytes)} of memory.` : null;
    if (share === null) return mem;
    const n = workers as number;
    const cap = `With ${n} ${n === 1 ? 'analysis' : 'analyses'} at the same time, each analysis node may use at most ${formatBytes(share)}.`;
    return mem ? `${cap} ${mem}` : cap;
  }
  return null;
}

/** A value as it reads in a sentence ("Default: 1 h", "64 MiB", "No limit"). */
export function formatValue(f: FieldDesc, v: unknown): string {
  if (v === null || v === undefined) return f.null_label ?? 'none';
  const units = unitsFor(f.type);
  if (units && typeof v === 'number') {
    const u = bestUnit(v, units);
    return `${group(toUnit(v, u))} ${u.id}`;
  }
  switch (f.type) {
    case 'bool':
      return v ? 'On' : 'Off';
    case 'enum':
      return f.options.find((o) => same(o.value, v))?.label ?? String(v);
    case 'int':
    case 'float':
      return typeof v === 'number' ? group(v) + (f.unit ? ` ${f.unit}` : '') : String(v);
    case 'path_list':
    case 'string_list':
    case 'project_list':
      return Array.isArray(v) ? (v.length ? v.join(', ') : 'none') : String(v);
    case 'unit_map': {
      const n = v && typeof v === 'object' ? Object.keys(v).length : 0;
      return n ? `${n} custom` : 'SI';
    }
    case 'secret':
      return (v as { set?: boolean }).set ? 'saved' : 'none';
    default:
      return typeof v === 'string' ? (v === '' ? '(empty)' : v) : JSON.stringify(v);
  }
}

// ---------------------------------------------------------------------------------------------
// client-side checks (the service repeats them; these only give earlier feedback)
// ---------------------------------------------------------------------------------------------
function rangeText(f: FieldDesc): string {
  const lo = f.minimum ?? f.exclusive_minimum;
  const hi = f.maximum ?? f.exclusive_maximum;
  const fmt = (n: number) => formatValue({ ...f, nullable: false }, n);
  if (lo != null && hi != null) return f.exclusive_minimum != null ? `above ${fmt(lo)} and at most ${fmt(hi)}` : `from ${fmt(lo)} to ${fmt(hi)}`;
  if (lo != null) return f.exclusive_minimum != null ? `above ${fmt(lo)}` : `at least ${fmt(lo)}`;
  if (hi != null) return `at most ${fmt(hi)}`;
  return '';
}

/** Why `v` cannot be saved for `f`, or `null`. */
export function checkValue(f: FieldDesc, v: unknown): string | null {
  if (v === null || v === undefined) return f.nullable ? null : `${f.label} cannot be empty.`;
  switch (f.type) {
    case 'int':
    case 'bytes':
    case 'float':
    case 'duration': {
      if (typeof v !== 'number' || !Number.isFinite(v)) return 'Must be a number.';
      if ((f.type === 'int' || f.type === 'bytes') && !Number.isInteger(v)) return 'Must be a whole number.';
      const bad =
        (f.minimum != null && v < f.minimum) ||
        (f.maximum != null && v > f.maximum) ||
        (f.exclusive_minimum != null && v <= f.exclusive_minimum) ||
        (f.exclusive_maximum != null && v >= f.exclusive_maximum);
      return bad ? `Must be ${rangeText(f)}.` : null;
    }
    case 'bool':
      return typeof v === 'boolean' ? null : 'Must be on or off.';
    case 'enum':
      return f.options.some((o) => same(o.value, v)) ? null : 'Choose one of the options.';
    case 'path':
      return typeof v === 'string' && !isAbsolutePath(v) ? 'Must be an absolute path.' : null;
    case 'path_list':
    case 'string_list':
    case 'project_list': {
      if (!Array.isArray(v)) return 'Must be a list.';
      if (f.max_items != null && v.length > f.max_items) return `At most ${f.max_items} entries.`;
      if (v.some((x) => typeof x !== 'string' || !x.trim())) return 'Remove the empty entries.';
      if (f.type === 'path_list' && v.some((x) => !isAbsolutePath(x as string))) return 'Every folder must be an absolute path.';
      return null;
    }
    case 'string':
      return typeof v === 'string' ? (f.max_length != null && v.length > f.max_length ? `At most ${f.max_length} characters.` : null) : 'Must be text.';
    default:
      return null;
  }
}

export const isAbsolutePath = (p: string): boolean => p.startsWith('/') || /^[A-Za-z]:[\\/]/.test(p) || p.startsWith('\\\\') || p.startsWith('~');

// ---------------------------------------------------------------------------------------------
// visibility and search
// ---------------------------------------------------------------------------------------------
/** `visible_if` such as `agent.tier>=execute` (option order), `key==value` or `key!=value`. */
export function isVisible(f: FieldDesc, values: Record<string, unknown>, fieldsByKey: ReadonlyMap<string, FieldDesc>): boolean {
  const cond = f.visible_if;
  if (!cond) return true;
  const m = /^([\w.]+)\s*(>=|<=|==|!=)\s*(.+)$/.exec(cond);
  if (!m) return true;
  const [, key, op, want] = m as unknown as [string, string, string, string];
  const v = values[key];
  if (op === '==') return String(v) === want;
  if (op === '!=') return String(v) !== want;
  const ref = fieldsByKey.get(key);
  const order = key.endsWith('.tier') ? Object.keys(TIER_RANK) : (ref?.options.map((o) => String(o.value)) ?? []);
  const a = order.indexOf(String(v));
  const b = order.indexOf(want);
  if (a < 0 || b < 0) return true;
  return op === '>=' ? a >= b : a <= b;
}

/** Whether a field matches every word of a search. */
export function matchesSearch(f: FieldDesc, sectionTitle: string, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = [f.label, f.help, f.key, sectionTitle, f.null_label ?? '', ...f.options.map((o) => `${o.label} ${o.description}`)].join(' ').toLowerCase();
  return words.every((w) => hay.includes(w));
}

// ---------------------------------------------------------------------------------------------
// loosening (mirror of aeroforge.service.settings_schema.loosens; the service decides)
// ---------------------------------------------------------------------------------------------
export const TIER_RANK: Readonly<Record<string, number>> = { read: 0, propose: 1, report: 2, execute: 3, agent: 4 };

/** Whether changing `key` from `old` to `next` would give AI agents more room. */
export function loosens(key: string, old: unknown, next: unknown): boolean {
  if (key === 'agent.tier' || key === 'assistant.tier') return (TIER_RANK[String(next)] ?? 0) > (TIER_RANK[String(old)] ?? 0);
  if (key === 'agent.run_allowlist' || key === 'agent.import_roots') {
    const before = new Set(Array.isArray(old) ? old : []);
    return (Array.isArray(next) ? next : []).some((x) => !before.has(x));
  }
  if (key === 'agent.projects') {
    if (old === null || old === undefined) return false;
    if (next === null || next === undefined) return true;
    const before = new Set(Array.isArray(old) ? old : []);
    return (Array.isArray(next) ? next : []).some((x) => !before.has(x));
  }
  if (old === null || old === undefined) return false;
  if (next === null || next === undefined) return true;
  const a = Number(old);
  const b = Number(next);
  if (Number.isNaN(a) || Number.isNaN(b)) return !same(old, next);
  return b > a;
}

export interface Loosening {
  field: string;
  label: string;
  old: unknown;
  new: unknown;
  consequence?: string;
}

/** The unsaved edits that raise an AI agent limit (shown before saving; the service decides). */
export function previewLoosening(fields: readonly FieldDesc[], drafts: Drafts): Loosening[] {
  return fields
    .filter((f) => f.guard === 'agent_limit' && f.key in drafts)
    .filter((f) => loosens(f.key, drafts[f.key]!.base, drafts[f.key]!.value))
    .map((f) => ({ field: f.key, label: f.label, old: drafts[f.key]!.base, new: drafts[f.key]!.value }));
}

// ---------------------------------------------------------------------------------------------
// unsaved edits, with the value each one was based on (per-key compare-and-swap)
// ---------------------------------------------------------------------------------------------
/** key → the edited value and the stored value it was edited from (sent as `expected`). */
export type Drafts = Record<string, { value: unknown; base: unknown }>;

/** Record an edit of `key`; editing back to the stored value drops the draft. */
export function editDraft(drafts: Drafts, key: string, value: unknown, stored: unknown): Drafts {
  const base = key in drafts ? drafts[key]!.base : stored;
  const next = { ...drafts };
  if (same(value, base) && same(base, stored)) delete next[key];
  else next[key] = { value, base };
  return next;
}

export function dropDrafts(drafts: Drafts, keys: Iterable<string>): Drafts {
  const next = { ...drafts };
  for (const k of keys) delete next[k];
  return next;
}

/** Edited keys whose stored value changed since the edit began (in another window). */
export function conflicts(drafts: Drafts, values: Record<string, unknown>, fields: ReadonlyMap<string, FieldDesc>): string[] {
  return Object.keys(drafts).filter((k) => fields.get(k)?.type !== 'secret' && !same(drafts[k]!.base, values[k]));
}

/** Keep mine: base the edit on the new stored value. Use the new value: drop the edit. */
export function resolveConflict(drafts: Drafts, key: string, choice: 'mine' | 'theirs', current: unknown): Drafts {
  if (!(key in drafts)) return drafts;
  if (choice === 'theirs') return dropDrafts(drafts, [key]);
  return { ...drafts, [key]: { value: drafts[key]!.value, base: current } };
}

/** The `PUT /api/settings` body for the edits of `keys`: one batch, with `expected`. */
export function buildRequest(keys: readonly string[], drafts: Drafts, fields: ReadonlyMap<string, FieldDesc>, confirm = false): SettingsUpdate {
  const changes: Record<string, unknown> = {};
  const expected: Record<string, unknown> = {};
  for (const k of keys) {
    const d = drafts[k];
    if (!d) continue;
    changes[k] = d.value;
    if (fields.get(k)?.type !== 'secret') expected[k] = d.base;
  }
  return { changes, expected, ...(confirm ? { confirm_loosen: true } : {}) };
}

// ---------------------------------------------------------------------------------------------
// the outcome of a save
// ---------------------------------------------------------------------------------------------
export interface ConflictItem {
  field: string;
  label?: string;
  expected?: unknown;
  current?: unknown;
}
export type SaveOutcome =
  | { kind: 'saved'; doc: SettingsDoc }
  | { kind: 'confirm'; items: Loosening[]; message: string }
  | { kind: 'conflict'; items: ConflictItem[]; message: string }
  | { kind: 'invalid'; errors: Record<string, string>; message: string }
  | { kind: 'error'; message: string };

interface ErrorLike {
  status: number;
  message: string;
  body: unknown;
}
const isErrorLike = (e: unknown): e is ErrorLike => !!e && typeof e === 'object' && 'status' in e && 'body' in e;

/** Field messages of an error body: `details.fields` (service) or FastAPI's `detail` list. */
export function fieldErrorsOf(body: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  const b = body as { error?: { details?: { fields?: { field?: string; message?: string }[] } }; detail?: unknown } | null;
  for (const f of b?.error?.details?.fields ?? []) if (f.field && f.message) out[f.field] = out[f.field] ? `${out[f.field]} ${f.message}` : f.message;
  if (Array.isArray(b?.detail))
    for (const d of b.detail as { loc?: unknown[]; msg?: string }[]) {
      const loc = (d.loc ?? []).map(String);
      // ["body", "changes", "<key>"] names the setting; anything else is a request problem
      const key = loc[0] === 'body' && loc[1] === 'changes' && loc[2] ? loc[2] : '';
      out[key] = d.msg ?? 'invalid value';
    }
  return out;
}

/** Send one batch and say what happened; `put` is `api.putSettings` (throws `ApiError`). */
export async function saveSettings(put: (body: SettingsUpdate) => Promise<SettingsDoc>, body: SettingsUpdate): Promise<SaveOutcome> {
  try {
    return { kind: 'saved', doc: await put(body) };
  } catch (e) {
    if (!isErrorLike(e)) return { kind: 'error', message: e instanceof Error ? e.message : String(e) };
    const err = (e.body as { error?: { code?: string; details?: { fields?: unknown[] } } } | null)?.error;
    const items = (err?.details?.fields ?? []) as Record<string, unknown>[];
    if (e.status === 409 && err?.code === 'confirmation_required')
      return { kind: 'confirm', message: e.message, items: items.map((x) => ({ field: String(x.field), label: String(x.label ?? x.field), old: x.old, new: x.new, consequence: x.consequence as string | undefined })) };
    if (e.status === 409 && err?.code === 'settings_conflict')
      return { kind: 'conflict', message: e.message, items: items.map((x) => ({ field: String(x.field), label: x.label as string | undefined, expected: x.expected, current: x.current })) };
    if (e.status === 422) return { kind: 'invalid', message: e.message, errors: fieldErrorsOf(e.body) };
    return { kind: 'error', message: e.message };
  }
}

// ---------------------------------------------------------------------------------------------
// problems of the stored settings (an invalid section) and overrides
// ---------------------------------------------------------------------------------------------
/** Stored-settings problems that concern `keys` (by their config section), or the whole file. */
export function problemsFor(doc: SettingsDoc, keys: readonly string[]): Problem[] {
  const secs = new Set(keys.map(configSectionOf));
  return doc.errors.filter((p) => p.section === 'file' || secs.has(p.section));
}

/** key → message, for the registry fields named by the stored-settings problems. */
export function storedFieldErrors(doc: SettingsDoc): Record<string, string> {
  const out: Record<string, string> = {};
  for (const p of doc.errors) for (const f of p.fields) out[f.field] = f.message;
  return out;
}

/** The apply badge text, or `null` for settings that apply at once. */
export function applyLabel(f: FieldDesc): string | null {
  if (f.restart_required || f.apply === 'restart') return 'After a restart';
  if (f.apply === 'next_chat') return 'New chats';
  if (f.apply === 'mcp_reconnect') return 'When clients reconnect';
  return null;
}

// ---------------------------------------------------------------------------------------------
// display units (the `ui.display_units` map: SI unit → display unit)
// ---------------------------------------------------------------------------------------------
/** Quantities offered in Settings → Appearance → Units, in table order. */
export const UNIT_QUANTITIES: readonly (readonly [si: string, label: string])[] = [
  ['m', 'Length'],
  ['m^2', 'Area'],
  ['m^3', 'Volume'],
  ['kg', 'Mass'],
  ['s', 'Time'],
  ['rad', 'Angle'],
  ['m/s', 'Speed'],
  ['m/s^2', 'Acceleration'],
  ['rad/s', 'Angular rate'],
  ['N', 'Force'],
  ['Pa', 'Pressure'],
  ['J', 'Energy'],
  ['W', 'Power'],
  ['kg/m^3', 'Density'],
  ['kg*m^2', 'Moment of inertia'],
  ['J/kg', 'Specific energy'],
  ['kg/s', 'Mass flow'],
  ['kg/(N*s)', 'Thrust-specific fuel consumption'],
  ['kg/J', 'Power-specific fuel consumption'],
  ['N/m', 'Stiffness'],
  ['1', 'Ratio'],
];

/** Display units of the imperial preset (anything not listed is shown in SI). */
export const IMPERIAL_UNITS: Readonly<Record<string, string>> = {
  m: 'ft',
  'm^2': 'ft^2',
  'm^3': 'gal',
  kg: 'lb',
  rad: 'deg',
  'm/s': 'kt',
  'm/s^2': 'ft/s^2',
  'rad/s': 'deg/s',
  N: 'lbf',
  Pa: 'psf',
  W: 'hp',
  'kg/m^3': 'lb/gal',
  'kg*m^2': 'slug*ft^2',
  'kg/s': 'lb/h',
  'kg/(N*s)': 'lb/(lbf*h)',
  'kg/J': 'lb/(hp*h)',
  'N/m': 'lbf/ft',
};

/** Drop entries that equal their SI unit (the stored map lists only the changes). */
/**
 * The display-unit map without SI entries and without anything the unit menus do not offer:
 * a string, an array, a unit of another quantity or an unknown symbol (from an old or
 * hand-edited local cache) is dropped rather than sent to the service.
 */
export function normalizeUnits(units: unknown): Record<string, string> {
  if (!units || typeof units !== 'object' || Array.isArray(units)) return {};
  return Object.fromEntries(
    Object.entries(units as Record<string, unknown>).filter(
      (e): e is [string, string] => typeof e[1] === 'string' && e[0] !== e[1] && displayUnitsFor(e[0]).includes(e[1]),
    ),
  );
}

// ---------------------------------------------------------------------------------------------
// UI preferences kept by the service (theme and display units), with a local cache
// ---------------------------------------------------------------------------------------------
export interface UiPrefs {
  theme: 'system' | 'light' | 'dark';
  units: Record<string, string>;
}
export const UI_DEFAULTS: UiPrefs = { theme: 'system', units: {} };

export const isDefaultUi = (p: UiPrefs): boolean => p.theme === UI_DEFAULTS.theme && Object.keys(normalizeUnits(p.units)).length === 0;

/** The UI preferences in a settings document, or `null` if the `ui` section cannot be used. */
export function uiPrefsOf(doc: SettingsDoc): UiPrefs | null {
  if (doc.errors.some((e) => e.section === 'ui' || e.section === 'file')) return null;
  const theme = doc.values['ui.theme'];
  const units = doc.values['ui.display_units'];
  if (theme !== 'system' && theme !== 'light' && theme !== 'dark') return null;
  if (!units || typeof units !== 'object' || Array.isArray(units)) return null;
  return { theme, units: { ...(units as Record<string, string>) } };
}

/**
 * What to do with the preferences of this browser origin when the service's arrive:
 *  - the first time this origin syncs, and the service still has the defaults while this
 *    browser has its own: copy them up (one time);
 *  - otherwise the service is authoritative: take its values.
 */
export function decideUiSync(firstRun: boolean, server: UiPrefs, local: UiPrefs): { action: 'push'; prefs: UiPrefs } | { action: 'pull'; prefs: UiPrefs } {
  if (firstRun && isDefaultUi(server) && !isDefaultUi(local)) return { action: 'push', prefs: { theme: local.theme, units: normalizeUnits(local.units) } };
  return { action: 'pull', prefs: server };
}

/** The changes that bring the service's preferences to `local` (empty if they agree). */
export function uiChanges(server: UiPrefs, local: UiPrefs): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (server.theme !== local.theme) out['ui.theme'] = local.theme;
  if (!same(normalizeUnits(server.units), normalizeUnits(local.units))) out['ui.display_units'] = normalizeUnits(local.units);
  return out;
}

// ---------------------------------------------------------------------------------------------
// connecting an MCP client
// ---------------------------------------------------------------------------------------------
export interface McpClient {
  command: string;
  args: readonly string[];
  available: boolean;
}

/**
 * The `mcpServers` entry an MCP client needs to start this installation's server (Claude
 * Desktop, Claude Code and other stdio clients read this shape). Paths and a command only: the
 * server needs no key or token.
 */
export function mcpClientSnippet(cfg: Pick<McpClient, 'command' | 'args'>): string {
  return JSON.stringify({ mcpServers: { aeroforge: { command: cfg.command, args: [...cfg.args] } } }, null, 2);
}

// --- components (read-only: installing, updating and removing stays in Updates & Data) ----------
/** One installed component, as `GET /api/components` lists it. */
export interface InstalledComponent {
  id: string;
  version: string;
  revision: number;
  origin: string;
  kind: string;
  /** A user-provided tool (`origin` "external"): the program registered, and its version. */
  path?: string;
  detected_version?: string | null;
}

/** `GET /api/components` (untyped in the API contract), keeping only well-formed entries. */
export function componentsOf(body: unknown): InstalledComponent[] {
  const list = (body as { installed?: unknown } | null)?.installed;
  if (!Array.isArray(list)) return [];
  return list.filter(
    (c): c is InstalledComponent => !!c && typeof c === 'object' && typeof (c as InstalledComponent).id === 'string' && typeof (c as InstalledComponent).version === 'string' && typeof (c as InstalledComponent).origin === 'string',
  );
}

/** The user-provided tools among the installed components. */
export const externalTools = (list: readonly InstalledComponent[]): InstalledComponent[] => list.filter((c) => c.origin === 'external' && typeof c.path === 'string');

/** A solver's status line in About: "6.99 · available", or why it is not. */
export function solverLine(s: { available: boolean; version?: string | null; reason?: string }): string {
  if (s.available) return s.version ? `${s.version} · available` : 'available';
  return s.reason ? `not available: ${s.reason}` : 'not available';
}

/** The service address row in About: where this service answers, and why it is not a setting. */
export function serviceAddress(ctx: { api_port?: number | null; host_app?: string | null } | null | undefined): { value: string; help: string } | null {
  const port = ctx?.api_port;
  if (typeof port !== 'number' || !Number.isInteger(port) || port <= 0 || port > 65535) return null;
  return {
    value: `http://127.0.0.1:${port}`,
    help:
      ctx?.host_app === 'desktop'
        ? 'AeroForge chooses this local port each time it starts: 47610 when it is free, otherwise any free port. Nothing needs to be changed by hand.'
        : 'The local port this service was started on. It only accepts connections from this computer.',
  };
}
