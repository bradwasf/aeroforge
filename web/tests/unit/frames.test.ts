import { describe, expect, it } from 'vitest';
import {
  STRUCT_TO_THREE,
  sameFrameMatrix,
  structBufferToThree,
  structToThree,
  structToThreeMatrix4,
  threeToStruct,
  type Vec3,
} from '../../src/lib/frames';

const cross = (a: Vec3, b: Vec3): Vec3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const det = (m: readonly [Vec3, Vec3, Vec3]) => {
  const [a, b, c] = m;
  return a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
};
const mul = (m: readonly [Vec3, Vec3, Vec3], v: Vec3): Vec3 =>
  [0, 1, 2].map((r) => (m[r] as Vec3)[0] * v[0] + (m[r] as Vec3)[1] * v[1] + (m[r] as Vec3)[2] * v[2] + 0) as unknown as Vec3;

describe('structural → three.js frame (glTF convention)', () => {
  it('maps up to +Y, starboard to −X, forward (−x struct) to +Z', () => {
    expect(structToThree([0, 0, 1])).toEqual([0, 1, 0]);
    expect(structToThree([0, 1, 0])).toEqual([-1, 0, 0]);
    expect(structToThree([-1, 0, 0])).toEqual([0, 0, 1]);
  });
  it('is a proper rotation (det +1): cross products are preserved', () => {
    expect(det(STRUCT_TO_THREE)).toBe(1);
    const a: Vec3 = [0.3, -1.2, 2.0];
    const b: Vec3 = [1.5, 0.7, -0.4];
    expect(structToThree(cross(a, b))).toEqual(cross(structToThree(a), structToThree(b)).map((x) => x + 0));
  });
  it('function, matrix and inverse agree', () => {
    const v: Vec3 = [7.1, -5.5, 0.4];
    expect(structToThree(v)).toEqual(mul(STRUCT_TO_THREE, v));
    expect(threeToStruct(structToThree(v))).toEqual(v);
  });
  it('converts packed buffers and rejects ragged ones', () => {
    expect([...structBufferToThree([1, 2, 3, 4, 5, 6])]).toEqual([-2, 3, -1, -5, 6, -4]);
    expect(() => structBufferToThree([1, 2])).toThrow();
  });
  it('column-major Matrix4 equals the geometry payload matrix (GLTF_FROM_STRUCTURAL)', () => {
    // aeroforge.geometry.export._mat4_colmajor([[0,-1,0],[0,0,1],[-1,0,0]]) written out by hand:
    // columns are R·x̂ = (0,0,−1), R·ŷ = (−1,0,0), R·ẑ = (0,1,0).
    const expected = [0, 0, -1, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1];
    expect(structToThreeMatrix4()).toEqual(expected);
    expect(sameFrameMatrix(expected)).toBe(true);
    expect(sameFrameMatrix([0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1])).toBe(false);
    expect(sameFrameMatrix(undefined)).toBe(false);
  });

  it('requires finite numbers, not values Number() would coerce (D6)', () => {
    const ours = structToThreeMatrix4();
    const swap = (i: number, v: unknown) => ours.map((x, j) => (j === i ? v : x));
    const zero = ours.indexOf(0);
    const one = ours.indexOf(1);
    expect(sameFrameMatrix(swap(zero, null))).toBe(false);
    expect(sameFrameMatrix(swap(zero, '0'))).toBe(false);
    expect(sameFrameMatrix(swap(zero, false))).toBe(false);
    expect(sameFrameMatrix(swap(zero, []))).toBe(false);
    expect(sameFrameMatrix(swap(one, '1'))).toBe(false);
    expect(sameFrameMatrix(swap(one, true))).toBe(false);
    expect(sameFrameMatrix(swap(zero, NaN))).toBe(false);
    expect(sameFrameMatrix(swap(zero, -0))).toBe(true); // -0 === 0: the same matrix
  });
});
