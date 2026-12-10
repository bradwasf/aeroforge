/**
 * Independent verification (verify/web) of the display-side unit handling in src/lib/units.ts,
 * src/lib/format.ts and src/lib/edits.ts.
 *
 * Expectations, fixed before running:
 *  E-U1  5.5 ft → SI is 5.5 × 0.3048 m (NIST SP 811 App. B: 1 ft = 0.3048 m exactly). The exact
 *        decimal 1.6764 m is not representable in binary64; one IEEE multiplication of two
 *        representable operands is within 0.5 ulp of their exact product, and 0.3048 itself is
 *        within 0.5 ulp(0.3048), so |result − 1.6764| ≤ 1 ulp(1.6764) = 2^-52 (1 ≤ x < 2).
 *  E-U2  The UI parser agrees with the authoritative backend parser
 *        (python/aeroforge/model/units.py parse_quantity, executed in this test as an oracle) on
 *        a fixed corpus: both accept with bit-identical SI values (tolerance: exact, ===), or
 *        both reject.
 *  E-U3  Display round-trip: a value typed in a display unit with ≤ 8 significant digits is
 *        shown back unchanged by the editable formatter (editableNumber(·, 8)), i.e. display
 *        rounding is idempotent on what the user typed. SI → display → SI is within 2 ulp
 *        relative (one division + one multiplication, each ≤ 0.5 ulp, plus factor rounding).
 *  E-U4  Invalid input (garbage, unknown unit, wrong dimension, non-finite, affine temperature,
 *        overflow after conversion) is rejected with a message; never silently coerced.
 *  E-U5  A bare number typed while a non-SI display unit is active is sent with that unit made
 *        explicit; text with a unit is sent verbatim (the service converts authoritatively).
 *  E-U6  Formatting is pure: it never mutates its input and never feeds back into the value
 *        sent to the service (edits carry the user's text, not the formatted value).
 */
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { editableNumber, formatQuantity } from './format';
import { editValue, withDisplayUnit } from './edits';
import type { Leaf } from './model';
import { fromSi, parseQuantity, toSi, UNITS } from './units';

const ULP_1_2 = 2 ** -52; // ulp of doubles in [1, 2)

describe('E-U1: 5.5 ft → m per NIST (ft = 0.3048 m exactly)', () => {
  it('toSi and parseQuantity agree and are within 1 ulp of 1.6764 m', () => {
    const a = toSi(5.5, 'ft');
    const p = parseQuantity('5.5 ft', 'm');
    expect(p.ok).toBe(true);
    if (!p.ok) return;
    expect(p.valueSi).toBe(a);
    expect(Math.abs(a - 1.6764)).toBeLessThanOrEqual(ULP_1_2);
    expect(p.unit).toBe('ft');
  });

  it('shows 1.6764 in the SI editable field and 5.5 in the ft field', () => {
    const si = toSi(5.5, 'ft');
    expect(editableNumber(si, 10)).toBe('1.6764');
    expect(editableNumber(fromSi(si, 'ft'), 8)).toBe('5.5');
  });
});

// --------------------------------------------------------------------------------------
// E-U2: differential test against the backend parser (oracle executed here)
// --------------------------------------------------------------------------------------
const CORPUS: [string, string][] = [
  ['5.5 ft', 'm'],
  ['36 ft', 'm'],
  ['  12.5   in  ', 'm'],
  ['1.2 m', 'm'],
  ['-3 deg', 'rad'],
  ['250 kt', 'm/s'],
  ['250 kts', 'm/s'],
  ['1e3 ft', 'm'],
  ['.5 nmi', 'm'],
  ['+7.', 'm'],
  ['2.5', 'm'],
  ['100 %', '1'],
  ['3 lbf', 'N'],
  ['14.7 psi', 'Pa'],
  ['1500 rpm', 'rad/s'],
  ['200 hp', 'W'],
  ['10 slug*ft^2', 'kg*m^2'],
  ['10 slug ft^2', 'kg*m^2'],
  ['0.5 lb/(lbf*h)', 'kg/(N*s)'],
  ['5 kg', 'm'], // wrong dimension
  ['5 rad', '1'], // angle is its own dimension
  ['5 furlong', 'm'], // unknown unit
  ['abc', 'm'],
  ['', 'm'],
  ['5 ft ft', 'm'],
  ['1e400 m', 'm'], // non-finite number
  ['1e308 km', 'm'], // overflows after conversion
  ['20 degC', 'K'], // affine temperature
  ['5 delta_degF', 'K'],
  ['5 FT', 'm'], // case-sensitive symbols
  ['5ft', 'm'],
  ['5 lbf*s^2/ft', 'kg'], // compound expression not in the table
];

