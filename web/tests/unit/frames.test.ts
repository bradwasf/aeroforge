import { describe, expect, it } from 'vitest';
import { STRUCT_TO_THREE, structBufferToThree, structToThree, threeToStruct, type Vec3 } from '../../src/lib/frames';

const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const det = (m: readonly [Vec3, Vec3, Vec3]) => {
  const [a, b, c] = m;
  return a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
};
const mul = (m: readonly [Vec3, Vec3, Vec3], v: Vec3): Vec3 => [
  m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
  m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
  m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
];

describe('structural → three.js frame', () => {
  it('maps up (struct +z) to three +Y, starboard to +X, aft to +Z', () => {
    expect(structToThree([0, 0, 1])).toEqual([0, 1, 0]);
    expect(structToThree([0, 1, 0])).toEqual([1, 0, 0]);
    expect(structToThree([1, 0, 0])).toEqual([0, 0, 1]);
  });
  it('is a proper rotation (det +1) so handedness is preserved', () => {
    expect(det(STRUCT_TO_THREE)).toBe(1);
    const a: Vec3 = [0.3, -1.2, 2.0];
    const b: Vec3 = [1.5, 0.7, -0.4];
    // R(a × b) = Ra × Rb holds only for proper rotations
    expect(structToThree(cross(a, b))).toEqual(cross(structToThree(a), structToThree(b)));
  });
  it('function and matrix agree; inverse round-trips', () => {
    const v: Vec3 = [7.1, -5.5, 0.4];
    expect(structToThree(v)).toEqual(mul(STRUCT_TO_THREE, v));
    expect(threeToStruct(structToThree(v))).toEqual(v);
  });
  it('converts packed buffers and rejects ragged ones', () => {
    const out = structBufferToThree([1, 2, 3, 4, 5, 6]);
    expect([...out]).toEqual([2, 3, 1, 5, 6, 4]);
    expect(() => structBufferToThree([1, 2])).toThrow();
  });
});
