/**
 * Unsaved drafts outside the staged parameter edits (P-3, docs/design/desktop-updater.md §3.8).
 *
 * Editors that hold typed-but-unsaved input in component state (the graph editor's new-node
 * form, a parameter field typed but not yet staged, the new-project dialog, an assistant
 * message being written or awaiting its reply) register it here with {@link useDraft}. The
 * unsaved-work reporter (`dirty.ts`) treats any registered draft like a staged edit, so the
 * desktop app defers an update that would restart the IDE and lose it.
 */
import { useEffect, useId } from 'react';
import { createStore } from '../lib/store';

/** Draft id → short description shown in the update deferral reason. */
export type Drafts = Record<string, string>;

export const drafts = createStore<Drafts>({});

export function setDraft(id: string, label: string | null): void {
  drafts.set((prev) => {
    if (label === null) {
      if (!(id in prev)) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    }
    return prev[id] === label ? prev : { ...prev, [id]: label };
  });
}

/** Register `label` as an unsaved draft of this component while it is non-null. */
export function useDraft(label: string | null): void {
  const id = useId();
  useEffect(() => {
    setDraft(id, label);
    return () => setDraft(id, null);
  }, [id, label]);
}
