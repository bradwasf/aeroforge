/**
 * Number and quantity formatting for engineering display.
 *
 * Rules: fixed significant digits (default 6), plain notation for 1e-3 ≤ |x| < 1e6, otherwise
 * scientific with an explicit exponent (`1.23457e+07`); `-0` prints as `0`; non-finite values
 * print verbatim (`NaN`, `∞`) so they are never hidden. The unit is always printed.
 */
import { fromSi } from './units';

export function formatNumber(x: number, sig = 6): string {
  if (Number.isNaN(x)) return 'NaN';
  if (!Number.isFinite(x)) return x > 0 ? '∞' : '−∞';
  if (x === 0) return '0';
  const ax = Math.abs(x);
  let s: string;
  if (ax >= 1e-3 && ax < 1e6) {
    s = x.toPrecision(sig);
    if (s.includes('e')) s = Number(s).toString();
    // strip trailing zeros of the fractional part (keep at least one digit before '.')
    if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '');
  } else {
    const [mant = '', exp = '0'] = x.toExponential(sig - 1).split('e');
    const m = mant.includes('.') ? mant.replace(/0+$/, '').replace(/\.$/, '') : mant;
    const e = Number(exp);
    s = `${m}e${e < 0 ? '−' : '+'}${String(Math.abs(e)).padStart(2, '0')}`;
  }
  return s.replace(/^-/, '−');
}

/** Pretty unit text: `m^2` → `m²`, `*` → `·`; `1` (dimensionless) → empty. */
export function prettyUnit(unit: string): string {
  if (unit === '1' || unit === '-' || unit === '') return '';
  const sup: Record<string, string> = { '-': '⁻', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵' };
  return unit
    .replace(/\^(-?\d)/g, (_, e: string) => [...e].map((c) => sup[c] ?? c).join(''))
    .replace(/\*/g, '·')
    .replace(/^deg$/, '°');
}

export interface FormattedQuantity {
  text: string;
  unit: string;
  /** SI rendering, present when the display unit differs from SI. */
  si?: { text: string; unit: string };
}

/** Format an SI value in `displayUnit` (falls back to SI if the unit is unknown). */
export function formatQuantity(valueSi: number, siUnit: string, displayUnit = siUnit, sig = 6): FormattedQuantity {
  let unit = displayUnit;
  let v: number;
  try {
    v = fromSi(valueSi, displayUnit);
  } catch {
    v = valueSi;
    unit = siUnit;
  }
  const out: FormattedQuantity = { text: formatNumber(v, sig), unit: prettyUnit(unit) };
  if (unit !== siUnit) out.si = { text: formatNumber(valueSi, sig), unit: prettyUnit(siUnit) };
  return out;
}

/** Relative change b vs a, or null if undefined (a = 0). */
export function relDelta(a: number, b: number): number | null {
  if (a === 0) return null;
  return (b - a) / Math.abs(a);
}

export function formatPercent(r: number | null, digits = 2): string {
  if (r === null) return '—';
  const s = (r * 100).toFixed(digits);
  return `${r > 0 ? '+' : ''}${s.replace(/^-/, '−')} %`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds)) return '—';
  if (seconds < 1e-3) return `${formatNumber(seconds * 1e6, 3)} µs`;
  if (seconds < 1) return `${formatNumber(seconds * 1e3, 3)} ms`;
  if (seconds < 120) return `${formatNumber(seconds, 3)} s`;
  return `${formatNumber(seconds / 60, 3)} min`;
}

export function shortHash(h: string | null | undefined, n = 10): string {
  if (!h) return '—';
  return h.replace(/^sha256:/, '').slice(0, n);
}

/**
 * Solver version for display. An external executable's identity carries its sha256 digest
 * (`3.52+sha256:<64 hex>`, service/plugins.py `solver_identity_version`); the digest is trimmed to
 * 12 hex digits, as the report's `display_solver_version` does. Other versions are unchanged.
 */
export function displaySolverVersion(version: string): string {
  const i = version.indexOf('+sha256:');
  if (i < 0) return version;
  const digest = version.slice(i + 8);
  return digest.length > 12 ? `${version.slice(0, i)}+sha256:${digest.slice(0, 12)}…` : version;
}

/**
 * Plain ASCII number text for editable inputs (round-trips through the parser): up to `sig`
 * significant digits, ASCII minus, exponent form as JavaScript prints it.
 */
export function editableNumber(x: number, sig = 10): string {
  if (!Number.isFinite(x)) return String(x);
  return String(Number(x.toPrecision(sig)));
}

/**
 * Project-list revision count. The service may report `null` (count unknown, e.g. a project it
 * could not fully open); that is shown as "—", never as a made-up "0 rev" (verify/web D10).
 */
export function revisionCountLabel(n: number | null | undefined): string {
  return typeof n === 'number' && Number.isFinite(n) ? `${n} rev` : '—';
}
