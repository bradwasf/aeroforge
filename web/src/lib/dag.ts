/**
 * Layered DAG layout for the analysis graph view: layer = longest path from a source, order
 * within a layer by the barycentre of upstream positions (two sweeps), stable by name.
 * Returns positions in abstract grid units; the renderer scales them.
 */
export interface DagLayout {
  pos: Record<string, { layer: number; index: number }>;
  layers: string[][];
}

export function layoutDag(nodes: readonly string[], edges: readonly { from: string; to: string }[]): DagLayout {
  const set = new Set(nodes);
  const ups = new Map<string, string[]>(nodes.map((n) => [n, []]));
  for (const e of edges) if (set.has(e.from) && set.has(e.to)) ups.get(e.to)?.push(e.from);
  const layer = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (n: string): number => {
    const known = layer.get(n);
    if (known !== undefined) return known;
    if (visiting.has(n)) throw new Error(`cycle through ${n}`);
    visiting.add(n);
    const d = Math.max(-1, ...(ups.get(n) ?? []).map(depth)) + 1;
    visiting.delete(n);
    layer.set(n, d);
    return d;
  };
  for (const n of nodes) depth(n);
  const layers: string[][] = [];
  for (const n of [...nodes].sort()) (layers[layer.get(n) ?? 0] ??= []).push(n);
  for (let i = 0; i < layers.length; i++) layers[i] ??= [];
  const index = new Map<string, number>();
  layers.forEach((l) => l.forEach((n, i) => index.set(n, i)));
  for (let sweep = 0; sweep < 2; sweep++) {
    for (let li = 1; li < layers.length; li++) {
      const l = layers[li] ?? [];
      const bary = (n: string) => {
        const u = ups.get(n) ?? [];
        return u.length ? u.reduce((s, x) => s + (index.get(x) ?? 0), 0) / u.length : (index.get(n) ?? 0);
      };
      l.sort((a, b) => bary(a) - bary(b) || a.localeCompare(b));
      l.forEach((n, i) => index.set(n, i));
    }
  }
  const pos: DagLayout['pos'] = {};
  layers.forEach((l, li) => l.forEach((n, i) => (pos[n] = { layer: li, index: i })));
  return { pos, layers };
}
