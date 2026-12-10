/**
 * Parameter editor for the selected component. Numeric fields accept unit text ("36 ft"),
 * preview the SI value locally, and send the *text* to the service, which converts and
 * validates authoritatively. Edits are staged; "Preview impact" asks the service which analysis
 * nodes would be invalidated; "Commit" creates a revision (human changes move the head).
 */
import { useMemo, useState } from 'react';
import { ApiError, api } from '../api/client';
import { useModel } from '../api/hooks';
import { queryCache } from '../api/query';
import type { Edit, ImpactPreview } from '../api/types';
import { ErrorBanner, Loading, Provenance, QuantityText, UnitPicker, useDisplayUnit } from '../components/bits';
import { useCommands } from '../lib/commands';
import { editableNumber, formatNumber } from '../lib/format';
import { leafLabel, leaves, type Leaf } from '../lib/model';
import { fromSi, parseQuantity } from '../lib/units';
import { editValue, withDisplayUnit } from '../lib/edits';
import { log, patch, useApp } from '../state/app';
import { createStore, useStore } from '../lib/store';

/** Staged edits: path → raw text the user typed (sent verbatim to the service). */
interface Staged {
  project: string | null;
  base: string | null;
  edits: Record<string, { text: string; leaf: Leaf }>;
}
export const staged = createStore<Staged>({ project: null, base: null, edits: {} });

function stageEdit(project: string, base: string, leaf: Leaf, text: string) {
  staged.set((s) => {
    const fresh = s.project !== project || s.base !== base ? {} : s.edits;
    return { project, base, edits: { ...fresh, [leaf.path]: { text, leaf } } };
  });
}

function unstage(path: string) {
  staged.set((s) => {
    const e = { ...s.edits };
    delete e[path];
    return { ...s, edits: e };
  });
}

function NumberField({ leaf, project, base, pending }: { leaf: Leaf; project: string; base: string; pending: string | undefined }) {
  const si = leaf.unit ?? '1';
  const disp = useDisplayUnit(si);
  const shown = useMemo(() => {
    const v = leaf.value as number;
    try {
      return disp === si ? editableNumber(v, 10) : `${editableNumber(fromSi(v, disp), 8)} ${disp}`;
    } catch {
      return editableNumber(v, 10);
    }
  }, [leaf.value, disp, si]);
  const [text, setText] = useState(pending ?? shown);
  // reset the input when the underlying value or staged text changes (render-time adjustment)
  const source = pending ?? shown;
  const [prevSource, setPrevSource] = useState(source);
  if (source !== prevSource) {
    setPrevSource(source);
    setText(source);
  }
  // A bare number typed while a non-SI display unit is active means "in the display unit"
  // (the field shows e.g. "36 ft"); the unit is made explicit before sending.
  const effective = withDisplayUnit(text, disp, si);
  const parsed = parseQuantity(effective, leaf.unit);
  const dirty = text.trim() !== shown;
  const commit = () => {
    if (!dirty) {
      if (pending !== undefined) unstage(leaf.path);
      return;
    }
    stageEdit(project, base, leaf, effective);
  };
  return (
    <>
      <dt title={leaf.path}>{leafLabel(leaf.rel)}</dt>
      <dd>
        <input
          className={`input mono${!parsed.ok ? ' invalid' : ''}`}
          style={{ width: 130, flex: 'none', textAlign: 'right', fontWeight: pending !== undefined ? 600 : undefined }}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              commit();
              (e.target as HTMLInputElement).blur();
            } else if (e.key === 'Escape') {
              setText(shown);
              unstage(leaf.path);
            }
          }}
          aria-label={`${leafLabel(leaf.rel)} (${si})`}
          aria-invalid={!parsed.ok}
          data-testid={`param-${leaf.path}`}
          title={!parsed.ok ? parsed.error : `SI: ${parsed.valueSi} ${si}`}
        />
        <UnitPicker si={si} />
        {pending !== undefined && parsed.ok && (
          <span className="faint num" title="local preview; the service converts authoritatively">
            → {formatNumber(parsed.valueSi)} {si}
          </span>
        )}
        {!parsed.ok && <span className="err-text" style={{ fontSize: 'var(--fs-xs)' }}>{parsed.error}</span>}
      </dd>
    </>
  );
}

