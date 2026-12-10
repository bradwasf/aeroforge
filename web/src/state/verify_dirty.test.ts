import { describe, expect, it } from 'vitest';
import { createStore } from '../lib/store';
import { startDirtyReporting } from './dirty';
import type { Staged } from './edit';

const leaf = { path: '/a', value: 1 } as unknown as Staged['edits'][string]['leaf'];

describe('unsaved-work reporting (desktop update deferral)', () => {
  it('reports when edits are staged and when they are cleared, and refreshes while dirty', () => {
    const store = createStore<Staged>({ project: null, base: null, edits: {} });
    const calls: [string, boolean, string | null][] = [];
    let tick: () => void = () => {};
    const stop = startDirtyReporting(store, async (id, d, detail) => void calls.push([id, d, detail]), 'tab-12345678', (fn) => {
      tick = fn;
      return () => {};
    });
    tick();
    expect(calls).toEqual([]); // clean: nothing sent
    store.set({ project: 'p', base: 'b', edits: { '/a': { text: '1', leaf } } });
    expect(calls).toEqual([['tab-12345678', true, '1 staged parameter edit']]);
    tick();
    expect(calls).toHaveLength(2); // refreshed so the report does not expire
    store.set({ project: 'p', base: 'b', edits: {} });
    expect(calls.at(-1)).toEqual(['tab-12345678', false, null]);
    tick();
    expect(calls).toHaveLength(3);
    stop();
  });
  it('never throws when the service is unreachable', async () => {
    const store = createStore<Staged>({ project: null, base: null, edits: {} });
    startDirtyReporting(store, () => Promise.reject(new Error('down')), 'tab-12345678', () => () => {});
    expect(() => store.set({ project: 'p', base: 'b', edits: { '/a': { text: '1', leaf } } })).not.toThrow();
  });
});