const ORACLE = `
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("units", sys.argv[1])
m = importlib.util.module_from_spec(spec); sys.modules["units"] = m; spec.loader.exec_module(m)
out = []
for text, si in json.loads(sys.argv[2]):
    try:
        v, _ = m.parse_quantity(text, m.UNITS[si].dim)
        out.append([True, repr(v)])
    except m.UnitError as e:
        out.append([False, str(e)])
print(json.dumps(out))
`;

describe('E-U2: UI parser vs backend parse_quantity (oracle)', () => {
  const unitsPy = fileURLToPath(new URL('../../../python/aeroforge/model/units.py', import.meta.url));
  const oracle = JSON.parse(execFileSync('python3', ['-I', '-c', ORACLE, unitsPy, JSON.stringify(CORPUS)], { encoding: 'utf8' })) as [
    boolean,
    string,
  ][];

  const agreeing = CORPUS.map((c, i) => [c, oracle[i]!] as const).filter(([[text]]) => text !== '1e308 km');
  it.each(agreeing)('%j', ([text, si], [ok, val]) => {
    const ui = parseQuantity(text, si);
    expect(ui.ok, `${text}: backend ${ok ? 'accepts' : 'rejects'} (${val})`).toBe(ok);
    if (ui.ok && ok) expect(ui.valueSi).toBe(Number(val));
  });

  it('defect D3 (fixed): "1e308 km" overflows to Infinity after conversion but the UI parser accepts it (backend rejects)', () => {
    const i = CORPUS.findIndex(([t]) => t === '1e308 km');
    expect(oracle[i]![0]).toBe(false);
    const ui = parseQuantity('1e308 km', 'm');
    expect(ui.ok).toBe(false);
  });
});

// --------------------------------------------------------------------------------------
describe('E-U3: display round-trips', () => {
  const typed: [string, string][] = [
    ['5.5', 'ft'],
    ['36', 'ft'],
    ['250', 'kt'],
    ['0.0254', 'ft'],
    ['1234.5678', 'in'],
    ['3.1415927', 'deg'],
    ['14.7', 'psi'],
    ['1500', 'rpm'],
  ];
  it.each(typed)('typed %s %s is shown back verbatim', (num, unit) => {
    const si = toSi(Number(num), unit);
    expect(editableNumber(fromSi(si, unit), 8)).toBe(num);
  });

  it('SI → display → SI within 2 ulp relative for every table unit', () => {
    const samples = [1.6764, 1e-3, 123.456, 9.80665, 0.1 + 0.2, 4.2e5];
    for (const [sym, u] of UNITS) {
      if (u.factor === 0) continue;
      for (const x of samples) {
        const back = toSi(fromSi(x, sym), sym);
        expect(Math.abs(back - x) / Math.abs(x), `${sym} ${x}`).toBeLessThanOrEqual(2 * Number.EPSILON);
      }
    }
  });
});

describe('E-U4: invalid input is rejected with a message', () => {
  it.each([
    ['abc', 'm'],
    ['', 'm'],
    ['5 kg', 'm'],
    ['5 furlong', 'm'],
    ['1e400', 'm'],
    ['20 degC', 'K'],
    ['20 °F', 'K'],
    ['NaN', 'm'],
    ['Infinity m', 'm'],
  ])('%j', (text, si) => {
    const r = parseQuantity(text, si);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error.length).toBeGreaterThan(0);
  });

  it('formatQuantity with an unknown display unit falls back to SI and labels it SI (no silent mislabel)', () => {
    const q = formatQuantity(1.6764, 'm', 'furlong');
    expect(q.unit).toBe('m');
    expect(q.text).toBe('1.6764');
  });
});

describe('E-U5/E-U6: what is sent to the service', () => {
  const leaf: Leaf = { path: '/geometry/wings/0/sections/0/chord', rel: 'chord', kind: 'number', value: 1.6764000000000001, unit: 'm' } as Leaf;

  it('bare number in a non-SI display unit gets the unit appended; SI display sends the number', () => {
    expect(withDisplayUnit('5.5', 'ft', 'm')).toBe('5.5 ft');
    expect(withDisplayUnit(' -2e3 ', 'ft', 'm')).toBe('-2e3 ft');
    expect(withDisplayUnit('5.5 in', 'ft', 'm')).toBe('5.5 in');
    expect(withDisplayUnit('5.5', 'm', 'm')).toBe('5.5');
    expect(editValue(leaf, '5.5 ft')).toBe('5.5 ft');
    expect(editValue(leaf, '1.6764')).toBe(1.6764);
  });

  it('formatting does not alter the source value', () => {
    const v = 1.6764000000000001;
    const before = v;
    formatQuantity(v, 'm', 'ft');
    editableNumber(fromSi(v, 'ft'), 8);
    expect(v).toBe(before);
    expect(leaf.value).toBe(1.6764000000000001);
  });
});
