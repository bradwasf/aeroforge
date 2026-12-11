/**
 * Graph definition editor: add or remove analysis nodes of the node types installed in the
 * service (`GET /api/node-types`), bind upstream roles, set settings (JSON validated by the
 * service against the node type's settings schema) and save with `PUT /graph`. Graph changes
 * are human-only on the service side.
 */
import { useState } from 'react';
import { ApiError, api, type GraphDefinition, type GraphNodeDef } from '../api/client';
import { useQuery, queryCache } from '../api/query';
import { ErrorBanner, Loading } from '../components/bits';
import { log } from '../state/app';
import { useDraft } from '../state/drafts';

export function GraphEditor({ project, onClose }: { project: string; onClose: () => void }) {
  const types = useQuery('node-types', api.listNodeTypes);
  const graph = useQuery(`graphdef:${project}`, () => api.getGraph(project));
  const [type, setType] = useState('');
  const [name, setName] = useState('');
  const [settings, setSettings] = useState('{}');
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useDraft(name.trim() || settings.trim() !== '{}' || Object.keys(inputs).length > 0 ? 'unsaved node in the graph editor' : null);

  const def = graph.data?.definition as unknown as GraphDefinition | undefined;
  const nodes = def?.nodes ?? [];
  const t = types.data?.find((x) => x.type_id === type);

  const save = async (next: GraphNodeDef[]) => {
    if (!def) return;
    setBusy(true);
    setError(null);
    try {
      await api.setGraph(project, { ...def, nodes: next });
      log('info', project, `analysis graph saved (${next.length} nodes)`);
      for (const k of [`graphdef:${project}`, `status:${project}`, `results:${project}`, `project:${project}`]) void queryCache.invalidate(k);
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const add = async () => {
    let s: unknown;
    try {
      s = JSON.parse(settings || '{}');
      if (!s || typeof s !== 'object' || Array.isArray(s)) throw new Error('settings must be a JSON object');
    } catch (e) {
      setError(e);
      return;
    }
    const ok = await save([...nodes, { name, type, settings: s as Record<string, unknown>, inputs, solver: null, timeout_s: null }]);
    if (ok) {
      setName('');
      setInputs({});
    }
  };

  const apiErr = error instanceof ApiError ? error : null;
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()} onKeyDown={(e) => e.key === 'Escape' && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label="Edit analysis graph" style={{ width: 'min(760px, 94vw)' }} data-testid="graph-editor">
        <h3>Analysis graph — {project}</h3>
        {(types.status === 'loading' || graph.status === 'loading') && <Loading what="graph definition" />}
        <ErrorBanner error={types.error ?? graph.error} />
        {types.data && types.data.length === 0 && (
          <div className="banner warn">The service has no analysis node types installed, so no analysis can be added. Install an analyses package on the server.</div>
        )}
        <table className="grid">
          <thead>
            <tr>
              <th>node</th>
              <th>type</th>
              <th>inputs</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {nodes.map((n) => (
              <tr key={n.name}>
                <td className="mono">{n.name}</td>
                <td className="mono">{n.type}</td>
                <td className="mono">{Object.entries(n.inputs).map(([r, u]) => `${r}←${u}`).join(', ') || '—'}</td>
                <td>
                  <button className="btn danger" disabled={busy} onClick={() => void save(nodes.filter((x) => x !== n))}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
            {nodes.length === 0 && (
              <tr>
                <td colSpan={4} className="dim">
                  empty graph
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {types.data && types.data.length > 0 && (
          <div className="stack">
            <label>
              Node type
              <select className="select" value={type} onChange={(e) => (setType(e.target.value), setInputs({}), setName(name || e.target.value.split('.').at(-1) || ''))}>
                <option value="">choose…</option>
                {types.data.map((x) => (
                  <option key={x.type_id} value={x.type_id}>
                    {x.type_id} v{x.version} — {x.description.split('\n')[0]}
                  </option>
                ))}
              </select>
            </label>
            {t && (
              <>
                <div className="dim" style={{ fontSize: 'var(--fs-sm)' }}>
                  reads {t.reads.join(', ') || '—'} · provenance {t.provenance} · fidelity {t.fidelity}
                  {t.solver_capability ? ` · solver ${t.solver_capability}` : ''}
                </div>
                <label>
                  Node name
                  <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
                </label>
                {t.needs.map((role) => (
                  <label key={role}>
                    Input “{role}” from
                    <select className="select" value={inputs[role] ?? ''} onChange={(e) => setInputs({ ...inputs, [role]: e.target.value })}>
                      <option value="">choose node…</option>
                      {nodes.map((n) => (
                        <option key={n.name}>{n.name}</option>
                      ))}
                    </select>
                  </label>
                ))}
                <label>
                  Settings (JSON; validated by the service{t.settings_schema ? ' against the node type schema' : ''})
                  <textarea className="input mono" rows={4} value={settings} onChange={(e) => setSettings(e.target.value)} />
                </label>
                {t.settings_schema && (
                  <details>
                    <summary className="dim">settings schema</summary>
                    <pre className="mono" style={{ fontSize: 'var(--fs-xs)', maxHeight: 200, overflow: 'auto' }}>
                      {JSON.stringify(t.settings_schema, null, 2)}
                    </pre>
                  </details>
                )}
              </>
            )}
          </div>
        )}
        {error != null && (
          <div className="banner err" role="alert">
            <div>
              {error instanceof Error ? error.message : String(error)}
              {apiErr?.details.map((d, i) => (
                <div key={i} className="mono">
                  {d.loc}: {d.msg}
                </div>
              ))}
            </div>
          </div>
        )}
        <div className="actions">
          <button className="btn" onClick={onClose}>
            Close
          </button>
          <button className="btn primary" disabled={busy || !t || !name.trim() || t.needs.some((r) => !inputs[r])} onClick={() => void add()}>
            Add node
          </button>
        </div>
      </div>
    </div>
  );
}
