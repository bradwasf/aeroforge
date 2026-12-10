/** Runs: background analysis jobs of the project (service job list), with live progress. */
import { api } from '../api/client';
import { useRuns } from '../api/hooks';
import { ErrorBanner, Loading } from '../components/bits';
import { log, useApp } from '../state/app';

export function Runs() {
  const project = useApp((s) => s.project);
  const live = useApp((s) => s.live.runs);
  const q = useRuns(project);
  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="runs" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  const runs = [...(q.data ?? [])].sort((a, b) => b.created.localeCompare(a.created));
  return (
    <div className="panel-body" data-testid="runs">
      {runs.length === 0 && <div className="empty">No analysis runs in this service session.</div>}
      <table className="grid">
        <thead>
          <tr>
            <th>run</th>
            <th>state</th>
            <th className="num">progress</th>
            <th>targets</th>
            <th>actor</th>
            <th>started</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => {
            const l = live[r.id];
            const state = l?.state ?? r.state;
            const done = l?.done ?? Number(r.progress.done ?? 0);
            const total = l?.total ?? Number(r.progress.total ?? 0);
            const targets = Array.isArray(r.params.targets) ? (r.params.targets as string[]).join(', ') : 'all';
            return (
              <tr key={r.id}>
                <td className="mono">{r.id.slice(0, 8)}</td>
                <td className={state === 'completed' ? 'ok-text' : state === 'failed' ? 'err-text' : state === 'running' ? 'st-running' : 'dim'}>{state}</td>
                <td className="num">
                  {done}/{total}
                </td>
                <td className="mono">{targets}</td>
                <td>{r.actor}</td>
                <td className="mono dim">{r.created.slice(11, 19)}</td>
                <td>
                  {state === 'running' && (
                    <button
                      className="btn danger"
                      onClick={() =>
                        void api.cancelRun(r.id).catch((e: unknown) => log('error', project, `cancel failed: ${e instanceof Error ? e.message : String(e)}`))
                      }
                    >
                      Cancel
                    </button>
                  )}
                  {r.error && <span className="err-text mono">{r.error}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
