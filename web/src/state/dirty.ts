/**
 * Unsaved-work reporting for update deferral (docs/design/desktop-updater.md §3.8).
 *
 * Staged, uncommitted parameter edits exist only in this tab. While there are any, the tab
 * tells the service (`PUT /api/activity/clients/{id}`, refreshed every 30 s; the service
 * forgets a report after 120 s), so the desktop app does not install an update that would
 * restart the IDE and lose them. Failures are ignored: reporting must never disturb editing.
 */
import { api } from '../api/client';
import type { Store } from '../lib/store';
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
): () => void {
  let dirty = false;
  const count = () => Object.keys(store.get().edits).length;
  const send = () => {
    const n = count();
    put(clientId, n > 0, n > 0 ? `${n} staged parameter edit${n === 1 ? '' : 's'}` : null).catch(() => {});
  };
  const unsubscribe = store.subscribe(() => {
    const now = count() > 0;
    if (now !== dirty) {
      dirty = now;
      send();
    }
  });
  const cancel = schedule(() => {
    if (dirty) send();
  }, REFRESH_MS);
  return () => {
    unsubscribe();
    cancel();
  };
}
