/**
 * Display-side unit table and quantity parsing.
 *
 * The backend (`aeroforge.model.units`) is authoritative: every edit is sent to the API as the
 * text the user typed (e.g. `"36 ft"`) and the server converts and validates it. This module
 * exists so the UI can
 *   1. show an immediate SI preview while typing, and
 *   2. convert SI values returned by the API into the user's display unit.
 *
 * Factors are written with the *same floating-point expressions* as
 * `python/aeroforge/model/units.py` (NIST SP 811 exact definitions), so they are bit-identical;
 * `tests/unit/units-parity.test.ts` loads the Python table and asserts exact equality for every
 * symbol, and fails if either side gains a unit the other lacks.
 */

/** Exponents of (m, kg, s, K, A, rad). Plane angle is its own base dimension (as in the backend). */
export type Dimension = readonly [number, number, number, number, number, number];

const d = (m = 0, kg = 0, s = 0, K = 0, A = 0, rad = 0): Dimension => [m, kg, s, K, A, rad];

export const DIMENSIONLESS = d();
const LENGTH = d(1);
const AREA = d(2);
const VOLUME = d(3);
const MASS = d(0, 1);
const TIME = d(0, 0, 1);
const TEMPERATURE = d(0, 0, 0, 1);
const ANGLE = d(0, 0, 0, 0, 0, 1);
const SPEED = d(1, 0, -1);
const ACCEL = d(1, 0, -2);
const FORCE = d(1, 1, -2);
const PRESSURE = d(-1, 1, -2);
const ENERGY = d(2, 1, -2);
const POWER = d(2, 1, -3);
const DENSITY = d(-3, 1);
const INERTIA = d(2, 1);
const ANGULAR_RATE = d(0, 0, -1, 0, 0, 1);
const SPECIFIC_ENERGY = d(2, 0, -2);
const TSFC = d(-1, 0, 1);
const BSFC = d(-2, 0, 2);
const VOLTAGE = d(2, 1, -3, 0, -1);
const CHARGE = d(0, 0, 1, 0, 1);
const CURRENT = d(0, 0, 0, 0, 1);
const FREQUENCY = d(0, 0, -1);
const MASS_FLOW = d(0, 1, -1);
const STIFFNESS = d(0, 1, -2);
const DAMPING = d(0, 1, -1);

// --- exact factors (expression forms identical to units.py / aeroforge-core units.rs) ---
const FT = 0.3048;
const INCH = 0.0254;
const NMI = 1852.0;
const MILE = 1609.344;
const KNOT = 1852.0 / 3600.0;
const FPM = 0.3048 / 60.0;
const LBM = 0.45359237;
const LBF = 0.45359237 * 9.80665;
const SLUG = LBF / FT;
const SLUG_FT2 = SLUG * FT * FT;
const FT2 = FT * FT;
const PSF = LBF / FT2;
const PSI = LBF / (INCH * INCH);
const HP = 550.0 * FT * LBF;
const DEG = Math.PI / 180.0;
const HOUR = 3600.0;
const RANKINE = 5.0 / 9.0;
const US_GALLON = 231.0 * INCH * INCH * INCH;

export interface UnitDef {
  readonly symbol: string;
  /** value_SI = value * factor */
  readonly factor: number;
  readonly dim: Dimension;
}

