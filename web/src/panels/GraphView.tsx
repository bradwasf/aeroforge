/**
 * Analysis graph: nodes coloured by state (server status, overlaid with live run events),
 * staleness reasons, run selected / run all / cancel.
 */
import { useMemo, useState } from 'react';
import { GraphEditor } from './GraphEditor';
import { api } from '../api/client';
import { useStatus } from '../api/hooks';
import { queryCache } from '../api/query';
import type { GraphNodeStatus } from '../api/types';
import { ErrorBanner, Loading, Provenance, StateTag, Unavailable } from '../components/bits';
import { useCommands } from '../lib/commands';
import { layoutDag } from '../lib/dag';
import { app, log, patch, useApp } from '../state/app';
import { activeRun, displayState } from '../state/events';

const W = 168;
const H = 44;
const GX = 64;
const GY = 18;

export async function runNodes(targets: string[] | null): Promise<void> {
  const { project, revision } = app.get();
  if (!project) return;
  try {
    const run = await api.runAnalyses(project, { revision, targets });
    log('info', project, `run ${run.id.slice(0, 8)} started (${targets ? targets.join(', ') : 'all nodes'})`);
    queryCache.invalidate(`runs:${project}`);
  } catch (e) {
    log('error', project, `run failed to start: ${e instanceof Error ? e.message : String(e)}`);
  }
}

export async function cancelActive(): Promise<void> {
  const { project, live } = app.get();
  if (!project) return;
  const r = activeRun(live, project);
  if (!r) return;
  try {
    await api.cancelRun(r.runId);
    log('warn', project, `cancel requested for run ${r.runId.slice(0, 8)}`);
  } catch (e) {
    log('error', project, `cancel failed: ${e instanceof Error ? e.message : String(e)}`);
  }
}

function reasonText(n: GraphNodeStatus): string {
  if (n.reasons.length === 0) return n.detail;
  return n.reasons.map((r) => (r.paths.length ? `${r.kind}: ${r.paths.join(', ')}` : r.detail ? `${r.kind}: ${r.detail}` : r.kind)).join('\n');
}

