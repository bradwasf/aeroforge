/**
 * Create an empty project, start from a bundled example or import an aircraft JSON document
 * (validated by the service, which reports schema errors); the analysis graph can be seeded from
 * an installed template.
 */
import { useEffect, useRef, useState } from 'react';
import { ApiError, api } from '../api/client';
import { useTemplates } from '../api/hooks';
import { queryCache } from '../api/query';
import { log, selectProject } from '../state/app';
import { useDraft } from '../state/drafts';

export function NewProjectDialog({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState('');
  const [navion, setNavion] = useState(false);
  const [assisted, setAssisted] = useState(true);
  const [reading, setReading] = useState(false);
  const fileRequest = useRef(0);
  const [model, setModel] = useState<{ file: string; doc: unknown } | null>(null);
  const [templateChoice, setTemplate] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ msg: string; details: { loc: string; msg: string }[] } | null>(null);
  useDraft(name.trim() || model || navion ? 'new project not yet created' : null);
  const templates = useTemplates();
  // default: pick by vehicle class when the service has templates, else an empty graph
  const template = templateChoice ?? (templates.data && templates.data.length > 0 ? 'auto' : 'none');
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => first.current?.focus(), []);

  const onFile = async (f: File | undefined) => {
    setError(null);
    const request = ++fileRequest.current;
    setModel(null);
    setReading(!!f);
    if (!f) return;
    try {
      const doc: unknown = JSON.parse(await f.text());
      if (request !== fileRequest.current) return;
      if (!doc || typeof doc !== 'object' || Array.isArray(doc)) throw new Error('top level must be a JSON object');
      setModel({ file: f.name, doc });
      const n = (doc as { meta?: { name?: string } }).meta?.name;
      if (n) setName((cur) => cur || n); // RW37: never replace a name typed while the file was read
    } catch (e) {
      if (request !== fileRequest.current) return;
      setError({ msg: `${f.name} is not valid JSON: ${e instanceof Error ? e.message : String(e)}`, details: [] });
    } finally {
      if (request === fileRequest.current) setReading(false);
    }
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || reading) return;
    setBusy(true);
    setError(null);
    try {
      const p = await api.createProject({
        name: name.trim(),
        example: navion ? (assisted ? 'navion' : 'navion-unassisted') : undefined,
        model: (model?.doc as Record<string, unknown> | undefined) ?? null,
        template: model && template !== 'none' ? template : null,
        message: navion
          ? `Navion reference model ${assisted ? 'with' : 'without'} NASA TN D-5857 aileron yaw data`
          : model ? `import ${model.file}` : undefined,
      });
      log('info', p.id, `project created${model ? ` from ${model.file}` : ''}`);
      queryCache.invalidate('projects');
      selectProject(p.id);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? { msg: err.message, details: err.details } : { msg: String(err), details: [] });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()} onKeyDown={(e) => e.key === 'Escape' && onClose()}>
      <form className="dialog new-project-dialog" role="dialog" aria-modal="true" aria-labelledby="np-title" onSubmit={submit} data-testid="new-project-dialog">
        <h3 id="np-title">New project</h3>
        <label>
          Name
          <input ref={first} className="input" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} data-testid="np-name" />
        </label>
        <label>
          Start from
          <select
            className="select"
            data-testid="np-source"
            value={navion ? 'navion' : 'custom'}
            onChange={(e) => {
              fileRequest.current++;
              setReading(false);
              setError(null);
              setModel(null);
              setNavion(e.target.value === 'navion');
            }}
          >
            <option value="custom">Empty project or aircraft JSON</option>
            <option value="navion">Navion · NASA reference aircraft</option>
          </select>
        </label>
        {navion ? (
          <div className="navion-example">
            <label>
              <input type="checkbox" checked={assisted} onChange={(e) => setAssisted(e.target.checked)} data-testid="np-assisted" />
              Use wind-tunnel data for aileron yaw
            </label>
            <span className="field-hint">
              {assisted
                ? 'NASA TN D-5857 · Clean wing, low power. Chart reading uncertainty can change the comparison with Teper’s reference. Wing or aileron edits require disabling this correction.'
                : 'AVL computes aileron yaw without the tunnel measurements. The rest of the fixed-wing analysis stays the same.'}
            </span>
          </div>
        ) : (
          <>
            <label>
              Initial model (canonical aircraft JSON, optional)
              <input className="input" type="file" accept="application/json,.json" onChange={(e) => void onFile(e.target.files?.[0])} data-testid="np-file" />
              {model && <span className="field-hint mono">{model.file}</span>}
            </label>
            <label>
              Analysis graph template
              <select className="select" value={template} onChange={(e) => setTemplate(e.target.value)} disabled={!model} data-testid="np-template">
                <option value="auto" disabled={!templates.data?.length}>
                  auto (by vehicle class)
                </option>
                <option value="none">none (empty graph)</option>
                {templates.data?.map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.name} — {t.vehicle_classes.join(', ')}
                  </option>
                ))}
              </select>
              {templates.error && <span className="field-hint err-text">templates unavailable: {templates.error.message}</span>}
              {templates.data && templates.data.length === 0 && <span className="field-hint">No graph templates are installed on the server.</span>}
            </label>
          </>
        )}
        {error && (
          <div className="banner err" role="alert">
            <div>
              {error.msg}
              {error.details.length > 0 && (
                <ul className="mono" style={{ margin: '4px 0 0', paddingLeft: 16 }}>
                  {error.details.slice(0, 12).map((d, i) => (
                    <li key={i}>
                      {d.loc}: {d.msg}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
        <div className="actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn primary" disabled={busy || reading || !name.trim()} data-testid="np-create">
            {busy ? 'Creating…' : 'Create'}
          </button>
        </div>
      </form>
    </div>
  );
}