const TABLE: ReadonlyArray<readonly [string, number, Dimension]> = [
  ['1', 1.0, DIMENSIONLESS],
  ['-', 1.0, DIMENSIONLESS],
  ['%', 0.01, DIMENSIONLESS],
  ['m', 1.0, LENGTH],
  ['mm', 1e-3, LENGTH],
  ['cm', 1e-2, LENGTH],
  ['km', 1e3, LENGTH],
  ['ft', FT, LENGTH],
  ['in', INCH, LENGTH],
  ['nmi', NMI, LENGTH],
  ['mi', MILE, LENGTH],
  ['m^2', 1.0, AREA],
  ['cm^2', 1e-4, AREA],
  ['mm^2', 1e-6, AREA],
  ['ft^2', FT2, AREA],
  ['in^2', INCH * INCH, AREA],
  ['m^3', 1.0, VOLUME],
  ['L', 1e-3, VOLUME],
  ['gal', US_GALLON, VOLUME],
  ['kg', 1.0, MASS],
  ['g', 1e-3, MASS],
  ['t', 1e3, MASS],
  ['lb', LBM, MASS],
  ['slug', SLUG, MASS],
  ['s', 1.0, TIME],
  ['min', 60.0, TIME],
  ['h', HOUR, TIME],
  ['K', 1.0, TEMPERATURE],
  ['delta_degC', 1.0, TEMPERATURE],
  ['delta_degR', RANKINE, TEMPERATURE],
  ['delta_degF', RANKINE, TEMPERATURE],
  ['rad', 1.0, ANGLE],
  ['deg', DEG, ANGLE],
  ['m/s', 1.0, SPEED],
  ['km/h', 1e3 / HOUR, SPEED],
  ['kt', KNOT, SPEED],
  ['ft/s', FT, SPEED],
  ['ft/min', FPM, SPEED],
  ['mph', MILE / HOUR, SPEED],
  ['m/s^2', 1.0, ACCEL],
  ['ft/s^2', FT, ACCEL],
  ['N', 1.0, FORCE],
  ['kN', 1e3, FORCE],
  ['lbf', LBF, FORCE],
  ['Pa', 1.0, PRESSURE],
  ['hPa', 1e2, PRESSURE],
  ['kPa', 1e3, PRESSURE],
  ['MPa', 1e6, PRESSURE],
  ['GPa', 1e9, PRESSURE],
  ['psf', PSF, PRESSURE],
  ['psi', PSI, PRESSURE],
  ['J', 1.0, ENERGY],
  ['kJ', 1e3, ENERGY],
  ['MJ', 1e6, ENERGY],
  ['Wh', HOUR, ENERGY],
  ['kWh', 1e3 * HOUR, ENERGY],
  ['W', 1.0, POWER],
  ['kW', 1e3, POWER],
  ['hp', HP, POWER],
  ['kg/m^3', 1.0, DENSITY],
  ['kg/L', 1e3, DENSITY],
  ['lb/gal', LBM / US_GALLON, DENSITY],
  ['kg*m^2', 1.0, INERTIA],
  ['slug*ft^2', SLUG_FT2, INERTIA],
  ['rad/s', 1.0, ANGULAR_RATE],
  ['deg/s', DEG, ANGULAR_RATE],
  ['rpm', (2.0 * Math.PI) / 60.0, ANGULAR_RATE],
  ['J/kg', 1.0, SPECIFIC_ENERGY],
  ['Wh/kg', HOUR, SPECIFIC_ENERGY],
  ['MJ/kg', 1e6, SPECIFIC_ENERGY],
  ['kg/(N*s)', 1.0, TSFC],
  ['lb/(lbf*h)', LBM / (LBF * HOUR), TSFC],
  ['kg/J', 1.0, BSFC],
  ['lb/(hp*h)', LBM / (HP * HOUR), BSFC],
  ['g/kWh', 1e-3 / (1e3 * HOUR), BSFC],
  ['V', 1.0, VOLTAGE],
  ['A', 1.0, CURRENT],
  ['C', 1.0, CHARGE],
  ['Ah', HOUR, CHARGE],
  ['1/s', 1.0, FREQUENCY],
  ['Hz', 1.0, FREQUENCY],
  ['N/m', 1.0, STIFFNESS],
  ['kN/m', 1e3, STIFFNESS],
  ['lbf/ft', LBF / FT, STIFFNESS],
  ['lbf/in', LBF / INCH, STIFFNESS],
  ['N*s/m', 1.0, DAMPING],
  ['lbf*s/ft', LBF / FT, DAMPING],
  ['kg/s', 1.0, MASS_FLOW],
  ['kg/h', 1.0 / HOUR, MASS_FLOW],
  ['lb/h', LBM / HOUR, MASS_FLOW],
];