function OtherField({ leaf, project, base, pending }: { leaf: Leaf; project: string; base: string; pending: string | undefined }) {
  const shown = leaf.value === null ? '' : String(leaf.value);
  const [text, setText] = useState(pending ?? shown);
  const source = pending ?? shown;
  const [prevSource, setPrevSource] = useState(source);
  if (source !== prevSource) {
    setPrevSource(source);
    setText(source);
  }
  const commit = () => (text !== shown ? stageEdit(project, base, leaf, text) : pending !== undefined && unstage(leaf.path));
  if (leaf.kind === 'boolean') {
    return (
      <>
        <dt title={leaf.path}>{leafLabel(leaf.rel)}</dt>
        <dd>
          <input
            type="checkbox"
            checked={(pending ?? shown) === 'true'}
            onChange={(e) => stageEdit(project, base, leaf, String(e.target.checked))}
            aria-label={leafLabel(leaf.rel)}
          />
        </dd>
      </>
    );
  }
  return (
    <>
      <dt title={leaf.path}>{leafLabel(leaf.rel)}</dt>
      <dd>
        <input
          className="input"
          style={{ width: '100%', fontWeight: pending !== undefined ? 600 : undefined }}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
          aria-label={leafLabel(leaf.rel)}
          data-testid={`param-${leaf.path}`}
        />
      </dd>
    </>
  );
}

function ImpactView({ impact }: { impact: ImpactPreview }) {
  const inval = Object.entries(impact.invalidated);
  return (
    <div className="stack" style={{ padding: '6px 8px' }} data-testid="impact">
      <div className="dim">
        {impact.changes.length} model change(s) → <b className="st-stale">{inval.length}</b> analysis node(s) would become stale,{' '}
        {impact.unaffected.length} unaffected.
      </div>
      {inval.map(([node, reasons]) => (
        <div key={node} className="mono" style={{ fontSize: 'var(--fs-sm)' }}>
          <span className="st-stale">● {node}</span>{' '}
          <span className="dim">
            {reasons.map((r) => (r.paths.length ? `${r.kind}: ${r.paths.join(', ')}` : r.detail || r.kind)).join('; ')}
          </span>
        </div>
      ))}
    </div>
  );
}

