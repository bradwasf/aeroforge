/**
 * Results inspector: for each analysis node valid for the viewed revision — values with units,
 * provenance class, solver identity, fidelity, wall time, warnings and validity-domain checks.
 * The service only returns results whose input key matches the revision (never stale values);
 * nodes without a fresh result show their state and why.
 */
import { useMemo, useState } from 'react';
import { useResults } from '../api/hooks';
import type { Quantity, ResultEntry } from '../api/types';
import { ErrorBanner, Loading, Provenance, QuantityText, StateTag, UnitPicker } from '../components/bits';
import { useCommands } from '../lib/commands';
import { formatDuration, formatNumber, prettyUnit, shortHash } from '../lib/format';
import { patch, useApp } from '../state/app';

function ArrayValue({ q }: { q: Quantity & { value: number[] } }) {
  const [open, setOpen] = useState(false);
  const v = q.value;
  const min = Math.min(...v);
  const max = Math.max(...v);
  return (
    <span className="stack" style={{ gap: 2 }}>
      <button className="btn ghost" style={{ height: 18, padding: 0 }} onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <span className="num">
          [{v.length}] {formatNumber(min, 4)} … {formatNumber(max, 4)}
        </span>
        <span className="dim"> {prettyUnit(q.unit)}</span>
      </button>
      {open && (
        <span className="mono faint" style={{ fontSize: 'var(--fs-xs)', whiteSpace: 'normal', overflowWrap: 'anywhere' }}>
          {v.map((x) => formatNumber(x, 6)).join(', ')}
        </span>
      )}
    </span>
  );
}

/** "± x unit" from the reported error bars, or an explicit "unquantified". */
function Uncertainty({ q }: { q: Quantity }) {
  const st = q.uncertainty_status ?? 'unquantified';
  const parts = [
    q.numerical_error != null ? `numerical ±${formatNumber(q.numerical_error, 3)} ${q.unit} (${q.numerical_error_method})` : 'numerical error: unquantified',
    q.model_uncertainty != null ? `model ±${formatNumber(q.model_uncertainty, 3)} ${q.unit} (${q.model_uncertainty_source})` : 'model uncertainty: unquantified',
    `validity: ${q.validity ?? 'unvalidated'}${q.validity_basis ? ` — ${q.validity_basis}` : ''}`,
  ].join('\n');
  const bound = q.total_uncertainty ?? (st === 'partial' ? (q.numerical_error ?? q.model_uncertainty) : null);
  return (
    <span className="hstack" title={parts}>
      {bound != null && !Array.isArray(q.value) ? (
        <span className="num dim">
          ±<QuantityText valueSi={bound} unit={q.unit} />
          {st === 'partial' && <span className="faint">*</span>}
        </span>
      ) : (
        <span className="faint" data-testid="unquantified">unquantified</span>
      )}
      <span className={`tag ${q.validity === 'validated' ? 'pv-validated' : 'faint'}`}>{q.validity === 'validated' ? 'valid.' : 'unval.'}</span>
    </span>
  );
}

