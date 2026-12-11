/**
 * Pure helpers over the canonical model document returned by the API (SI values; a separate
 * `units` map gives the SI unit of each numeric leaf by JSON pointer).
 */

export function escapePtr(seg: string): string {
  return seg.replace(/~/g, '~0').replace(/\//g, '~1');
}

export function splitPtr(ptr: string): string[] {
  if (ptr === '') return [];
  if (!ptr.startsWith('/')) throw new Error(`invalid JSON pointer ${ptr}`);
  return ptr
    .slice(1)
    .split('/')
    .map((s) => s.replace(/~1/g, '/').replace(/~0/g, '~'));
}

export function resolvePtr(doc: unknown, ptr: string): unknown {
  let node: unknown = doc;
  for (const s of splitPtr(ptr)) {
    if (Array.isArray(node)) node = node[Number(s)];
    else if (node && typeof node === 'object') node = (node as Record<string, unknown>)[s];
    else return undefined;
  }
  return node;
}

export interface TreeNode {
  id: string;
  /** JSON pointer of the object this node represents. */
  path: string;
  label: string;
  kind: string;
  /** For viewport components: the model collection, e.g. wings / bodies / rotors. */
  geometric: boolean;
  children: TreeNode[];
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

/** Collections shown in the components tree, in display order. */
const COLLECTIONS: { ptr: string; label: string; kindKey?: string; geometric: boolean }[] = [
  { ptr: '/geometry/wings', label: 'Lifting surfaces', kindKey: 'role', geometric: true },
  { ptr: '/geometry/bodies', label: 'Bodies', kindKey: 'role', geometric: true },
  { ptr: '/geometry/rotors', label: 'Rotors', kindKey: 'role', geometric: true },
  { ptr: '/geometry/landing_gear', label: 'Landing gear', kindKey: 'kind', geometric: true },
  { ptr: '/propulsion/engines', label: 'Engines', kindKey: 'type', geometric: false },
  { ptr: '/propulsion/energy/fuel_tanks', label: 'Fuel tanks', geometric: false },
  { ptr: '/propulsion/energy/batteries', label: 'Batteries', geometric: false },
  { ptr: '/airfoils', label: 'Airfoils', geometric: false },
  { ptr: '/mass/items', label: 'Mass items', kindKey: 'category', geometric: false },
  { ptr: '/operating_conditions', label: 'Operating conditions', geometric: false },
  { ptr: '/requirements', label: 'Requirements', kindKey: 'kind', geometric: false },
  { ptr: '/constraints', label: 'Constraints', geometric: false },
  { ptr: '/uncertainty', label: 'Uncertainty', geometric: false },
];

/** Components tree of a model: one group per non-empty collection, items keyed by id. */
export function componentTree(model: unknown): TreeNode[] {
  const out: TreeNode[] = [];
  const meta = resolvePtr(model, '/meta');
  if (isObj(meta)) out.push({ id: '/meta', path: '/meta', label: 'Metadata', kind: 'meta', geometric: false, children: [] });
  for (const c of COLLECTIONS) {
    const coll = resolvePtr(model, c.ptr);
    if (!isObj(coll)) continue;
    const ids = Object.keys(coll).sort();
    if (ids.length === 0) continue;
    out.push({
      id: c.ptr,
      path: c.ptr,
      label: c.label,
      kind: 'group',
      geometric: false,
      children: ids.map((id) => {
        const item = coll[id];
        const kind = c.kindKey && isObj(item) && typeof item[c.kindKey] === 'string' ? (item[c.kindKey] as string) : '';
        const path = `${c.ptr}/${escapePtr(id)}`;
        return { id: path, path, label: id, kind, geometric: c.geometric, children: [] };
      }),
    });
  }
  for (const [ptr, label] of [
    ['/mass', 'Mass properties'],
    ['/geometry/reference', 'Reference values'],
  ] as const) {
    const v = resolvePtr(model, ptr);
    if (isObj(v)) out.push({ id: ptr + '#', path: ptr, label, kind: 'section', geometric: false, children: [] });
  }
  return out;
}

export interface Leaf {
  path: string;
  /** Path relative to the inspected root, for display (e.g. `sections/0/chord`). */
  rel: string;
  value: unknown;
  /** SI unit when numeric (from the API units map); null for non-numeric leaves. */
  unit: string | null;
  kind: 'number' | 'string' | 'boolean' | 'null';
}

/**
 * Scalar leaves under `root` in document order (arrays of numbers are expanded per element).
 * Nested collections that are themselves components (e.g. `control_surfaces`) are included.
 */
export function leaves(model: unknown, units: Record<string, string>, root: string): Leaf[] {
  const out: Leaf[] = [];
  const walk = (node: unknown, ptr: string) => {
    if (Array.isArray(node)) node.forEach((v, i) => walk(v, `${ptr}/${i}`));
    else if (isObj(node)) for (const k of Object.keys(node)) walk(node[k], `${ptr}/${escapePtr(k)}`);
    else {
      const kind = node === null ? 'null' : typeof node === 'number' ? 'number' : typeof node === 'boolean' ? 'boolean' : 'string';
      out.push({
        path: ptr,
        rel: ptr.slice(root.length + 1) || splitPtr(ptr).at(-1) || '',
        value: node,
        unit: kind === 'number' ? (units[ptr] ?? null) : null,
        kind,
      });
    }
  };
  walk(resolvePtr(model, root), root);
  return out;
}

/** Human label for a leaf path: vectors named x/y/z by convention (structural frame). */
export function leafLabel(rel: string): string {
  const segs = rel.split('/');
  const last = segs.at(-1) ?? rel;
  const parent = segs.at(-2);
  const VEC = new Set(['leading_edge', 'center', 'hub', 'cg', 'position', 'centroid', 'moment_reference', 'spin_axis', 'thrust_axis', 'axis']);
  if (/^\d$/.test(last) && parent && VEC.has(parent)) return [...segs.slice(0, -1), ['x', 'y', 'z'][Number(last)] ?? last].join('.');
  return segs.join('.');
}
