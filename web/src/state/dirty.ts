/**
 * Unsaved-work reporting for update deferral (docs/design/desktop-updater.md §3.8).
 *
 * Staged, uncommitted parameter edits and the drafts editors register (`drafts.ts`: graph
 * editor form, unstaged parameter text, new-project dialog, assistant message) exist only in
 * this tab. While there are any, the tab tells the service (`PUT /api/activity/clients/{id}`,
 * refreshed every 30 s; the service forgets a report after 120 s), so the desktop app does not
 * install an update that would restart the IDE and lose them. Failures are ignored: reporting
 * must never disturb editing.
 */
import { api } from '../api/client';
import type { Store } from '../lib/store';
import { drafts as draftStore, type Drafts } from './drafts';
import { staged, type Staged } from './edit';

export const REFRESH_MS = 30_000;

type Put = (clientId: string, dirty: boolean, detail: string | null) => Promise<unknown>;

function newClientId(): string {
  const c = globalThis.crypto;
  return c?.randomUUID ? c.randomUUID() : `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** Start reporting; returns a stop function. Parameters exist for tests. */
export function startDirtyReporting(
  store: Store<Staged> = staged,
  put: Put = (id, d, detail) => api.reportClientState(id, d, detail),
  clientId: string = newClientId(),
  schedule: (fn: () => void, ms: number) => () => void = (fn, ms) => {
    const t = setInterval(fn, ms);
    return () => clearInterval(t);
  },
  drafts: Store<Drafts> = draftStore,
): () => void {
  let last: string | null = null;
  const describe = (): string | null => {
    const n = Object.keys(store.get().edits).length;
    const parts = n > 0 ? [`${n} staged parameter edit${n === 1 ? '' : 's'}`] : [];
    parts.push(...[...new Set(Object.values(drafts.get()))].sort());
    return parts.length ? parts.join('; ').slice(0, 200) : null;
  };
  const send = (detail: string | null) => {
    put(clientId, detail !== null, detail).catch(() => {});
  };
  const changed = () => {
    const now = describe();
    if (now !== last) {
      last = now;
      send(now);
    }
  };
  const unsubscribe = [store.subscribe(changed), drafts.subscribe(changed)];
  const cancel = schedule(() => {
    if (last !== null) send(last);
  }, REFRESH_MS);
  return () => {
    for (const u of unsubscribe) u();
    cancel();
  };
}
