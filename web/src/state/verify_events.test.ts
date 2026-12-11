/**
 * Independent verification (verify/web) of event → cache invalidation (src/state/events.ts).
 *
 * Expectation (fixed before running):
 *  E-E1 Every displayed server value is refetched when an event changes it. The Explorer's
 *       project list shows `revision_count` (GET /api/projects), so a revision event must
 *       invalidate the `projects` key as well as the per-project keys.
 *  E-E2 Run/graph events invalidate status and results of the project (authoritative refetch).
 */
import { describe, expect, it } from 'vitest';
import { invalidationsFor, type ServerEvent } from './events';

const ev = (type: string): ServerEvent => ({ seq: 1, ts: '', type, project: 'p1', run_id: 'r1', data: {} });

describe('event invalidations', () => {
  it('E-E2: run end refetches status and results', () => {
    expect(invalidationsFor(ev('run.completed'))).toEqual(expect.arrayContaining(['status:p1', 'results:p1']));
    expect(invalidationsFor(ev('graph.finished'))).toContain('results:p1');
  });
  it('E-E1: revision events refetch the model, revisions and status', () => {
    expect(invalidationsFor(ev('revision.created'))).toEqual(expect.arrayContaining(['revisions:p1', 'model:p1', 'status:p1']));
  });
  it('defect D10 (fixed): revision events do not refetch the project list, so its "N rev" count goes stale', () => {
    expect(invalidationsFor(ev('revision.created'))).toContain('projects');
  });
});
