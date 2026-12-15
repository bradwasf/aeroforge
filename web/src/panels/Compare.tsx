/** Revision comparison: model diff, invalidated nodes, result deltas and constraint changes. */
import { useMemo, useState } from 'react';
import { api } from '../api/client';
import { useRevisions } from '../api/hooks';
import { useQuery } from '../api/query';
import type { OutputDelta, RevisionInfo } from '../api/types';
import { ErrorBanner, Loading, Provenance, QuantityText } from '../components/bits';
import { useCommands } from '../lib/commands';
import { formatNumber, formatPercent, shortHash } from '../lib/format';
import { app, patch, useApp } from '../state/app';

function RevSelect({ value, onChange, revs, label }: { value: string | null; onChange: (v: string) => void; revs: RevisionInfo[]; label: string }) {
  return (
    <label className="hstack">
      {label}
      <select className="select mono" value={value ?? ''} onChange={(e) => onChange(e.target.value)} data-testid={`compare-${label}`}>
        <option value="" disabled>
          choose…
        </option>
        {revs.map((r) => (
          <option key={r.id} value={r.id}>
            {shortHash(r.id, 7)} {r.is_head ? '(HEAD) ' : ''}
            {r.message.slice(0, 40)}
          </option>
        ))}
      </select>
    </label>
  );
}

function fmtVal(v: unknown, unit: string | null) {
  if (typeof v === 'number') return unit ? <QuantityText valueSi={v} unit={unit} /> : <span className="num">{formatNumber(v)}</span>;
  if (v === undefined || v === null) return <span className="faint">—</span>;
  return <span className="mono">{JSON.stringify(v)}</span>;
}

function RelativeChange({ o }: { o: OutputDelta }) {
  switch (o.rel_delta_reason) {
    case 'within_resolution':
      return (
        <span className="dim">
          Unresolved
          {o.rel_delta_floor != null && o.unit && (
            <> (|A| ≤ <QuantityText valueSi={o.rel_delta_floor} unit={o.unit} />)</>
          )}
        </span>
      );
    case 'zero_baseline':
      return <span className="dim">Undefined (A = 0)</span>;
    case 'overflow':
      return <span className="dim">Ratio overflow</span>;
    default:
      return formatPercent(o.rel_delta ?? null);
  }
}