export function Parameters() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const selection = useApp((s) => s.selection);
  const q = useModel(project, revision);
  const st = useStore(staged, (s) => s);
  const [message, setMessage] = useState('');
  const [impact, setImpact] = useState<ImpactPreview | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [busy, setBusy] = useState(false);

  const base = q.data?.revision.id ?? null;
  const pendingHere = st.project === project && st.base === base ? st.edits : {};
  const nPending = Object.keys(pendingHere).length;

  const path = selection?.kind === 'component' ? selection.path : null;
  const fields = useMemo(() => (q.data && path ? leaves(q.data.model, q.data.units, path) : []), [q.data, path]);

  const edits = (): Edit[] => Object.entries(pendingHere).map(([p, { text, leaf }]) => ({ op: 'replace', path: p, value: editValue(leaf, text) }));

  const preview = async () => {
    if (!project || !base || nPending === 0) return;
    setBusy(true);
    setError(null);
    try {
      setImpact(await api.impactPreview(project, { edits: edits(), base }));
    } catch (e) {
      setImpact(null);
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusy(false);
    }
  };

  const commit = async () => {
    if (!project || !base || nPending === 0) return;
    setBusy(true);
    setError(null);
    const msg = message.trim() || `edit ${Object.keys(pendingHere).map((p) => p.split('/').slice(-2).join('/')).join(', ')}`;
    try {
      const res = await api.proposeChange(project, { edits: edits(), message: msg, base });
      const stale = Object.keys(res.impacted_nodes);
      log('info', project, `revision ${res.revision.id.slice(0, 7)} "${msg}" — ${res.changes.length} change(s), ${stale.length} node(s) stale${stale.length ? `: ${stale.join(', ')}` : ''}`);
      staged.set({ project: null, base: null, edits: {} });
      setImpact(null);
      setMessage('');
      // follow the new revision if it became the head, otherwise view it explicitly
      patch({ revision: res.revision.is_head ? null : res.revision.id });
      for (const k of [`revisions:${project}`, `model:${project}`, `status:${project}`, `results:${project}`, `constraints:${project}`, `project:${project}`])
        queryCache.invalidate(k);
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusy(false);
    }
  };

  useCommands(
    () => [
      {
        id: 'edit.commit',
        title: 'Commit staged parameter edits',
        group: 'Edit',
        shortcut: 'Mod+Enter',
        global: true,
        enabled: () => (Object.keys(staged.get().edits).length ? true : 'no staged edits'),
        run: () => {
          (document.activeElement as HTMLElement | null)?.blur();
          setTimeout(() => void commit(), 0);
        },
      },
      {
        id: 'edit.discard',
        title: 'Discard staged parameter edits',
        group: 'Edit',
        enabled: () => (Object.keys(staged.get().edits).length ? true : 'no staged edits'),
        run: () => {
          staged.set({ project: null, base: null, edits: {} });
          setImpact(null);
          setError(null);
        },
      },
      { id: 'edit.preview', title: 'Preview impact of staged edits', group: 'Edit', run: () => void preview() },
      { id: 'view.parameters', title: 'Show parameters', group: 'View', shortcut: 'Alt+P', run: () => patch({ right: 'parameters' }) },
    ],
    [project, base, nPending, message],
  );

  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="model" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  if (!q.data) return null;

  const apiErr = error instanceof ApiError ? error : null;
  return (
    <div className="panel" data-testid="parameters">
      <div className="toolbar">
        <span className="dim">inputs</span>
        <Provenance value={q.data.provenance} long />
        <span className="faint mono" title={q.data.revision.id}>
          @{q.data.revision.id.slice(0, 7)}
        </span>
        <span className="faint">{q.data.unit_system}</span>
      </div>
      <div className="panel-body">
        {!path && <div className="empty">Select a component in the explorer or the viewport to edit its parameters.</div>}
        {path && (
          <>
            <div className="section-head" title={path}>
              {path}
            </div>
            {fields.length === 0 && <div className="empty">No editable fields at this path.</div>}
            <dl className="props" style={{ gridTemplateColumns: 'minmax(120px, max-content) 1fr' }}>
              {fields.map((l) =>
                l.kind === 'number' ? (
                  <NumberField key={l.path} leaf={l} project={project} base={q.data!.revision.id} pending={pendingHere[l.path]?.text} />
                ) : (
                  <OtherField key={l.path} leaf={l} project={project} base={q.data!.revision.id} pending={pendingHere[l.path]?.text} />
                ),
              )}
            </dl>
          </>
        )}
      </div>
      {(nPending > 0 || error) && (
        <div style={{ borderTop: '1px solid var(--line)', flex: 'none', maxHeight: '45%', overflow: 'auto' }}>
          <div className="section-head">
            Staged edits ({nPending})
            <span className="tools">
              <button className="btn ghost" onClick={() => runDiscard(setImpact, setError)}>
                Discard
              </button>
            </span>
          </div>
          <div style={{ padding: '4px 8px' }} className="stack">
            {Object.entries(pendingHere).map(([p, { text, leaf }]) => (
              <div key={p} className="mono hstack" style={{ fontSize: 'var(--fs-sm)' }}>
                <span className="grow" style={{ overflow: 'hidden', textOverflow: 'ellipsis' }} title={p}>
                  {p}
                </span>
                <span className="dim">
                  {leaf.kind === 'number' && leaf.unit ? <QuantityText valueSi={leaf.value as number} unit={leaf.unit} /> : String(leaf.value)}
                </span>
                <span>→ {text}</span>
              </div>
            ))}
            <input
              className="input"
              placeholder="Change message (optional)"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              aria-label="Change message"
              data-testid="commit-message"
            />
            <div className="hstack">
              <button className="btn" onClick={() => void preview()} disabled={busy || nPending === 0} data-testid="preview-impact">
                Preview impact
              </button>
              <button className="btn primary" onClick={() => void commit()} disabled={busy || nPending === 0} data-testid="commit-edits" title="Commit (⌘↵)">
                Commit revision
              </button>
            </div>
          </div>
          {error && (
            <div className="banner err" role="alert" data-testid="edit-error">
              <div>
                {error.message}
                {apiErr && apiErr.details.length > 0 && (
                  <ul className="mono" style={{ margin: '4px 0 0', paddingLeft: 16 }}>
                    {apiErr.details.map((d, i) => (
                      <li key={i}>
                        {d.loc}: {d.msg}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
          {impact && <ImpactView impact={impact} />}
        </div>
      )}
    </div>
  );
}

function runDiscard(setImpact: (v: null) => void, setError: (v: null) => void) {
  staged.set({ project: null, base: null, edits: {} });
  setImpact(null);
  setError(null);
}
