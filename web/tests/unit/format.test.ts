import { describe, expect, it } from 'vitest';
import { displaySolverVersion, formatNumber, formatPercent, formatQuantity, prettyUnit, relDelta, revisionCountLabel } from '../../src/lib/format';

describe('formatNumber', () => {
  it('uses 6 significant digits and trims zeros', () => {
    expect(formatNumber(10.9728)).toBe('10.9728');
    expect(formatNumber(1.5)).toBe('1.5');
    expect(formatNumber(123456.7)).toBe('123457');
    expect(formatNumber(0.001)).toBe('0.001');
  });
  it('uses scientific notation outside [1e-3, 1e6)', () => {
    expect(formatNumber(1234567)).toBe('1.23457e+06');
    expect(formatNumber(0.00012345)).toBe('1.2345e−04');
  });
  it('uses a true minus sign and never prints -0', () => {
    expect(formatNumber(-2.5)).toBe('−2.5');
    expect(formatNumber(-0)).toBe('0');
  });
  it('never hides non-finite values', () => {
    expect(formatNumber(NaN)).toBe('NaN');
    expect(formatNumber(Infinity)).toBe('∞');
  });
});

describe('formatQuantity', () => {
  it('shows display unit and SI', () => {
    const q = formatQuantity(36 * 0.3048, 'm', 'ft');
    expect(q).toEqual({ text: '36', unit: 'ft', si: { text: '10.9728', unit: 'm' } });
  });
  it('omits SI echo when display is SI', () => {
    expect(formatQuantity(2, 'm^2').si).toBeUndefined();
    expect(formatQuantity(2, 'm^2').unit).toBe('m²');
  });
  it('falls back to SI for unknown display units', () => {
    expect(formatQuantity(2, 'm', 'cubits').unit).toBe('m');
  });
});

describe('misc', () => {
  it('pretty units', () => {
    expect(prettyUnit('kg*m^2')).toBe('kg·m²');
    expect(prettyUnit('m/s^2')).toBe('m/s²');
    expect(prettyUnit('1')).toBe('');
  });
  it('relative deltas', () => {
    expect(relDelta(2, 3)).toBe(0.5);
    expect(relDelta(0, 3)).toBeNull();
    expect(formatPercent(-0.125)).toBe('−12.50 %');
    expect(formatPercent(null)).toBe('—');
  });
});

import { editableNumber } from '../../src/lib/format';
import { parseQuantity } from '../../src/lib/units';
describe('editableNumber', () => {
  it('round-trips through the parser, including negatives and exponents', () => {
    for (const x of [-0.3490658503988659, 1.6764, 1e-9, -2.5e12, 0]) {
      const r = parseQuantity(editableNumber(x), null);
      expect(r.ok).toBe(true);
      if (r.ok) expect(r.valueSi).toBe(Number(x.toPrecision(10)));
    }
  });
});

describe('revisionCountLabel (D10)', () => {
  it('shows the count, or a dash when the service does not know it', () => {
    expect(revisionCountLabel(2)).toBe('2 rev');
    expect(revisionCountLabel(0)).toBe('0 rev');
    expect(revisionCountLabel(null)).toBe('—');
    expect(revisionCountLabel(undefined)).toBe('—');
  });
});

describe('displaySolverVersion', () => {
  it('trims an executable digest to 12 hex digits (K1 identity) and leaves other versions alone', () => {
    const d = 'ab'.repeat(32);
    expect(displaySolverVersion(`3.52+sha256:${d}`)).toBe(`3.52+sha256:${d.slice(0, 12)}…`);
    expect(displaySolverVersion('4.2.10')).toBe('4.2.10');
    expect(displaySolverVersion('3.52+sha256:abc')).toBe('3.52+sha256:abc');
  });
});