const ALIASES: Readonly<Record<string, string>> = {
  lbm: 'lb',
  degree: 'deg',
  degrees: 'deg',
  '°': 'deg',
  kts: 'kt',
  knot: 'kt',
  knots: 'kt',
  fpm: 'ft/min',
  sec: 's',
  hr: 'h',
  ft2: 'ft^2',
  m2: 'm^2',
  m3: 'm^3',
  'sq ft': 'ft^2',
  kmh: 'km/h',
  kph: 'km/h',
  mps: 'm/s',
  'kg m^2': 'kg*m^2',
  'slug ft^2': 'slug*ft^2',
  'US gal': 'gal',
};

/** All accepted unit symbols including aliases (same set as the backend's `UNITS`). */
export const UNITS: ReadonlyMap<string, UnitDef> = (() => {
  const m = new Map<string, UnitDef>();
  for (const [symbol, factor, dim] of TABLE) m.set(symbol, { symbol, factor, dim });
  for (const [alias, target] of Object.entries(ALIASES)) {
    const u = m.get(target);
    if (!u) throw new Error(`alias ${alias} -> unknown ${target}`);
    m.set(alias, { symbol: alias, factor: u.factor, dim: u.dim });
  }
  return m;
})();

const AFFINE = new Set(['degC', 'degF', '°C', '°F', 'C_abs', 'F']);

export const sameDim = (a: Dimension, b: Dimension): boolean => a.every((e, i) => e === b[i]);

/**
 * SI symbols as the backend writes them in schema metadata (`"unit"`) → dimension.
 * The schema uses the canonical symbols of `units._DIM_NAMES`.
 */
const SI_SYMBOL_DIM: ReadonlyMap<string, Dimension> = new Map<string, Dimension>([
  ['1', DIMENSIONLESS],
  ['m', LENGTH],
  ['m^2', AREA],
  ['m^3', VOLUME],
  ['kg', MASS],
  ['s', TIME],
  ['K', TEMPERATURE],
  ['rad', ANGLE],
  ['m/s', SPEED],
  ['m/s^2', ACCEL],
  ['N', FORCE],
  ['Pa', PRESSURE],
  ['J', ENERGY],
  ['W', POWER],
  ['kg/m^3', DENSITY],
  ['kg*m^2', INERTIA],
  ['rad/s', ANGULAR_RATE],
  ['J/kg', SPECIFIC_ENERGY],
  ['kg/(N*s)', TSFC],
  ['kg/J', BSFC],
  ['V', VOLTAGE],
  ['C', CHARGE],
  ['A', CURRENT],
  ['1/s', FREQUENCY],
  ['kg/s', MASS_FLOW],
  ['N/m', STIFFNESS],
]);

/** Dimension of an SI unit symbol as used by the API, or `undefined` if not in the table. */
export function dimOfSiSymbol(si: string): Dimension | undefined {
  return SI_SYMBOL_DIM.get(si) ?? UNITS.get(si)?.dim;
}

/** Preferred display units per SI symbol, in menu order (SI first). */
const DISPLAY_PREFS: Readonly<Record<string, readonly string[]>> = {
  m: ['m', 'mm', 'cm', 'km', 'ft', 'in', 'nmi', 'mi'],
  'm^2': ['m^2', 'ft^2', 'cm^2', 'in^2'],
  'm^3': ['m^3', 'L', 'gal'],
  kg: ['kg', 'lb', 'g', 't', 'slug'],
  s: ['s', 'min', 'h'],
  K: ['K'],
  rad: ['rad', 'deg'],
  'm/s': ['m/s', 'kt', 'km/h', 'ft/s', 'ft/min', 'mph'],
  'm/s^2': ['m/s^2', 'ft/s^2'],
  N: ['N', 'kN', 'lbf'],
  Pa: ['Pa', 'hPa', 'kPa', 'MPa', 'GPa', 'psf', 'psi'],
  J: ['J', 'kJ', 'MJ', 'Wh', 'kWh'],
  W: ['W', 'kW', 'hp'],
  'kg/m^3': ['kg/m^3', 'kg/L', 'lb/gal'],
  'kg*m^2': ['kg*m^2', 'slug*ft^2'],
  'rad/s': ['rad/s', 'deg/s', 'rpm'],
  'J/kg': ['J/kg', 'Wh/kg', 'MJ/kg'],
  'kg/(N*s)': ['kg/(N*s)', 'lb/(lbf*h)'],
  'kg/J': ['kg/J', 'g/kWh', 'lb/(hp*h)'],
  'kg/s': ['kg/s', 'kg/h', 'lb/h'],
  'N/m': ['N/m', 'kN/m', 'lbf/ft', 'lbf/in'],
  '1': ['1', '%'],
};