export function DeltaRow({ node, o }: { node: string; o: OutputDelta }) {
  const scalar = typeof o.a === 'number' && typeof o.b === 'number';
  return (
    <tr>
      <td className="mono">{node}</td>
      <td className="mono">{o.path.replace(/^\//, '')}</td>
      <td className="num">{scalar || o.a === null ? fmtVal(o.a ?? undefined, o.unit) : <span className="faint">array[{(o.a as number[]).length}]</span>}</td>
      <td className="num">{scalar || o.b === null ? fmtVal(o.b ?? undefined, o.unit) : <span className="faint">array[{(o.b as number[]).length}]</span>}</td>
      <td className="num">
        {typeof o.delta === 'number' && o.unit ? <QuantityText valueSi={o.delta} unit={o.unit} /> : o.max_abs_delta != null && o.unit ? <>max |Δ| <QuantityText valueSi={o.max_abs_delta} unit={o.unit} /></> : <span className="faint">—</span>}
      </td>
      <td className="num"><RelativeChange o={o} /></td>
      <td>
        <Provenance value={o.provenance_b ?? o.provenance_a} />
      </td>
    </tr>
  );
}

export function Compare() {
  const project = useApp((s) => s.project);
  const cmp = useApp((s) => s.compare);
  const revs = useRevisions(project);
  const sorted = useMemo(() => [...(revs.data ?? [])].sort((a, b) => b.timestamp.localeCompare(a.timestamp)), [revs.data]);
  const head = sorted.find((r) => r.is_head);
  const a = cmp.a ?? (head ? (head.parent ?? null) : null);
  const b = cmp.b ?? head?.id ?? null;
  const [onlyChanged, setOnlyChanged] = useState(true);
  const q = useQuery(project && a && b && a !== b ? `compare:${project}:${a}:${b}` : null, () => api.compare(project as string, a as string, b as string));
  useCommands(
    () => [
      {
        id: 'compare.swap',
        title: 'Swap compared revisions',
        group: 'Compare',
        run: () => patch({ compare: { a: b, b: a } }),
        enabled: () => (app.get().project ? true : 'no project'),
      },
    ],
    [a, b],
  );
  if (!project) return <div className="empty">Select a project.</div>;
  if (revs.status === 'loading' && !revs.data) return <Loading what="revisions" />;
  if (sorted.length < 2) return <div className="empty">Comparison needs at least two revisions. Edit a parameter and commit to create one.</div>;
  const d = q.data;
  return (
    <div className="panel" data-testid="compare">
      <div className="toolbar">
        <RevSelect label="A" value={a} revs={sorted} onChange={(v) => patch({ compare: { a: v, b } })} />
        <button className="btn ghost icon" title="swap" onClick={() => patch({ compare: { a: b, b: a } })} aria-label="Swap A and B">
          ⇄
        </button>
        <RevSelect label="B" value={b} revs={sorted} onChange={(v) => patch({ compare: { a, b: v } })} />
        <label className="hstack dim">
          <input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} /> only changed outputs
        </label>
      </div>
      <div className="panel-body">
        {a === b && <div className="empty">A and B are the same revision.</div>}
        {q.status === 'loading' && !d && <Loading what="comparison" />}
        {q.error && <ErrorBanner error={q.error} />}
        {d && (
          <>
            <div className="section-head">Model changes ({d.changes.length})</div>
            <table className="grid" data-testid="model-diff">
              <thead>
                <tr>
                  <th>path</th>
                  <th>op</th>
                  <th className="num">A</th>
                  <th className="num">B</th>
                </tr>
              </thead>
              <tbody>
                {d.changes.map((c, i) => (
                  <tr key={i}>
                    <td className="mono">{c.path}</td>
                    <td className={c.kind === 'added' ? 'diff-add' : c.kind === 'removed' ? 'diff-del' : 'diff-chg'}>{c.kind}</td>
                    <td className="num">{fmtVal(c.old, c.unit)}</td>
                    <td className="num">{fmtVal(c.new, c.unit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="section-head">Invalidated analyses ({Object.keys(d.invalidated).length})</div>
            <ul className="list">
              {Object.entries(d.invalidated).map(([n, rs]) => (
                <li key={n} className="row" style={{ whiteSpace: 'normal' }}>
                  <span className="mono st-stale">{n}</span>
                  <span className="dim mono" style={{ fontSize: 'var(--fs-sm)' }}>
                    {rs.map((r) => (r.paths.length ? `${r.kind}: ${r.paths.join(', ')}` : r.kind)).join('; ')}
                  </span>
                </li>
              ))}
            </ul>
            <div className="section-head">Result deltas (B − A)</div>
            <table className="grid" data-testid="result-deltas">
              <thead>
                <tr>
                  <th>node</th>
                  <th>output</th>
                  <th className="num">A</th>
                  <th className="num">B</th>
                  <th className="num">Δ</th>
                  <th className="num">Δ/|A|</th>
                  <th>prov.</th>
                </tr>
              </thead>
              <tbody>
                {d.result_deltas.flatMap((n) => {
                  const rows = n.outputs.filter((o) => !onlyChanged || (o.delta !== 0 && !(Array.isArray(o.delta) && o.max_abs_delta === 0)));
                  if (n.outputs.length === 0)
                    return [
                      <tr key={n.node}>
                        <td className="mono">{n.node}</td>
                        <td colSpan={6} className="dim">
                          A: {n.state_a}, B: {n.state_b} — a comparison needs fresh results for both revisions
                        </td>
                      </tr>,
                    ];
                  return rows.map((o) => <DeltaRow key={`${n.node}${o.path}`} node={n.node} o={o} />);
                })}
              </tbody>
            </table>
            {d.constraints.length > 0 && (
              <>
                <div className="section-head">Constraint margins</div>
                <table className="grid" data-testid="constraint-deltas">
                  <thead>
                    <tr>
                      <th>constraint</th>
                      <th>A</th>
                      <th>B</th>
                      <th className="num">margin A</th>
                      <th className="num">margin B</th>
                      <th className="num">Δ margin</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.constraints.map((c) => (
                      <tr key={c.id}>
                        <td className="mono">{c.id}</td>
                        <td className={`cs-${c.status_a ?? 'none'}`}>{c.status_a ?? '—'}</td>
                        <td className={`cs-${c.status_b ?? 'none'}`}>{c.status_b ?? '—'}</td>
                        <td className="num">{fmtVal(c.margin_a ?? undefined, c.unit)}</td>
                        <td className="num">{fmtVal(c.margin_b ?? undefined, c.unit)}</td>
                        <td className="num">{fmtVal(c.margin_delta, c.unit)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
