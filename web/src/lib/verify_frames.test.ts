/**
 * Independent verification (verify/web) of src/lib/frames.ts and the viewport mesh frame gate.
 *
 * Derivation (written before reading the implementation's matrix):
 *   Structural frame (docs/conventions.md): x̂_s aft, ŷ_s starboard, ẑ_s up.
 *   glTF 2.0 §3.4 / three.js: +Y up, +Z = front of the asset (nose), and because the frame is
 *   right-handed, +X = Ŷ × Ẑ points to the vehicle's LEFT, so starboard = −X.
 *   Images of the structural basis vectors in three.js world axes:
 *     x̂_s (aft)       = −nose      → (0, 0, −1)
 *     ŷ_s (starboard) =             → (−1, 0, 0)
 *     ẑ_s (up)        =             → (0, 1, 0)
 *   The columns of R are these images:
 *         ┌  0 −1  0 ┐
 *     R = │  0  0  1 │      det R = 0·(0·0−1·0) − (−1)·(0·0−1·(−1)) + 0 = +1
 *         └ −1  0  0 ┘
 * Expectations (exact, integer arithmetic — tolerance 0):
 *   E-F1 STRUCT_TO_THREE equals the derived R; det = +1; RᵀR = I.
 *   E-F2 structToThree / threeToStruct are inverse; cross products are preserved
 *        (R(a×b) = Ra×Rb, which holds only for proper rotations).
 *   E-F3 The column-major Matrix4 equals aeroforge.geometry.export `_mat4_colmajor(
 *        GLTF_FROM_STRUCTURAL)` (feat/geometry @ 0c86dcc, export.py lines 43 and 55–58).
 *        If the geometry module is present in this checkout, the literal is read from it.
 *   E-F4 The buffer transform equals R applied per vertex, bit-exactly (negation is exact in f32).
 */
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { STRUCT_TO_THREE, structBufferToThree, structToThree, structToThreeMatrix4, threeToStruct, type Vec3 } from './frames';

type M3 = [Vec3, Vec3, Vec3];
const DERIVED: M3 = [
  [0, -1, 0],
  [0, 0, 1],
  [-1, 0, 0],
];
const mul = (m: readonly Vec3[], v: Vec3): Vec3 => m.map((r) => r[0] * v[0] + r[1] * v[1] + r[2] * v[2] + 0) as unknown as Vec3;
const det = (m: readonly Vec3[]) => {
  const [a, b, c] = m as M3;
  return a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
};
const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1] + 0, a[2] * b[0] - a[0] * b[2] + 0, a[0] * b[1] - a[1] * b[0] + 0];

describe('E-F1: matrix', () => {
  it('equals the independently derived R', () => {
    expect(STRUCT_TO_THREE.map((r) => [...r].map((x) => x + 0))).toEqual(DERIVED);
  });
  it('is a proper rotation (det = +1, RᵀR = I)', () => {
    expect(det(STRUCT_TO_THREE)).toBe(1);
    for (let i = 0; i < 3; i++)
      for (let j = 0; j < 3; j++) {
        let s = 0;
        for (let k = 0; k < 3; k++) s += STRUCT_TO_THREE[k]![i]! * STRUCT_TO_THREE[k]![j]!;
        expect(s).toBe(i === j ? 1 : 0);
      }
  });
  it('maps the named directions: nose → +Z, starboard → −X, up → +Y', () => {
    expect(structToThree([-1, 0, 0])).toEqual([0, 0, 1]);
    expect(structToThree([0, 1, 0])).toEqual([-1, 0, 0]);
    expect(structToThree([0, 0, 1])).toEqual([0, 1, 0]);
  });
});

describe('E-F2: inverse and handedness', () => {
  const vs: Vec3[] = [
    [1, 2, 3],
    [-4.5, 0.25, 7],
    [0, -1e-9, 1e6],
  ];
  it('structToThree agrees with R·v and threeToStruct inverts it', () => {
    for (const v of vs) {
      expect(structToThree(v)).toEqual(mul(DERIVED, v));
      expect(threeToStruct(structToThree(v))).toEqual([...v].map((x) => x + 0));
    }
  });
  it('preserves cross products (right-handed → right-handed)', () => {
    const a: Vec3 = [1, 2, 3];
    const b: Vec3 = [-2, 0.5, 4];
    expect(structToThree(cross(a, b))).toEqual(cross(structToThree(a), structToThree(b)));
  });
});

describe('E-F3: agrees with the geometry glTF export transform', () => {
  // GLTF_FROM_STRUCTURAL as written in python/aeroforge/geometry/export.py (feat/geometry 0c86dcc).
  let gltf: M3 = [
    [0.0, -1.0, 0.0],
    [0.0, 0.0, 1.0],
    [-1.0, 0.0, 0.0],
  ];
  const local = fileURLToPath(new URL('../../../python/aeroforge/geometry/export.py', import.meta.url));
  if (existsSync(local)) {
    const m = /GLTF_FROM_STRUCTURAL\s*=\s*np\.array\((\[[^)]*\])\)/.exec(readFileSync(local, 'utf8'));
    if (!m) throw new Error('GLTF_FROM_STRUCTURAL literal not found in geometry/export.py');
    gltf = JSON.parse(m[1]!) as M3;
  }
  // _mat4_colmajor: m = eye(4); m[:3,:3] = r; m.T.reshape(-1)
  const colmajor = (r: M3): number[] => {
    const m4 = [0, 1, 2, 3].map((i) => [0, 1, 2, 3].map((j) => (i < 3 && j < 3 ? r[i]![j]! : i === j ? 1 : 0)));
    const out: number[] = [];
    for (let j = 0; j < 4; j++) for (let i = 0; i < 4; i++) out.push(m4[i]![j]! + 0);
    return out;
  };
  it('3×3 equal', () => expect(gltf).toEqual(DERIVED));
  it('column-major 4×4 equals frames.structToThreeMatrix4()', () => expect(structToThreeMatrix4()).toEqual(colmajor(gltf)));
});

describe('E-F4: buffer transform', () => {
  it('is R per vertex, bit-exact in float32', () => {
    const src = new Float32Array([1.1, 2.2, 3.3, -0.5, 7, 1e-7, 0, 0, 0]);
    const out = structBufferToThree(src);
    for (let i = 0; i < src.length; i += 3) {
      const r = mul(DERIVED, [src[i]!, src[i + 1]!, src[i + 2]!]);
      expect([out[i], out[i + 1], out[i + 2]].map((x) => x! + 0)).toEqual(r.map((x) => Math.fround(x) + 0));
    }
    expect(() => structBufferToThree([1, 2])).toThrow();
  });
});