export function GraphView() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const q = useStatus(project, revision);
  const selected = useApp((s) => (s.selection?.kind === 'node' ? s.selection.name : null));
  const liveKey = project && q.data ? `${project}/${q.data.revision}` : '';
  const live = useApp((s) => s.live.nodes[liveKey]);
  const run = useApp((s) => (project ? activeRun(s.live, project) : null));

  const [editing, setEditing] = useState(false);
  const layout = useMemo(() => (q.data ? layoutDag(q.data.nodes.map((n) => n.node), q.data.edges) : null), [q.data]);

  useCommands(
    () => [
      { id: 'graph.runAll', title: 'Run all analyses', group: 'Analysis', shortcut: 'Mod+Shift+Enter', global: true, run: () => runNodes(null) },
      {
        id: 'graph.runSelected',
        title: 'Run selected analysis (and upstream)',
        group: 'Analysis',
        shortcut: 'Mod+R',
        global: true,
        enabled: () => (app.get().selection?.kind === 'node' ? true : 'select an analysis node first'),
        run: () => {
          const s = app.get().selection;
          if (s?.kind === 'node') return runNodes([s.name]);
        },
      },
      {
        id: 'graph.cancel',
        title: 'Cancel running analyses',
        group: 'Analysis',
        shortcut: 'Mod+.',
        global: true,
        enabled: () => (app.get().project && activeRun(app.get().live, app.get().project as string) ? true : 'nothing is running'),
        run: cancelActive,
      },
      { id: 'graph.edit', title: 'Edit analysis graph…', group: 'Analysis', enabled: () => (app.get().project ? true : 'no project'), run: () => setEditing(true) },
      { id: 'view.graph', title: 'Show analysis graph', group: 'View', shortcut: 'Alt+2', run: () => patch({ center: 'graph' }) },
    ],
    [],
  );

  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="graph status" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  if (!q.data || !layout) return null;
  const editor = editing && <GraphEditor project={project} onClose={() => setEditing(false)} />;
  if (q.data.nodes.length === 0)
    return (
      <>
        <Unavailable title="This project has no analysis graph" capability="graph definition (project graph.json)">
          Create the project with a graph template, or add analysis nodes from the node types installed in the service.
          <div style={{ marginTop: 8 }}>
            <button className="btn" onClick={() => setEditing(true)} data-testid="edit-graph">
              Edit graph…
            </button>
          </div>
        </Unavailable>
        {editor}
      </>
    );

  const nodes = new Map(q.data.nodes.map((n) => [n.node, n]));
  const width = layout.layers.length * (W + GX) + GX;
  const height = Math.max(...layout.layers.map((l) => l.length), 1) * (H + GY) + GY * 2;
  const at = (name: string) => {
    const p = layout.pos[name];
    return p ? { x: GX / 2 + p.layer * (W + GX), y: GY + p.index * (H + GY) } : { x: 0, y: 0 };
  };
  const sel = selected ? nodes.get(selected) : undefined;
  const counts: Record<string, number> = {};
  for (const n of q.data.nodes) {
    const ds = displayState(n.state, live?.[n.node]?.state);
    counts[ds] = (counts[ds] ?? 0) + 1;
  }

  return (
    <div className="panel" data-testid="graph-view">
      <div className="toolbar">
        <button className="btn primary" onClick={() => void runNodes(null)} disabled={!!run} data-testid="run-all" title="Run all (⇧⌘↵)">
          Run all
        </button>
        <button className="btn" onClick={() => sel && void runNodes([sel.node])} disabled={!sel || !!run} data-testid="run-selected" title="Run selected (⌘R)">
          Run selected
        </button>
        <button className="btn danger" onClick={() => void cancelActive()} disabled={!run} data-testid="cancel-run" title="Cancel (⌘.)">
          Cancel
        </button>
        {run && (
          <span className="pill st-running" data-testid="run-progress">
            <span className="dot" /> running {run.done}/{run.total}
          </span>
        )}
        <span className="grow" style={{ flex: 1 }} />
        {Object.entries(counts).map(([k, v]) => (
          <span key={k} className={`pill st-${k}`} data-testid={`count-${k}`}>
            <span className="dot" />
            {v} {k}
          </span>
        ))}
        <span className="faint mono" title={q.data.revision}>
          @{q.data.revision.slice(0, 7)}
        </span>
        <button className="btn ghost" onClick={() => setEditing(true)} data-testid="edit-graph">
          Edit graph…
        </button>
      </div>
      {editor}
      <div className="split split-row" style={{ flex: 1, minHeight: 0 }}>
        <div className="pane" style={{ flex: 1, overflow: 'auto' }}>
          <svg className="graph-svg" width={width} height={height} role="group" aria-label="Analysis graph" style={{ minWidth: width, minHeight: height }}>
            <defs>
              <marker id="arrow" viewBox="0 0 8 8" refX="8" refY="4" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0,0 L8,4 L0,8 z" fill="var(--line-strong)" />
              </marker>
            </defs>
            {q.data.edges.map((e) => {
              const a = at(e.from);
              const b = at(e.to);
              const x1 = a.x + W;
              const y1 = a.y + H / 2;
              const x2 = b.x;
              const y2 = b.y + H / 2;
              const mx = (x1 + x2) / 2;
              return <path key={`${e.from}-${e.to}-${e.role}`} className="edge" d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} markerEnd="url(#arrow)" />;
            })}
            {q.data.nodes.map((n) => {
              const p = at(n.node);
              const ds = displayState(n.state, live?.[n.node]?.state);
              const select = () => patch({ selection: { kind: 'node', name: n.node } });
              return (
                <g
                  key={n.node}
                  className={`node st-${ds}${ds === 'running' ? ' running' : ''}${selected === n.node ? ' selected' : ''}`}
                  transform={`translate(${p.x},${p.y})`}
                  tabIndex={0}
                  role="button"
                  aria-pressed={selected === n.node}
                  aria-label={`${n.node}: ${ds}`}
                  data-testid={`node-${n.node}`}
                  data-state={ds}
                  onClick={select}
                  onDoubleClick={() => patch({ selection: { kind: 'node', name: n.node }, right: 'results' })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      select();
                      e.preventDefault();
                    }
                  }}
                  style={{ cursor: 'pointer' }}
                >
                  <title>{`${n.node} (${n.node_type})\nstate: ${ds}\n${reasonText(n)}`}</title>
                  <rect width={W} height={H} rx={4} />
                  <circle cx={10} cy={12} r={4} fill="currentColor" />
                  <text x={20} y={16}>
                    {n.node.length > 20 ? n.node.slice(0, 19) + '…' : n.node}
                  </text>
                  <text x={10} y={33} className="sub">
                    {ds} · {n.node_type.length > 18 ? n.node_type.slice(0, 17) + '…' : n.node_type}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
        {sel && (
          <div className="pane" style={{ width: 300, flex: 'none', borderLeft: '1px solid var(--line)', overflow: 'auto' }} data-testid="node-detail">
            <div className="section-head">{sel.node}</div>
            <dl className="props">
              <dt>state</dt>
              <dd>
                <StateTag state={displayState(sel.state, live?.[sel.node]?.state)} />
              </dd>
              <dt>type</dt>
              <dd className="mono">
                {sel.node_type}
                {sel.node_version && <span className="faint"> v{sel.node_version}</span>}
              </dd>
              <dt>provenance</dt>
              <dd>
                <Provenance value={sel.provenance} long />
              </dd>
              <dt>fidelity</dt>
              <dd>{sel.fidelity ?? '—'}</dd>
              <dt>solver</dt>
              <dd className="mono">
                {sel.solver ? `${sel.solver.id} ${sel.solver.version}` : (sel.solver_capability ?? 'none (analytical)')}
              </dd>
              <dt>inputs</dt>
              <dd className="mono">
                {Object.entries(sel.needs)
                  .map(([role, up]) => (role === up ? up : `${role}←${up}`))
                  .join(', ') || '—'}
              </dd>
              <dt>key</dt>
              <dd className="mono faint" title={sel.key ?? ''}>
                {sel.key ? sel.key.slice(0, 16) : '—'}
              </dd>
            </dl>
            {(sel.reasons.length > 0 || sel.detail) && (
              <>
                <div className="section-head">Why {sel.state}</div>
                <ul className="list" data-testid="stale-reasons">
                  {sel.reasons.map((r, i) => (
                    <li key={i} className="row" style={{ whiteSpace: 'normal', alignItems: 'flex-start', padding: '3px 8px' }}>
                      <span className="tag st-stale">{r.kind}</span>
                      <span className="mono" style={{ fontSize: 'var(--fs-sm)', overflowWrap: 'anywhere' }}>
                        {r.paths.length ? r.paths.join(', ') : r.detail}
                      </span>
                    </li>
                  ))}
                  {sel.detail && (
                    <li className="row dim" style={{ whiteSpace: 'normal' }}>
                      {sel.detail}
                    </li>
                  )}
                </ul>
              </>
            )}
            {sel.error != null && (
              <>
                <div className="section-head">Failure</div>
                <pre className="mono err-text" style={{ whiteSpace: 'pre-wrap', margin: 0, padding: 8, fontSize: 'var(--fs-sm)' }}>
                  {typeof sel.error === 'string' ? sel.error : JSON.stringify(sel.error, null, 2)}
                </pre>
              </>
            )}
            {live?.[sel.node]?.detail && Object.keys(live[sel.node]!.detail).length > 0 && (
              <>
                <div className="section-head">Last event detail</div>
                <pre className="mono" style={{ whiteSpace: 'pre-wrap', margin: 0, padding: 8, fontSize: 'var(--fs-xs)' }}>
                  {JSON.stringify(live[sel.node]!.detail, null, 2)}
                </pre>
              </>
            )}
            <div style={{ padding: 8 }} className="hstack">
              <button className="btn" onClick={() => void runNodes([sel.node])} disabled={!!run}>
                Run this
              </button>
              <button className="btn" onClick={() => patch({ right: 'results' })}>
                Results →
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
