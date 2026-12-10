/**
 * Requirements & compliance: requirement → constraint → analysis output → value and signed
 * margin (≥ 0 satisfied), evaluated by the service on fresh results only. Missing or stale
 * inputs give "unknown", never a number.
 */
import { useConstraints } from '../api/hooks';
import { ErrorBanner, Loading, Provenance, QuantityText } from '../components/bits';
import { useCommands } from '../lib/commands';
import { formatNumber, prettyUnit } from '../lib/format';
import { patch, useApp } from '../state/app';

function Target({ t }: { t: unknown }) {
  if (t && typeof t === 'object' && 'value' in t && 'unit' in t) {
    const q = t as { value: number; unit: string };
    return <QuantityText valueSi={q.value} unit={q.unit} />;
  }
  if (typeof t === 'number') return <span className="num">{formatNumber(t)}</span>;
  return <span className="mono">{t == null ? '—' : JSON.stringify(t)}</span>;
}

/** Propagated uncertainty: "± x" or an explicit "± unquantified" (D-015: null is never zero). */
function Pm({ u, unit }: { u: number | null | undefined; unit: string }) {
  return u == null ? (
    <div className="faint" style={{ fontSize: 'var(--fs-xs)' }}>± unquantified</div>
  ) : (
    <div className="dim" style={{ fontSize: 'var(--fs-xs)' }}>
      ± <QuantityText valueSi={u} unit={unit} />
    </div>
  );
}

export function Requirements() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const q = useConstraints(project, revision);
  useCommands(() => [{ id: 'view.requirements', title: 'Show requirements & compliance', group: 'View', shortcut: 'Alt+5', run: () => patch({ center: 'requirements' }) }], []);
  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="compliance" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  const d = q.data;
  if (!d) return null;
  const cons = new Map(d.constraints.map((c) => [c.id, c]));
  return (
    <div className="panel" data-testid="requirements">
      <div className="toolbar">
        {Object.entries(d.counts).map(([k, v]) => (
          <span key={k} className={`pill cs-${k}`}>
            <span className="dot" /> {v} {k}
          </span>
        ))}
        <span className="faint mono" style={{ marginLeft: 'auto' }}>
          @{d.revision.slice(0, 7)}
        </span>
      </div>
      <div className="panel-body">
        <div className="section-head">Requirements ({d.requirements.length})</div>
        {d.requirements.length === 0 && <div className="empty">The model defines no requirements.</div>}
        <table className="grid">
          <thead>
            <tr>
              <th>id</th>
              <th>title</th>
              <th>kind</th>
              <th className="num">target</th>
              <th>status</th>
              <th>traced constraints</th>
            </tr>
          </thead>
          <tbody>
            {d.requirements.map((r) => (
              <tr key={r.id} data-testid={`req-${r.id}`}>
                <td className="mono">{r.id}</td>
                <td>{r.title}</td>
                <td className="mono dim">{r.kind}</td>
                <td className="num">
                  {r.comparator && <span className="dim">{r.comparator} </span>}
                  <Target t={r.target} />
                </td>
                <td className={`cs-${r.status}`}>
                  {r.status.replace('_', ' ')}
                  {r.basis && <div className="faint" style={{ fontSize: 'var(--fs-xs)' }}>{r.basis.replace(/_/g, ' ')} · {r.validity}</div>}
                </td>
                <td className="mono">{r.constraints.join(', ') || <span className="faint">none — add a constraint to verify this requirement</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="section-head">Constraints ({d.constraints.length})</div>
        {d.constraints.length === 0 && <div className="empty">The model defines no constraints.</div>}
        <table className="grid">
          <thead>
            <tr>
              <th>id</th>
              <th>expression</th>
              <th className="num">value</th>
              <th className="num">bound</th>
              <th className="num">margin</th>
              <th>status</th>
              <th>inputs (node · provenance)</th>
            </tr>
          </thead>
          <tbody>
            {[...cons.values()].map((c) => (
              <tr key={c.id} data-testid={`con-${c.id}`}>
                <td className="mono">{c.id}</td>
                <td className="mono">
                  {c.expression} {c.comparator}
                </td>
                <td className="num">
                  {c.value ? <QuantityText valueSi={c.value.value} unit={c.value.unit} /> : <span className="faint">unknown</span>}
                  {c.value && <Pm u={c.value.uncertainty} unit={c.value.unit} />}
                </td>
                <td className="num">
                  <QuantityText valueSi={c.bound.value} unit={c.bound.unit} />
                </td>
                <td className="num">
                  {c.margin ? <QuantityText valueSi={c.margin.value} unit={c.margin.unit} /> : <span className="faint">—</span>}
                  {c.margin && <Pm u={c.margin.uncertainty} unit={c.margin.unit} />}
                </td>
                <td className={`cs-${c.status}`} title={c.reason ?? undefined}>
                  {c.status}
                  {c.basis && <div className="faint" style={{ fontSize: 'var(--fs-xs)' }}>{c.basis.replace(/_/g, ' ')}{c.validity ? ` · ${c.validity}` : ''}</div>}
                  {c.reason && <div className="faint" style={{ fontSize: 'var(--fs-xs)', whiteSpace: 'normal' }}>{c.reason}</div>}
                </td>
                <td>
                  {c.inputs.map((i) => (
                    <div key={i.name} className="hstack mono" style={{ fontSize: 'var(--fs-sm)' }}>
                      <span>{i.name}</span>
                      {i.value != null && i.unit && (
                        <span className="dim">
                          = {formatNumber(i.value)} {prettyUnit(i.unit)}
                        </span>
                      )}
                      {i.provenance ? <Provenance value={i.provenance} /> : <span className="faint">{i.state ?? 'missing'}</span>}
                    </div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
