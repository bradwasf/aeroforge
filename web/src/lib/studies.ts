/**
 * Pure helpers of the Studies panel (Monte Carlo experiments and optimisations).
 *
 * The panel only shows what the service returns (docs/modules/mc-optimisation.md): it never
 * decides whether a run converged or a KKT check passed. Run statuses and KKT verdicts are shown
 * as the strings the service sends, and every KKT field is listed unrounded under its own key,
 * including ones this client does not know, so a service that adds a status or a field is shown
 * faithfully.
 */
import type { RunInfo } from '../api/types';
import { formatNumber } from './format';

export type StudyKind = 'experiment' | 'optimisation';

/** Job `kind` and `params` key of each study kind (aeroforge.service.experiments / optimisations). */
export const STUDY_JOB_KIND: Record<StudyKind, string> = { experiment: 'experiment', optimisation: 'optimisation' };

/** Query-cache prefix of a project's studies of one kind (see state/events.ts invalidations). */
export const studiesKey = (kind: StudyKind, project: string) => `${kind === 'experiment' ? 'experiments' : 'optimisations'}:${project}`;

/**
 * Progress of a study job as reported in `RunInfo.progress`: experiments report
 * `{done, total}` (cases), optimisations `{evaluations, max}` (graph evaluations, `max` being
 * the definition's `max_evaluations`, an upper limit rather than a planned count).
 */
export function jobProgress(job: Pick<RunInfo, 'kind' | 'progress'>): { done: number; total: number | null; unit: string } | null {
  const p = job.progress ?? {};
  const n = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  if (job.kind === 'optimisation') {
    const done = n(p.evaluations);
    return done === null ? null : { done, total: n(p.max), unit: 'evaluations' };
  }
  const done = n(p.done);
  return done === null ? null : { done, total: n(p.total), unit: 'cases' };
}

/** The newest running job of this study among the project's jobs, if any. */
export function runningJobOf(runs: readonly RunInfo[] | undefined, kind: StudyKind, id: string): RunInfo | null {
  const mine = (runs ?? []).filter((r) => r.kind === STUDY_JOB_KIND[kind] && r.state === 'running' && r.params[kind] === id);
  return mine.sort((a, b) => a.created.localeCompare(b.created)).at(-1) ?? null;
}

/**
 * Quantile levels typed by the user ("0.05, 0.5 0.95"). Returns the levels or a message; the
 * service checks them again (levels in (0, 1), at most 50).
 */
export function parseQuantileLevels(text: string): { levels: number[] } | { error: string } {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  if (parts.length === 0) return { error: 'enter at least one quantile level' };
  const levels: number[] = [];
  for (const s of parts) {
    const v = Number(s);
    if (!Number.isFinite(v) || !(v > 0 && v < 1)) return { error: `quantile level ${JSON.stringify(s)} must be a number in (0, 1)` };
    levels.push(v);
  }
  if (levels.length > 50) return { error: 'at most 50 quantile levels' };
  return { levels };
}

/** A confidence level typed by the user, in (0, 1). */
export function parseConfidence(text: string): { value: number } | { error: string } {
  const v = Number(text.trim());
  if (text.trim() === '' || !Number.isFinite(v) || !(v > 0 && v < 1)) return { error: 'confidence must be a number in (0, 1)' };
  return { value: v };
}

/** Interval as returned by the service (mc_stats `t_interval` / `quantile_interval`). */
export interface StatInterval {
  method?: string | null;
  confidence?: number;
  lower?: number | null;
  upper?: number | null;
  coverage?: number | null;
  unbounded?: 'lower' | 'upper';
  reason?: string;
  [k: string]: unknown;
}

/**
 * Text of an interval: `[lo, hi]`, a one-sided one with the missing side at ±∞ (the service
 * names it in `unbounded`), or null when the service gave no interval (its `reason` says why).
 */