function QuantityRow({ q }: { q: Quantity }) {
  return (
    <tr data-testid={`q-${q.path}`}>
      <td className="mono" title={q.path}>
        {q.path.replace(/^\//, '')}
      </td>
      <td className="num">{Array.isArray(q.value) ? <ArrayValue q={q as Quantity & { value: number[] }} /> : <QuantityText valueSi={q.value} unit={q.unit} />}</td>
      <td>{!Array.isArray(q.value) && <UnitPicker si={q.unit} />}</td>
      <td>
        <Uncertainty q={q} />
      </td>
      <td>
        <Provenance value={q.provenance} />
      </td>
    </tr>
  );
}

function validityText(v: Record<string, unknown>): string {
  if (typeof v.message === 'string') return v.message;
  return Object.entries(v)
    .map(([k, x]) => `${k}=${typeof x === 'object' ? JSON.stringify(x) : String(x)}`)
    .join(' ');
}

function NodeResult({ r }: { r: ResultEntry }) {
  const fresh = r.state === 'fresh' && r.quantities !== undefined;
  return (
    <section data-testid={`result-${r.node}`} aria-label={`Results of ${r.node}`}>
      <div className="section-head">
        {r.node}
        <span className="tools">
          <StateTag state={r.state} />
        </span>
      </div>
      {!fresh || r.outputs === null ? (
        <div className="empty" style={{ padding: '6px 8px' }}>
          No result for this revision ({r.state}).{' '}
          {r.reasons.length > 0 && <span className="mono">{r.reasons.map((x) => (x.paths.length ? `${x.kind}: ${x.paths.join(', ')}` : x.kind)).join('; ')}</span>}
          {r.detail && <span> {r.detail}</span>}
          {r.error != null && <pre className="mono err-text" style={{ whiteSpace: 'pre-wrap' }}>{typeof r.error === 'string' ? r.error : JSON.stringify(r.error, null, 2)}</pre>}
        </div>
      ) : (
        <>
          <dl className="props">
            <dt>provenance</dt>
            <dd>
              <Provenance value={r.provenance} long />
            </dd>
            <dt>solver</dt>
            <dd className="mono">{r.solver ? `${r.solver.id} ${r.solver.version}` : 'none (analytical)'}</dd>
            <dt>fidelity</dt>
            <dd>{r.fidelity ?? '—'}</dd>
            <dt>node type</dt>
            <dd className="mono">
              {r.node_type} v{r.node_version}
            </dd>
            <dt>wall time</dt>
            <dd className="num">{r.wall_time_s ? formatDuration(r.wall_time_s.value) : '—'}</dd>
            <dt>inputs hash</dt>
            <dd className="mono faint" title={r.input_hash ?? undefined}>
              {shortHash(r.input_hash, 16)}
            </dd>
            {r.seed != null && (
              <>
                <dt>seed</dt>
                <dd className="mono">{r.seed}</dd>
              </>
            )}
          </dl>
          {(r.warnings?.length ?? 0) > 0 && (
            <div className="banner warn" data-testid="warnings">
              <ul style={{ margin: 0, paddingLeft: 14 }}>
                {r.warnings!.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}
          {(r.validity?.length ?? 0) > 0 && (
            <div className="banner warn" data-testid="validity">
              <div>
                <b>Validity-domain checks</b>
                <ul style={{ margin: 0, paddingLeft: 14 }}>
                  {r.validity!.map((v, i) => (
                    <li key={i} className="mono">
                      {validityText(v)}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
          <table className="grid">
            <thead>
              <tr>
                <th>output</th>
                <th className="num">value</th>
                <th>unit</th>
                <th title="error bars (D-015): numerical error + model uncertainty; * partial">uncertainty</th>
                <th>prov.</th>
              </tr>
            </thead>
            <tbody>
              {r.quantities.map((q) => (
                <QuantityRow key={q.path} q={q} />
              ))}
              {r.quantities.length === 0 && (
                <tr>
                  <td colSpan={5} className="dim">
                    This node produced no numeric outputs.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}

export function Results() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const selection = useApp((s) => s.selection);
  const q = useResults(project, revision);
  const [showAll, setShowAll] = useState(false);
  useCommands(() => [{ id: 'view.results', title: 'Show results inspector', group: 'View', shortcut: 'Alt+I', run: () => patch({ right: 'results' }) }], []);
  const node = selection?.kind === 'node' ? selection.name : null;
  const list = useMemo(() => {
    const all = q.data?.results ?? [];
    if (node && !showAll) return all.filter((r) => r.node === node);
    return all;
  }, [q.data, node, showAll]);

  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="results" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  if (!q.data) return null;
  const freshCount = q.data.results.filter((r) => r.state === 'fresh').length;
  return (
    <div className="panel" data-testid="results">
      <div className="toolbar">
        <span className="dim">
          {freshCount}/{q.data.results.length} nodes have results for
        </span>
        <span className="mono" title={q.data.revision}>
          @{q.data.revision.slice(0, 7)}
        </span>
        {node && (
          <label className="hstack dim" style={{ marginLeft: 'auto' }}>
            <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> all nodes
          </label>
        )}
      </div>
      <div className="panel-body">
        {q.data.results.length === 0 && <div className="empty">The analysis graph is empty.</div>}
        {list.map((r) => (
          <NodeResult key={r.node} r={r} />
        ))}
      </div>
    </div>
  );
}
