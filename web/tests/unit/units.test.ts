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
  it('rejects results that overflow after conversion, like the backend (D3)', () => {
    // 1e308 is finite but 1e308 × 1000 is not representable as a double.
    expect(parseQuantity('1e308 km', 'm')).toEqual({ ok: false, error: 'quantity overflows after unit conversion' });
    expect(parseQuantity('1e308 m', 'm').ok).toBe(true);
    expect(parseQuantity('-1e308 km', 'm').ok).toBe(false);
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

import { editValue, withDisplayUnit } from '../../src/lib/edits';
import type { Leaf } from '../../src/lib/model';

describe('staged edit values', () => {
  const num: Leaf = { path: '/a', rel: 'a', value: 1, unit: 'm', kind: 'number' };
  it('makes the display unit explicit for bare numbers', () => {
    expect(withDisplayUnit('36', 'ft', 'm')).toBe('36 ft');
    expect(withDisplayUnit(' 36 ', 'm', 'm')).toBe('36');
    expect(withDisplayUnit('3 in', 'ft', 'm')).toBe('3 in');
  });
  it('sends numbers as numbers and unit text verbatim', () => {
    expect(editValue(num, '2.5')).toBe(2.5);
    expect(editValue(num, '36 ft')).toBe('36 ft');
    expect(editValue({ ...num, kind: 'boolean' }, 'true')).toBe(true);
    expect(editValue({ ...num, kind: 'string' }, 'naca2412')).toBe('naca2412');
  });
});
