/**
 * Staged parameter edits and the commit / preview actions. Module state (not component state),
 * so Mod+Enter commits from anywhere, not only while the Parameters panel is shown
 * (verify/web D12). The Parameters panel renders this state.
 */
import { api } from '../api/client';
import { queryCache } from '../api/query';
import type { Edit, ImpactPreview } from '../api/types';
import { editValue } from '../lib/edits';
import type { Leaf } from '../lib/model';
import { createStore } from '../lib/store';
import { app, log, patch } from './app';

/** Staged edits: path → raw text the user typed (sent verbatim to the service). */
export interface Staged {
  project: string | null;
  base: string | null;
  edits: Record<string, { text: string; leaf: Leaf }>;
}
export const staged = createStore<Staged>({ project: null, base: null, edits: {} });

export interface EditUi {
  message: string;
  impact: ImpactPreview | null;
  error: Error | null;
  busy: boolean;
}
export const editUi = createStore<EditUi>({ message: '', impact: null, error: null, busy: false });

export function stageEdit(project: string, base: string, leaf: Leaf, text: string): void {
  staged.set((s) => {
    const fresh = s.project !== project || s.base !== base ? {} : s.edits;
    return { project, base, edits: { ...fresh, [leaf.path]: { text, leaf } } };
  });
}

export function unstage(path: string): void {
  staged.set((s) => {
    const e = { ...s.edits };
    delete e[path];
    return { ...s, edits: e };
  });
}

/** Staged edits of the current project, or null if none (or they belong to another project). */
function current(): { project: string; base: string; edits: Staged['edits'] } | null {
  const s = staged.get();
  if (!s.project || !s.base || s.project !== app.get().project || Object.keys(s.edits).length === 0) return null;
  return { project: s.project, base: s.base, edits: s.edits };
}

/** `enabled` for the commit/preview/discard commands. */
export function canCommit(): true | string {
  const s = staged.get();
  if (Object.keys(s.edits).length === 0) return 'no staged edits';
  if (s.project !== app.get().project) return 'the staged edits belong to another project';
  return true;
}

const toEdits = (edits: Staged['edits']): Edit[] => Object.entries(edits).map(([p, { text, leaf }]) => ({ op: 'replace', path: p, value: editValue(leaf, text) }));

export async function previewStaged(): Promise<void> {
  const c = current();
  if (!c || editUi.get().busy) return;
  editUi.set((u) => ({ ...u, busy: true, error: null }));
  try {
    const impact = await api.impactPreview(c.project, { edits: toEdits(c.edits), base: c.base });
    editUi.set((u) => ({ ...u, impact }));
  } catch (e) {
    editUi.set((u) => ({ ...u, impact: null, error: e instanceof Error ? e : new Error(String(e)) }));
  } finally {
    editUi.set((u) => ({ ...u, busy: false }));
  }
}

export async function commitStaged(): Promise<void> {
  const c = current();
  if (!c || editUi.get().busy) return;
  const { project, base, edits } = c;
  editUi.set((u) => ({ ...u, busy: true, error: null }));
  const msg = editUi.get().message.trim() || `edit ${Object.keys(edits).map((p) => p.split('/').slice(-2).join('/')).join(', ')}`;
  try {
    const res = await api.proposeChange(project, { edits: toEdits(edits), message: msg, base });
    const stale = Object.keys(res.impacted_nodes);
    log('info', project, `revision ${res.revision.id.slice(0, 7)} "${msg}" — ${res.changes.length} change(s), ${stale.length} node(s) stale${stale.length ? `: ${stale.join(', ')}` : ''}`);
    staged.set({ project: null, base: null, edits: {} });
    editUi.set((u) => ({ ...u, impact: null, message: '' }));
    // follow the new revision if it became the head, otherwise view it explicitly
    patch({ revision: res.revision.is_head ? null : res.revision.id });
    for (const k of ['projects', `revisions:${project}`, `model:${project}`, `status:${project}`, `results:${project}`, `constraints:${project}`, `project:${project}`])
      queryCache.invalidate(k);
  } catch (e) {
    editUi.set((u) => ({ ...u, error: e instanceof Error ? e : new Error(String(e)) }));
  } finally {
    editUi.set((u) => ({ ...u, busy: false }));
  }
}

export function discardStaged(): void {
  staged.set({ project: null, base: null, edits: {} });
  editUi.set((u) => ({ ...u, impact: null, error: null }));
}
