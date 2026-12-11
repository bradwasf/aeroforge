/**
 * THE single place where the AeroForge structural frame is converted to three.js world axes.
 *
 * Structural frame (docs/conventions.md): x aft, y right (starboard), z up; origin at the
 * declared datum (default: nose). It is right-handed: x̂ × ŷ = ẑ.
 *
 * three.js world: right-handed, +Y up. We use the glTF 2.0 vehicle convention (+Y up,
 * +Z forward, −X right), the same matrix the geometry module uses for its glTF export and
 * declares in its viewport payload (`frame.to_three_js`, aeroforge.geometry.export
 * GLTF_FROM_STRUCTURAL), so meshes, exported .glb files and this viewport agree:
 *
 *     three.x = −struct.y   (starboard → −X)
 *     three.y =  struct.z   (up        → +Y)
 *     three.z = −struct.x   (forward   → +Z)
 *
 *            ┌  0 −1  0 ┐
 *     R  =   │  0  0  1 │ ,   v_three = R · v_struct,   v_struct = Rᵀ · v_three
 *            └ −1  0  0 ┘
 *
 * det R = +1 (a proper rotation), so handedness, lengths and angles are preserved and normals
 * transform with the same matrix.
 */

export type Vec3 = readonly [number, number, number];

/** Rotation matrix R (row-major) taking structural-frame vectors to three.js world vectors. */
export const STRUCT_TO_THREE: readonly [Vec3, Vec3, Vec3] = [
  [0, -1, 0],
  [0, 0, 1],
  [-1, 0, 0],
];

/** `+ 0` normalises −0 to 0 so converted zero coordinates compare equal. */
export function structToThree(v: Vec3): [number, number, number] {
  return [-v[1] + 0, v[2] + 0, -v[0] + 0];
}

export function threeToStruct(v: Vec3): [number, number, number] {
  return [-v[2] + 0, -v[0] + 0, v[1] + 0];
}

/**
 * Convert a packed xyz buffer (positions or normals) from structural to three.js axes,
 * writing into a new Float32Array. Length must be a multiple of 3.
 */
export function structBufferToThree(src: ArrayLike<number>): Float32Array {
  if (src.length % 3 !== 0) throw new Error(`xyz buffer length ${src.length} is not a multiple of 3`);
  const out = new Float32Array(src.length);
  for (let i = 0; i < src.length; i += 3) {
    out[i] = -(src[i + 1] as number);
    out[i + 1] = src[i + 2] as number;
    out[i + 2] = -(src[i] as number);
  }
  return out;
}

/** R as a column-major 4×4 (three.js `Matrix4.fromArray` order). */
export function structToThreeMatrix4(): number[] {
  const m = STRUCT_TO_THREE;
  const out: number[] = [];
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) out.push(r < 3 && c < 3 ? (m[r] as Vec3)[c] as number : r === c ? 1 : 0);
  return out.map((v) => v + 0);
}

/**
 * True if a mesh payload's declared `to_three_js` matrix equals ours exactly: 16 entries, each a
 * finite JS number (no `null`, strings or other values that `Number()` would coerce).
 */
export function sameFrameMatrix(declared: unknown): boolean {
  if (!Array.isArray(declared) || declared.length !== 16) return false;
  const ours = structToThreeMatrix4();
  return declared.every((v, i) => typeof v === 'number' && Number.isFinite(v) && v === ours[i]);
}
