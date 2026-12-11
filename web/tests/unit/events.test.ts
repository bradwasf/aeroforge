import { describe, expect, it } from 'vitest';
import { activeRun, clearLiveNodes, emptyLive, invalidationsFor, reduceEvent, type ServerEvent } from '../../src/state/events';

let seq = 0;
const ev = (type: string, data: Record<string, unknown> = {}, run_id: string | null = 'r1'): ServerEvent => ({
  seq: ++seq,
  ts: '2026-12-10T00:00:00Z',
  type,
  project: 'p',
  run_id,
  data,
});

describe('reduceEvent', () => {
  it('tracks node states and run progress through a run', () => {
    let s = emptyLive;
    s = reduceEvent(s, ev('run.started', { params: { revision: 'rev1', targets: null } }));
    expect(activeRun(s, 'p')?.revision).toBe('rev1');
    s = reduceEvent(s, ev('graph.stale', { node: 'a', revision: 'rev1', done: 0, total: 2 }));
    expect(s.nodes['p/rev1']?.a?.state).toBe('queued');
    s = reduceEvent(s, ev('graph.started', { node: 'a', revision: 'rev1', done: 0, total: 2 }));
    expect(s.nodes['p/rev1']?.a?.state).toBe('running');
    s = reduceEvent(s, ev('graph.finished', { node: 'a', revision: 'rev1', done: 1, total: 2 }));
    s = reduceEvent(s, ev('graph.failed', { node: 'b', revision: 'rev1', done: 2, total: 2, detail: { error: 'x' } }));
    expect(s.nodes['p/rev1']?.a?.state).toBe('fresh');
    expect(s.nodes['p/rev1']?.b?.state).toBe('failed');
    expect(s.nodes['p/rev1']?.b?.detail).toEqual({ error: 'x' });
    expect(s.runs.r1).toMatchObject({ done: 2, total: 2, state: 'running' });
    s = reduceEvent(s, ev('run.completed', { result: {}, error: null }));
    expect(s.runs.r1?.state).toBe('completed');
    expect(activeRun(s, 'p')).toBeNull();
  });

  it('is idempotent under replay (seq ≤ lastSeq ignored)', () => {
    const e = ev('graph.started', { node: 'a', revision: 'r' });
    const s1 = reduceEvent(emptyLive, e);
    expect(reduceEvent(s1, e)).toBe(s1);
  });

  it('records failures with error text and cancellations', () => {
    let s = reduceEvent(emptyLive, ev('run.started', {}, 'r2'));
    s = reduceEvent(s, ev('run.failed', { error: 'ValueError: bad' }, 'r2'));
    expect(s.runs.r2).toMatchObject({ state: 'failed', error: 'ValueError: bad' });
    s = reduceEvent(s, ev('run.started', {}, 'r3'));
    s = reduceEvent(s, ev('run.cancelled', {}, 'r3'));
    expect(s.runs.r3?.state).toBe('cancelled');
  });

  it('clears the overlay for a revision', () => {
    const s = reduceEvent(emptyLive, ev('graph.started', { node: 'a', revision: 'r' }));
    expect(clearLiveNodes(s, 'p', 'r').nodes).toEqual({});
    expect(clearLiveNodes(s, 'p', 'other')).toBe(s);
  });
});

describe('invalidationsFor', () => {
  it('maps events to cache prefixes', () => {
    expect(invalidationsFor(ev('project.created'))).toEqual(['projects', 'project:p']);
    expect(invalidationsFor(ev('run.completed'))).toContain('status:p');
    expect(invalidationsFor(ev('run.started'))).toEqual([]);
    expect(invalidationsFor(ev('revision.created'))).toContain('revisions:p');
    // the project list's revision count (D10)
    expect(invalidationsFor(ev('revision.created'))).toContain('projects');
    expect(invalidationsFor(ev('head.changed'))).toContain('projects');
  });
});

import { displayState } from '../../src/state/events';
describe('displayState', () => {
  it('overlays live run state on the server state', () => {
    expect(displayState('stale', undefined)).toBe('stale');
    expect(displayState('stale', 'running')).toBe('running');
    expect(displayState('fresh', 'queued')).toBe('fresh');
    expect(displayState('stale', 'queued')).toBe('stale');
    expect(displayState('stale', 'failed')).toBe('failed');
  });
});
