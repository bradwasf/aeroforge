/**
 * THE single place where the AeroForge structural frame is converted to three.js world axes.
 *
 * Structural frame (docs/conventions.md): x aft, y right (starboard), z up; origin at the
 * declared datum (default: nose). It is right-handed: x̂ × ŷ = ẑ.
 *
 * three.js world: right-handed, +Y up.
 *
 * Mapping (a cyclic permutation, i.e. a proper rotation with det = +1, so handedness, lengths
 * and angles are preserved and normals transform with the same matrix):
 *
 *     three.x = struct.y   (starboard → +X)
 *     three.y = struct.z   (up        → +Y)
 *     three.z = struct.x   (aft       → +Z)
 *
 *            ┌ 0 1 0 ┐
 *     R  =   │ 0 0 1 │ ,   v_three = R · v_struct,   v_struct = Rᵀ · v_three
 *            └ 1 0 0 ┘
 *
 * With the default three.js camera looking along −Z, an untransformed view therefore looks
 * from behind the aircraft towards the nose, starboard to the right, up up.
 */

export type Vec3 = readonly [number, number, number];

/** Rotation matrix R (row-major) taking structural-frame vectors to three.js world vectors. */
export const STRUCT_TO_THREE: readonly [Vec3, Vec3, Vec3] = [
  [0, 1, 0],
  [0, 0, 1],
  [1, 0, 0],
];

export function structToThree(v: Vec3): [number, number, number] {
  return [v[1], v[2], v[0]];
}

export function threeToStruct(v: Vec3): [number, number, number] {
  return [v[2], v[0], v[1]];
}

/**
 * Convert a packed xyz buffer (positions or normals) from structural to three.js axes,
 * writing into a new Float32Array. Length must be a multiple of 3.
 */
export function structBufferToThree(src: ArrayLike<number>): Float32Array {
  if (src.length % 3 !== 0) throw new Error(`xyz buffer length ${src.length} is not a multiple of 3`);
  const out = new Float32Array(src.length);
  for (let i = 0; i < src.length; i += 3) {
    out[i] = src[i + 1] as number;
    out[i + 1] = src[i + 2] as number;
    out[i + 2] = src[i] as number;
  }
  return out;
}

/** Column-major 4×4 of R for `THREE.Matrix4.fromArray` (used by the axes indicator labels). */
export function structToThreeMatrix4(): number[] {
  // column-major: columns are images of struct x̂, ŷ, ẑ
  return [0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1];
}