/** Display units offered for a field whose SI unit is `si` (always includes `si` first). */
export function displayUnitsFor(si: string): string[] {
  const pref = DISPLAY_PREFS[si];
  if (pref) return [...pref];
  return [si];
}

/** Convert an SI value to `unit`. Throws if the unit is unknown. */
export function fromSi(valueSi: number, unit: string): number {
  if (unit === '1' || unit === '') return valueSi;
  const u = UNITS.get(unit);
  if (!u) throw new Error(`unknown unit ${unit}`);
  return valueSi / u.factor;
}

/** Convert `value` in `unit` to SI. Throws if the unit is unknown. */
export function toSi(value: number, unit: string): number {
  const u = UNITS.get(unit.trim());
  if (!u) throw new Error(`unknown unit ${unit}`);
  return value * u.factor;
}

export type ParseResult =
  | { ok: true; valueSi: number; value: number; unit: string | null }
  | { ok: false; error: string };

const NUM = String.raw`[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?`;
const QTY_RE = new RegExp(String.raw`^\s*(${NUM})\s*(.*?)\s*$`);

/**
 * Parse `"36 ft"`, `"2.5"` or `"-3 deg"` against an expected SI unit (as declared in the
 * model schema). Mirrors `aeroforge.model.units.parse_quantity`: a bare number is already SI;
 * the unit text must be exactly a symbol or alias in the unit table (which lists a few compound
 * symbols verbatim, e.g. `slug*ft^2`); an unknown unit, an affine temperature unit,
 * a dimension mismatch, a non-finite number or a result that overflows after conversion is an
 * error. Neither side parses arbitrary compound expressions (e.g. `lbf*s^2/ft`): both reject them.
 * The text is still sent to the backend unchanged on commit, and the backend's verdict is final.
 */
export function parseQuantity(text: string, expectedSi: string | null): ParseResult {
  const m = QTY_RE.exec(text);
  if (!m || m[1] === undefined) return { ok: false, error: `cannot parse "${text}"; expected e.g. "36 ft"` };
  const value = Number(m[1]);
  if (!Number.isFinite(value)) return { ok: false, error: 'quantity must be finite' };
  const unitText = (m[2] ?? '').trim();
  if (unitText === '') return { ok: true, valueSi: value, value, unit: null };
  if (AFFINE.has(unitText)) {
    return {
      ok: false,
      error: `affine temperature unit "${unitText}" is not accepted: use K or delta_degC/delta_degF`,
    };
  }
  const u = UNITS.get(unitText);
  if (!u) return { ok: false, error: `unknown unit "${unitText}"` };
  if (expectedSi !== null) {
    const want = dimOfSiSymbol(expectedSi);
    if (want && !sameDim(want, u.dim)) {
      return { ok: false, error: `"${unitText}" is not a unit of ${expectedSi}` };
    }
  }
  const valueSi = value * u.factor;
  // Same check and message as the backend (units.py: "quantity overflows after unit conversion").
  if (!Number.isFinite(valueSi)) return { ok: false, error: 'quantity overflows after unit conversion' };
  return { ok: true, valueSi, value, unit: unitText };
}
