import { describe, expect, it } from 'vitest';
import { MeshFormatError, normalizeMesh } from '../../src/viewport/mesh';

describe('normalizeMesh', () => {
  it('accepts nested and flat arrays', () => {
    const m = normalizeMesh({
      frame: 'structural',
      units: 'm',
      components: [
        { path: '/geometry/wings/w', name: 'w', kind: 'main_wing', vertices: [[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces: [[0, 1, 2]] },
        { id: 'b', positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2] },
      ],
    });
    expect(m[0]).toMatchObject({ id: '/geometry/wings/w', label: 'w', kind: 'main_wing', positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2] });
    expect(m[1]?.id).toBe('b');
  });
  it('rejects other frames, units and malformed data', () => {
    expect(() => normalizeMesh({ frame: 'three', components: [] })).toThrow(MeshFormatError);
    expect(() => normalizeMesh({ units: 'ft', components: [] })).toThrow(/unit/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0], faces: [] }] })).toThrow(/multiple of 3/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0, 0], faces: [0, 0, 1] }] })).toThrow(/out of range/);
    expect(() => normalizeMesh({ components: [{ vertices: [0, 0, NaN], faces: [] }] })).toThrow(/non-finite/);
  });
});
