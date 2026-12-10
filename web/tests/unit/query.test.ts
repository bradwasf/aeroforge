import { describe, expect, it, vi } from 'vitest';
import { QueryCache } from '../../src/api/query';

const tick = () => new Promise((r) => setTimeout(r, 0));

describe('QueryCache', () => {
  it('dedupes concurrent fetches and caches success', async () => {
    const c = new QueryCache();
    const f = vi.fn(async () => 42);
    await Promise.all([c.fetch('a', f), c.fetch('a', f)]);
    expect(f).toHaveBeenCalledTimes(1);
    expect(c.get('a')).toEqual({ status: 'success', data: 42 });
    await c.fetch('a', f);
    expect(f).toHaveBeenCalledTimes(1);
  });

  it('invalidates by prefix and refetches subscribed keys only', async () => {
    const c = new QueryCache();
    let n = 0;
    const f = vi.fn(async () => ++n);
    const g = vi.fn(async () => 'x');
    await c.fetch('model:p1:r1', f);
    await c.fetch('model:p10:r1', g);
    const unsub = c.subscribe('model:p1:r1', () => {});
    c.invalidate('model:p1');
    await tick();
    expect(f).toHaveBeenCalledTimes(2);
    expect(g).toHaveBeenCalledTimes(1); // "model:p10" is not under prefix "model:p1"
    expect(c.get('model:p1:r1').data).toBe(2);
    unsub();
  });

  it('keeps previous data on error and drops superseded responses', async () => {
    const c = new QueryCache();
    await c.fetch('k', async () => 'old');
    let resolveSlow!: (v: string) => void;
    const slow = c.fetch('k', () => new Promise<string>((r) => (resolveSlow = r)), true);
    await c.fetch('k', async () => 'new', true);
    resolveSlow('late');
    await slow;
    expect(c.get('k').data).toBe('new');
    await c.fetch('k', async () => {
      throw new Error('boom');
    }, true);
    const s = c.get('k');
    expect(s.status).toBe('error');
    expect(s.data).toBe('new');
  });

  it('setData overrides an in-flight fetch', async () => {
    const c = new QueryCache();
    let res!: (v: number) => void;
    const p = c.fetch('k', () => new Promise<number>((r) => (res = r)));
    c.setData('k', 7);
    res(1);
    await p;
    expect(c.get('k').data).toBe(7);
  });
});
