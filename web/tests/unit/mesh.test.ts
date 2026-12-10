import { describe, expect, it } from 'vitest';
import { decodeF32, decodeU32, MeshFormatError, normalizeMesh } from '../../src/viewport/mesh';
import { structToThreeMatrix4 } from '../../src/lib/frames';

const b64 = (buf: ArrayBuffer) => Buffer.from(buf).toString('base64');
function le(values: number[], kind: 'f32' | 'u32'): string {
  const dv = new DataView(new ArrayBuffer(values.length * 4));
  values.forEach((v, i) => (kind === 'f32' ? dv.setFloat32(i * 4, v, true) : dv.setUint32(i * 4, v, true)));
  return b64(dv.buffer);
}

describe('mesh payload decoding', () => {
  it('decodes little-endian base64 buffers', () => {
    expect([...decodeF32(le([1.5, -2, 0.25], 'f32'))]).toEqual([1.5, -2, 0.25]);
    expect([...decodeU32(le([0, 1, 4294967295], 'u32'))]).toEqual([0, 1, 4294967295]);
  });

  it('reads aeroforge.mesh-payload/1', () => {
    const m = normalizeMesh({
      format: 'aeroforge.mesh-payload/1',
      units: 'm',
      frame: { name: 'structural', to_three_js: structToThreeMatrix4() },
      mesh_sha256: 'abc',
      components: [
        {
          name: 'main_wing',
          kind: 'lifting_surface',
          source: '/geometry/wings/main_wing',
          parent: null,
          positions: le([0, 0, 0, 1, 0, 0, 0, 1, 0], 'f32'),
          indices: le([0, 1, 2], 'u32'),
        },
      ],
      warnings: ['coarse'],
    });
    expect(m.sha256).toBe('abc');
    expect(m.warnings).toEqual(['coarse']);
    expect(m.components[0]).toMatchObject({ id: 'main_wing', path: '/geometry/wings/main_wing', kind: 'lifting_surface' });
    expect(Array.from(m.components[0]!.indices)).toEqual([0, 1, 2]);
  });

  it('accepts plain nested arrays', () => {
    const m = normalizeMesh({ components: [{ name: 'b', vertices: [[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces: [[0, 1, 2]] }] });
    expect(Array.from(m.components[0]!.positions)).toEqual([0, 0, 0, 1, 0, 0, 0, 1, 0]);
  });

  it('rejects other frames, a mismatching frame matrix, units and malformed data', () => {
    expect(() => normalizeMesh({ frame: 'body', components: [] })).toThrow(MeshFormatError);
    expect(() => normalizeMesh({ frame: { name: 'structural', to_three_js: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] }, components: [] })).toThrow(/differs/);
    expect(() => normalizeMesh({ units: 'ft', components: [] })).toThrow(/unit/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0], faces: [] }] })).toThrow(/multiple of 3/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0, 0], faces: [0, 0, 1] }] })).toThrow(/out of range/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0, NaN], faces: [] }] })).toThrow(/non-finite/);
  });
});
