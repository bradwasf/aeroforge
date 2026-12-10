/**
 * Independent verification (verify/web): the viewport must refuse meshes whose frame or units
 * do not match the conversion in src/lib/frames.ts (docs/modules/web.md: "the decoder refuses
 * the mesh instead of guessing").
 *
 * Expectations (fixed before running):
 *  E-M1 A payload in the geometry module's exact format (aeroforge.mesh-payload/1) is accepted.
 *  E-M2 A payload declaring another frame, a transposed (row-major) matrix, a left-handed
 *       matrix or non-metre units is refused with MeshFormatError.
 *  E-M3 A payload that does not declare its frame or units at all cannot be checked and must
 *       be refused too (otherwise any mesh is silently assumed to be structural/metres).
 *  E-M4 The declared matrix must consist of numbers equal to ours; non-numeric entries
 *       (null, strings) must not pass through `Number()` coercion.
 */
import { describe, expect, it } from 'vitest';
import { structToThreeMatrix4 } from '../lib/frames';
import { MeshFormatError, normalizeMesh } from './mesh';

const b64 = (a: Float32Array | Uint32Array) => Buffer.from(a.buffer).toString('base64');
const comp = {
  name: 'main_wing',
  kind: 'lifting_surface',
  parent: null,
  source: '/geometry/wings/0',
  closed: true,
  representation: 'loft',
  tags: {},
  n_vertices: 3,
  n_triangles: 1,
  positions: b64(new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0])),
  indices: b64(new Uint32Array([0, 1, 2])),
};
// Shape copied from aeroforge.geometry.export.mesh_payload (feat/geometry 0c86dcc).
const good = () => ({
  format: 'aeroforge.mesh-payload/1',
  units: 'm',
  frame: {
    name: 'structural',
    axes: 'x aft, y right (starboard), z up; origin at the model datum',
    to_three_js: structToThreeMatrix4(),
    to_three_js_note: 'column-major',
  },
  mesh_sha256: 'x',
  components: [comp],
  markers: [],
  lines: [],
  warnings: [],
});

describe('E-M1', () => {
  it('accepts the geometry payload', () => {
    expect(normalizeMesh(good()).components).toHaveLength(1);
  });
});

describe('E-M2: mismatches are refused', () => {
  const m = structToThreeMatrix4();
  const transposed = [0, 1, 2, 3].flatMap((c) => [0, 1, 2, 3].map((r) => m[c + 4 * r]!));
  const leftHanded = [...m];
  leftHanded[0] = -1; // flips an axis: det = −1 (and no longer the glTF mapping)
  it.each([
    ['frame body', { frame: { ...good().frame, name: 'body' } }],
    ['frame string NED', { frame: 'ned' }],
    ['row-major matrix', { frame: { ...good().frame, to_three_js: transposed } }],
    ['left-handed matrix', { frame: { ...good().frame, to_three_js: leftHanded } }],
    ['identity matrix', { frame: { ...good().frame, to_three_js: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] } }],
    ['15-element matrix', { frame: { ...good().frame, to_three_js: m.slice(0, 15) } }],
    ['units mm', { units: 'mm' }],
  ])('%s', (_, override) => {
    expect(() => normalizeMesh({ ...good(), ...override })).toThrow(MeshFormatError);
  });
  it('transposed matrix really differs (R is not symmetric)', () => expect(transposed).not.toEqual(m));
});

describe('E-M3: undeclared frame/units', () => {
  it('defect D1 (fixed): payload without a frame declaration is accepted and assumed structural', () => {
    const p: Record<string, unknown> = good();
    delete p.frame;
    expect(() => normalizeMesh(p)).toThrow(MeshFormatError);
  });
  it('defect D1 (fixed): frame without to_three_js is accepted (matrix never checked)', () => {
    const g = good();
    const { to_three_js: _drop, ...frame } = g.frame;
    expect(() => normalizeMesh({ ...g, frame })).toThrow(MeshFormatError);
  });
  it('defect D1 (fixed): payload without units is accepted and assumed metres', () => {
    const p: Record<string, unknown> = good();
    delete p.units;
    expect(() => normalizeMesh(p)).toThrow(MeshFormatError);
  });
});

describe('E-M4: matrix entries must be numbers', () => {
  it('defect D6 (fixed): null entries coerce to 0 via Number() and pass the frame check', () => {
    const nulls = structToThreeMatrix4().map((v) => (v === 0 ? null : v));
    expect(() => normalizeMesh({ ...good(), frame: { ...good().frame, to_three_js: nulls } })).toThrow(MeshFormatError);
  });
});
