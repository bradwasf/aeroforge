import { describe, expect, it } from 'vitest';
import { displayUnitsFor, fromSi, parseQuantity, toSi } from '../../src/lib/units';

describe('parseQuantity', () => {
  it('converts "36 ft" exactly (36 × 0.3048 m, NIST SP 811 exact foot)', () => {
    const r = parseQuantity('36 ft', 'm');
    expect(r).toEqual({ ok: true, valueSi: 36 * 0.3048, value: 36, unit: 'ft' });
  });
  it('treats a bare number as SI', () => {
    expect(parseQuantity(' 2.5 ', 'm')).toEqual({ ok: true, valueSi: 2.5, value: 2.5, unit: null });
  });
  it('accepts exponents and signs', () => {
    const r = parseQuantity('-1.5e3 kg', 'kg');
    expect(r.ok && r.valueSi).toBe(-1500);
  });
  it('accepts aliases', () => {
    const r = parseQuantity('120 knots', 'm/s');
    expect(r.ok && r.valueSi).toBe((120 * 1852.0) / 3600.0);
  });
  it('rejects dimension mismatch', () => {
    const r = parseQuantity('3 kg', 'm');
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toMatch(/not a unit of m/);
  });
  it('rejects unknown units and affine temperatures', () => {
    expect(parseQuantity('3 furlong', 'm').ok).toBe(false);
    const r = parseQuantity('15 degC', 'K');
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toMatch(/affine/);
  });
  it('rejects garbage and non-finite', () => {
    expect(parseQuantity('ft 36', 'm').ok).toBe(false);
    expect(parseQuantity('', 'm').ok).toBe(false);
    expect(parseQuantity('1e400 m', 'm').ok).toBe(false);
  });
  it('angles are a separate dimension from ratios (backend convention)', () => {
    expect(parseQuantity('2 deg', '1').ok).toBe(false);
    const r = parseQuantity('180 deg', 'rad');
    expect(r.ok && r.valueSi).toBe(180 * (Math.PI / 180));
  });
});

describe('conversions', () => {
  it('round-trips through display units', () => {
    for (const u of displayUnitsFor('m')) {
      const si = toSi(12.34, u);
      expect(fromSi(si, u)).toBeCloseTo(12.34, 12);
    }
  });
  it('offers SI first', () => {
    expect(displayUnitsFor('m/s')[0]).toBe('m/s');
    expect(displayUnitsFor('rad')).toContain('deg');
    expect(displayUnitsFor('weird')).toEqual(['weird']);
  });
});
