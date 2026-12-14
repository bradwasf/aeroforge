/**
 * Independent check: every display-unit factor of `lib/units.ts` against NIST SP 811 (2008),
 * Appendix B.8/B.9 exact definitions.
 *
 * Reference: `validation/reference/units/nist_sp811_factors.json`, exact rationals rounded once to
 * binary64 by `validation/scripts/gen_nist_unit_factors.py` (it never reads units.ts).
 * Tolerance: relative 1e-15. The TS factors are products and quotients of at most six
 * exact-decimal binary64 literals, each operation within 0.5 ulp (1.11e-16 relative), so they may
 * differ from the correctly rounded value by up to ~7e-16; a wrong definition (e.g. the US survey
 * foot) differs by 2e-6 or more.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { UNITS } from './units';

interface Ref {
  units: Record<string, { factor: number; dim: number[] }>;
  /** other accepted spelling -> the reference unit it means (written from the symbols' meanings) */
  aliases: Record<string, string>;
}
const ref = JSON.parse(
  readFileSync(fileURLToPath(new URL('../../../validation/reference/units/nist_sp811_factors.json', import.meta.url)), 'utf8'),
) as Ref;

describe('P4: units.ts factors equal NIST SP 811 exact definitions', () => {
  it('every accepted symbol is a reference unit or a listed alias', () => {
    const unknown = [...UNITS.keys()].filter((k) => !(k in ref.units) && !(k in ref.aliases));
    expect(unknown).toEqual([]);
  });
  it('every alias has its own target unit\'s factor (1e-15 relative) and dimension', () => {
    const bad: string[] = [];
    for (const [alias, target] of Object.entries(ref.aliases)) {
      const u = UNITS.get(alias);
      const r = ref.units[target];
      if (!u) {
        bad.push(`${alias}: missing`);
        continue;
      }
      const rel = Math.abs(u.factor - r.factor) / Math.abs(r.factor);
      if (!(rel <= 1e-15)) bad.push(`${alias} (= ${target}): ${u.factor} vs ${r.factor} (rel ${rel})`);
      if (u.dim.join(',') !== r.dim.join(',')) bad.push(`${alias} (= ${target}): dim ${u.dim.join(',')} vs ${r.dim.join(',')}`);
    }
    expect(bad).toEqual([]);
  });
  it('every factor within 1e-15 relative and every dimension equal', () => {
    const bad: string[] = [];
    for (const [sym, r] of Object.entries(ref.units)) {
      const u = UNITS.get(sym);
      if (!u) {
        bad.push(`${sym}: missing`);
        continue;
      }
      const rel = Math.abs(u.factor - r.factor) / Math.abs(r.factor);
      if (!(rel <= 1e-15)) bad.push(`${sym}: ${u.factor} vs ${r.factor} (rel ${rel})`);
      if (u.dim.join(',') !== r.dim.join(',')) bad.push(`${sym}: dim ${u.dim.join(',')} vs ${r.dim.join(',')}`);
    }
    expect(bad).toEqual([]);
  });
});
