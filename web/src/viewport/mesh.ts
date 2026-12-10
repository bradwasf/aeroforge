/**
 * Normalise the geometry service's mesh payload into `ComponentMesh[]` (structural frame).
 *
 * Accepted shape (JSON): `{ frame?: "structural", units?: "m", components: [ { id | path, name | label?,
 * kind?, vertices | positions: number[] | number[][], faces | indices | triangles: number[] | number[][] } ] }`.
 * Nested `[[x,y,z], …]` and flat `[x,y,z,…]` arrays are both accepted. A payload that declares any
 * other frame or a non-metre unit is rejected rather than silently mis-drawn.
 */
import type { ComponentMesh } from './scene';

export class MeshFormatError extends Error {}

const flat = (a: unknown, what: string): number[] => {
  if (!Array.isArray(a)) throw new MeshFormatError(`${what} is not an array`);
  const out: number[] = [];
  for (const x of a) {
    if (Array.isArray(x)) for (const y of x) out.push(Number(y));
    else out.push(Number(x));
  }
  if (out.some((v) => !Number.isFinite(v))) throw new MeshFormatError(`${what} contains non-finite values`);
  return out;
};

export function normalizeMesh(payload: unknown): ComponentMesh[] {
  if (!payload || typeof payload !== 'object') throw new MeshFormatError('mesh payload is not an object');
  const p = payload as Record<string, unknown>;
  if (p.frame !== undefined && p.frame !== 'structural') throw new MeshFormatError(`unsupported mesh frame "${String(p.frame)}" (expected "structural")`);
  if (p.units !== undefined && p.units !== 'm' && p.unit !== 'm') throw new MeshFormatError(`unsupported mesh unit "${String(p.units)}" (expected "m")`);
  const comps = p.components;
  if (!Array.isArray(comps)) throw new MeshFormatError('mesh payload has no components array');
  return comps.map((c: Record<string, unknown>, i) => {
    const id = String(c.path ?? c.id ?? `component-${i}`);
    const positions = flat(c.vertices ?? c.positions, `${id}: vertices`);
    const indices = flat(c.faces ?? c.indices ?? c.triangles, `${id}: faces`);
    if (positions.length % 3 !== 0) throw new MeshFormatError(`${id}: vertex array length ${positions.length} is not a multiple of 3`);
    if (indices.length % 3 !== 0) throw new MeshFormatError(`${id}: face index count ${indices.length} is not a multiple of 3`);
    const nv = positions.length / 3;
    if (indices.some((k) => k < 0 || k >= nv || !Number.isInteger(k))) throw new MeshFormatError(`${id}: face index out of range`);
    return { id, label: String(c.name ?? c.label ?? id), kind: String(c.kind ?? c.role ?? ''), positions, indices };
  });
}
