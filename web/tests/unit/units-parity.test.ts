/**
 * Parity: every unit symbol and factor in src/lib/units.ts must be bit-identical to the
 * authoritative backend table (python/aeroforge/model/units.py). The Python module only imports
 * the standard library, so it is loaded directly by path with `python3 -I` (no venv needed).
 * Tolerance: exact equality (=== on IEEE doubles) — both sides evaluate the same expressions.
 */
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { UNITS } from '../../src/lib/units';

const unitsPy = fileURLToPath(new URL('../../../python/aeroforge/model/units.py', import.meta.url));
const script = `
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("units", sys.argv[1])
m = importlib.util.module_from_spec(spec); sys.modules["units"] = m; spec.loader.exec_module(m)
print(json.dumps({k: [repr(u.factor), list(u.dim)] for k, u in m.UNITS.items()}))
`;

describe('unit table parity with backend', () => {
  const py = JSON.parse(execFileSync('python3', ['-I', '-c', script, unitsPy], { encoding: 'utf8' })) as Record<
    string,
    [string, number[]]
  >;

  it('has exactly the same symbols', () => {
    expect([...UNITS.keys()].sort()).toEqual(Object.keys(py).sort());
  });

  it('has bit-identical factors and identical dimensions', () => {
    for (const [sym, u] of UNITS) {
      const entry = py[sym];
      expect(entry, sym).toBeDefined();
      if (!entry) continue;
      // repr() is the shortest round-trip text, so Number(repr) is the exact Python double.
      expect(u.factor, sym).toBe(Number(entry[0]));
      expect([...u.dim], sym).toEqual(entry[1]);
    }
  });
});
