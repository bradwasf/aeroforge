/**
 * Tiny server-state cache (no dependency). Each query has a string key; `useQuery` subscribes
 * a component, fetches on first use, dedupes concurrent fetches and refetches when the key is
 * invalidated (e.g. by a WebSocket event). Keys are hierarchical, colon-separated:
 * `projects`, `revisions:<project>`, `model:<project>:<rev>` — `invalidate('model:p1')` drops
 * every key with that prefix.
 */
import { useEffect, useSyncExternalStore } from 'react';

export type QueryState<T> =
  | { status: 'idle' | 'loading'; data?: T; error?: undefined }
  | { status: 'success'; data: T; error?: undefined }
  | { status: 'error'; data?: T; error: Error };

interface Entry {
  state: QueryState<unknown>;
  promise?: Promise<void>;
  fetcher?: () => Promise<unknown>;
  stale: boolean;
  gen: number;
}

export class QueryCache {
  private entries = new Map<string, Entry>();
  private subs = new Map<string, Set<() => void>>();

  private entry(key: string): Entry {
    let e = this.entries.get(key);
    if (!e) {
      e = { state: { status: 'idle' }, stale: true, gen: 0 };
      this.entries.set(key, e);
    }
    return e;
  }

  get<T>(key: string): QueryState<T> {
    return this.entry(key).state as QueryState<T>;
  }

  subscribe(key: string, fn: () => void): () => void {
    let s = this.subs.get(key);
    if (!s) this.subs.set(key, (s = new Set()));
    s.add(fn);
    return () => s.delete(fn);
  }

  private notify(key: string) {
    for (const fn of [...(this.subs.get(key) ?? [])]) fn();
  }

  /** Store data the caller already has (e.g. a mutation's response); drops in-flight fetches. */
  set<T>(key: string, data: T): void {
    const e = this.entry(key);
    e.gen++;
    e.promise = undefined;
    e.state = { status: 'success', data };
    e.stale = false;
    this.notify(key);
  }

  /** Fetch if stale (or forced); concurrent calls share one request. Stale responses are dropped. */
  fetch<T>(key: string, fetcher: () => Promise<T>, force = false): Promise<void> {
    const e = this.entry(key);
    e.fetcher = fetcher;
    if (e.promise && !force) return e.promise;
    if (!e.stale && !force && e.state.status === 'success') return Promise.resolve();
    const gen = ++e.gen;
    e.state = { ...e.state, status: e.state.status === 'success' ? 'success' : 'loading' } as QueryState<unknown>;
    if (e.state.status === 'loading') this.notify(key);
    const p = fetcher().then(
      (data) => {
        if (gen !== e.gen) return;
        e.state = { status: 'success', data };
        e.stale = false;
      },
      (err: unknown) => {
        if (gen !== e.gen) return;
        e.state = { status: 'error', data: e.state.data, error: err instanceof Error ? err : new Error(String(err)) };
        e.stale = false;
      },
    );
    e.promise = p.finally(() => {
      if (e.promise === wrapped) e.promise = undefined;
      this.notify(key);
    });
    const wrapped = e.promise;
    return wrapped;
  }

  /**
   * Mark all keys with `prefix` stale and refetch those that have subscribers; the returned
   * promise settles when those refetches have.
   */
  invalidate(prefix: string): Promise<void> {
    const pending: Promise<void>[] = [];
    for (const [key, e] of this.entries) {
      if (key !== prefix && !key.startsWith(prefix + ':')) continue;
      e.stale = true;
      e.promise = undefined;
      if ((this.subs.get(key)?.size ?? 0) > 0 && e.fetcher) pending.push(this.fetch(key, e.fetcher, true));
    }
    return Promise.all(pending).then(() => undefined);
  }

  /** Mark every key stale and refetch the subscribed ones (full resync from the service). */
  invalidateAll(): Promise<void> {
    const prefixes = new Set([...this.entries.keys()].map((k) => k.split(':')[0]!));
    return Promise.all([...prefixes].map((p) => this.invalidate(p))).then(() => undefined);
  }

  /** Write data directly (after a mutation returned the new value). */
  setData<T>(key: string, data: T): void {
    const e = this.entry(key);
    e.gen++;
    e.state = { status: 'success', data };
    e.stale = false;
    e.promise = undefined;
    this.notify(key);
  }

  clear(): void {
    this.entries.clear();
  }
}

export const queryCache = new QueryCache();

/** Subscribe to `key`; pass `null` to disable (e.g. while a selection is missing). */
export function useQuery<T>(key: string | null, fetcher: () => Promise<T>): QueryState<T> {
  const k = key ?? '__disabled__';
  const state = useSyncExternalStore(
    (fn) => queryCache.subscribe(k, fn),
    () => queryCache.get<T>(k),
  );
  useEffect(() => {
    if (key === null) return;
    void queryCache.fetch(key, fetcher);
    // fetcher identity changes every render; the key captures its inputs
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return key === null ? { status: 'idle' } : state;
}