export function intervalText(iv: StatInterval | null | undefined, fmt: (v: number) => string = (v) => formatNumber(v)): string | null {
  if (!iv) return null;
  const lo = typeof iv.lower === 'number' ? fmt(iv.lower) : null;
  const hi = typeof iv.upper === 'number' ? fmt(iv.upper) : null;
  if (lo === null && hi === null) return null;
  return `${lo === null ? '(−∞' : `[${lo}`}, ${hi === null ? '+∞)' : `${hi}]`}`;
}

/** Number of cases of a results table by row status (`ok`, `invalid`, `incomplete`, `cancelled`, …). */
export function caseStatusCounts(rows: readonly { status?: unknown }[] | undefined): [string, number][] {
  const counts = new Map<string, number>();
  for (const r of rows ?? []) {
    const s = typeof r.status === 'string' ? r.status : 'unknown';
    counts.set(s, (counts.get(s) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

/** KKT fields in display order: the verdict first, then the evidence; any other field after them. */
const KKT_ORDER = [
  'status',
  'reason',
  'feasible',
  'relative_residual',
  'tolerance',
  'stationarity_residual',
  'residual_scale',
  'active_constraints',
  'active_bounds',
  'multipliers',
  'bound_multipliers',
  'gradient_objective_si',
  'method',
];

/**
 * A JSON value exactly as the service returned it: numbers in JavaScript's shortest round-trip
 * form (every digit the service sent, no rounding), `true`/`false`, `null`, strings verbatim,
 * arrays and objects as JSON. Only a missing value (`undefined`) shows as "—".
 */
export function rawText(v: unknown): string {
  if (v === undefined) return '—';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean' || v === null) return String(v);
  return JSON.stringify(v);
}

/** Every field of a KKT result as [key, raw text], in a stable order, unknown fields included. */
export function kktEntries(kkt: Record<string, unknown> | null | undefined): [string, string][] {
  if (!kkt) return [];
  const keys = Object.keys(kkt);
  const known = KKT_ORDER.filter((k) => keys.includes(k));
  const rest = keys.filter((k) => !KKT_ORDER.includes(k)).sort();
  return [...known, ...rest].map((k) => [k, rawText(kkt[k])]);
}

/**
 * Identity of a stored experiment result (FNV-1a 32-bit over its canonical JSON): equal for the
 * same run refetched, different once another run has written new rows. Statistics recomputed
 * at another confidence are shown only while the result they were computed from is shown.
 */
export function resultFingerprint(res: unknown): string {
  const text = JSON.stringify(res) ?? '';
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return `${text.length}:${h.toString(16)}`;
}

/** Starter definitions for the editor (field names from docs/api.md; the service validates). */
export const DEFINITION_TEMPLATES: Record<StudyKind, Record<string, unknown>> = {
  experiment: {
    name: 'Monte Carlo study',
    mode: 'random',
    seed: 0,
    samples: 200,
    scheme: 'iid',
    parameters: [{ path: '/geometry/wings/main_wing/sections/0/chord', distribution: { kind: 'normal', std: '0.02 m' } }],
    outputs: ['aero.reference_area'],
    statistics: { confidence: 0.95, quantiles: [0.05, 0.5, 0.95] },
  },
  optimisation: {
    name: 'Optimisation study',
    design_variables: [{ path: '/geometry/wings/main_wing/sections/0/chord', lower: '1.0 m', upper: '2.0 m' }],
    objective: { output: 'aero.reference_area', sense: 'minimize' },
    constraints: [],
    driver: { method: 'SLSQP', maxiter: 100 },
    max_evaluations: 1000,
    kkt_check: true,
  },
};

/**
 * Parse the definition editor's text. Only JSON syntax and "an object" are checked here; the
 * service validates the definition itself and its errors are shown with their locations.
 */
export function parseDefinition(text: string): { definition: Record<string, unknown> } | { error: string } {
  let v: unknown;
  try {
    v = JSON.parse(text);
  } catch (e) {
    return { error: `not valid JSON: ${e instanceof Error ? e.message : String(e)}` };
  }
  if (!v || typeof v !== 'object' || Array.isArray(v)) return { error: 'the definition must be a JSON object' };
  return { definition: v as Record<string, unknown> };
}
