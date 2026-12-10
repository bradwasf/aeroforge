/**
 * Normalise the geometry viewport payload into `ComponentMesh[]` (structural frame, metres).
 *
 * Primary format: `aeroforge.mesh-payload/1` (aeroforge.geometry.export.mesh_payload):
 *   { format, units: "m", frame: { name, axes, to_three_js: number[16] }, mesh_sha256,
 *     components: [{ name, kind, parent, source, closed, positions: base64 <f4 xyz,
 *                    indices: base64 <u4, n_vertices, n_triangles }], markers, lines, warnings }
 * Component buffers may also be plain JSON arrays (`positions`/`vertices`, `indices`/`faces`,
 * flat or nested), but the payload-level `units` and `frame` declaration is always required.
 *
 * The payload must declare `units: "m"` and `frame: { name: "structural", to_three_js }`, and the
 * declared structural→three.js matrix must equal the one in src/lib/frames.ts exactly. A payload
 * in another frame or unit is rejected rather than silently mis-drawn, and a payload that does not
 * declare its frame or units is refused as well (`MeshMetadataError`): it is never assumed to be
 * structural/metres.
 */
import { sameFrameMatrix } from '../lib/frames';
import type { ComponentMesh } from './scene';

export class MeshFormatError extends Error {}

/** The payload does not declare its frame, frame matrix or units, so it cannot be drawn honestly. */
export class MeshMetadataError extends MeshFormatError {
  constructor(missing: string) {
    super(`unavailable: mesh lacks frame/units metadata (${missing})`);
  }
}

function b64bytes(s: string): Uint8Array {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** Decode base64 little-endian float32 / uint32 arrays (independent of host endianness). */
export function decodeF32(s: string): Float32Array {
  const b = b64bytes(s);
  if (b.length % 4 !== 0) throw new MeshFormatError('float32 buffer length is not a multiple of 4');
  const dv = new DataView(b.buffer, b.byteOffset, b.byteLength);
  const out = new Float32Array(b.length / 4);
  for (let i = 0; i < out.length; i++) out[i] = dv.getFloat32(i * 4, true);
  return out;
}

export function decodeU32(s: string): Uint32Array {
  const b = b64bytes(s);
  if (b.length % 4 !== 0) throw new MeshFormatError('uint32 buffer length is not a multiple of 4');
  const dv = new DataView(b.buffer, b.byteOffset, b.byteLength);
  const out = new Uint32Array(b.length / 4);
  for (let i = 0; i < out.length; i++) out[i] = dv.getUint32(i * 4, true);
  return out;
}

const flat = (a: unknown, what: string): number[] | Float32Array | Uint32Array => {
  if (typeof a === 'string') return what.endsWith('indices') ? decodeU32(a) : decodeF32(a);
  if (!Array.isArray(a)) throw new MeshFormatError(`${what} is missing`);
  const out: number[] = [];
  // Only real numbers: Number(null) === 0 and Number("1") === 1 would silently accept junk.
  const push = (v: unknown) => {
    if (typeof v !== 'number') throw new MeshFormatError(`${what} contains a non-numeric entry (${v === null ? 'null' : typeof v})`);
    out.push(v);
  };
  for (const x of a) {
    if (Array.isArray(x)) for (const y of x) push(y);
    else push(x);
  }
  return out;
};

export interface MeshPayloadInfo {
  components: ComponentMesh[];
  warnings: string[];
  sha256: string | null;
}

export function normalizeMesh(payload: unknown): MeshPayloadInfo {
  if (!payload || typeof payload !== 'object') throw new MeshFormatError('mesh payload is not an object');
  const p = payload as Record<string, unknown>;
  if (p.units === undefined || p.units === null) throw new MeshMetadataError('no "units" declared');
  if (p.units !== 'm') throw new MeshFormatError(`unsupported mesh unit "${String(p.units)}" (expected "m")`);
  const frame = p.frame;
  if (frame === undefined || frame === null) throw new MeshMetadataError('no "frame" declared');
  const name = typeof frame === 'string' ? frame : typeof frame === 'object' ? (frame as { name?: unknown }).name : undefined;
  if (name !== 'structural') throw new MeshFormatError(`unsupported mesh frame "${String(name)}" (expected "structural")`);
  const m = typeof frame === 'object' ? (frame as { to_three_js?: unknown }).to_three_js : undefined;
  if (m === undefined || m === null) throw new MeshMetadataError('frame declares no "to_three_js" matrix');
  if (!sameFrameMatrix(m)) throw new MeshFormatError('payload frame.to_three_js differs from the viewport frame conversion (src/lib/frames.ts)');
  const comps = p.components;
  if (!Array.isArray(comps)) throw new MeshFormatError('mesh payload has no components array');
  const components = comps.map((c: Record<string, unknown>, i): ComponentMesh => {
    const name = String(c.name ?? c.id ?? `component-${i}`);
    const positions = flat(c.positions ?? c.vertices, `${name}: positions`);
    const indices = flat(c.indices ?? c.faces ?? c.triangles, `${name}: indices`);
    if (positions.length % 3 !== 0) throw new MeshFormatError(`${name}: vertex array length ${positions.length} is not a multiple of 3`);
    if (indices.length % 3 !== 0) throw new MeshFormatError(`${name}: index count ${indices.length} is not a multiple of 3`);
    for (const v of positions) if (!Number.isFinite(v)) throw new MeshFormatError(`${name}: positions contain non-finite values`);
    const nv = positions.length / 3;
    for (const k of indices) if (!(Number.isInteger(k) && k >= 0 && k < nv)) throw new MeshFormatError(`${name}: index out of range`);
    const source = typeof c.source === 'string' ? c.source : typeof c.path === 'string' ? c.path : null;
    return { id: name, label: name, kind: String(c.kind ?? ''), path: source, parent: typeof c.parent === 'string' ? c.parent : null, positions, indices };
  });
  return {
    components,
    warnings: Array.isArray(p.warnings) ? p.warnings.map(String) : [],
    sha256: typeof p.mesh_sha256 === 'string' ? p.mesh_sha256 : null,
  };
}
