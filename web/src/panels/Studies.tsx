/**
 * Studies: Monte Carlo / sweep experiments and optimisations (docs/modules/mc-optimisation.md).
 *
 * Define a study (JSON definition, validated by the service), run it as a background job, follow
 * its progress, inspect Monte Carlo statistics (intervals, quantiles, failure and replicate
 * warnings, cancelled cases) and an optimum with its KKT check, and propose an optimum as a
 * draft revision for a human to review.
 *
 * Everything shown comes from the service. Run statuses and KKT verdicts are shown as the
 * strings it returns (no colour or meaning is inferred), and every KKT field is listed, so the
 * panel stays faithful when the service adds a status or a field.
 */
import { useEffect, useMemo, useState } from 'react';
import { ApiError, api, downloadFile } from '../api/client';
import { useExperiment, useExperiments, useOptimisation, useOptimisations, useRuns } from '../api/hooks';
import { queryCache } from '../api/query';
import type { ExperimentStatistics, ProposeOptimumResult } from '../api/types';
import { ErrorBanner, Loading, QuantityText, useDisplayUnit } from '../components/bits';
import { formatNumber, formatQuantity, shortHash } from '../lib/format';
import { useStore } from '../lib/store';
import {
  DEFINITION_TEMPLATES,
  caseStatusCounts,
  intervalText,
  jobProgress,
  kktEntries,
  parseConfidence,
  parseDefinition,
  parseQuantileLevels,
  rawText,
  resultFingerprint,
  runningJobOf,
  studiesKey,
  type StatInterval,
  type StudyKind,
} from '../lib/studies';
import { useApp } from '../state/app';
import { activeJobs, cancelStudyJob, followStudyJob, jobsOfStudy, runStudy, studyBusy, studyJobKey, studyJobs, type TrackedJob } from '../state/studies';

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : null);
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const str = (v: unknown): string | null => (typeof v === 'string' ? v : null);

const KINDS: { id: StudyKind; label: string }[] = [
  { id: 'experiment', label: 'Experiments' },
  { id: 'optimisation', label: 'Optimisations' },
];

export function Studies() {
  const project = useApp((s) => s.project);
  const [kind, setKind] = useState<StudyKind>('experiment');
  // selection and editor belong to the project they were made in (switching project clears them)
  const [sel, setSel] = useState<{ project: string | null; id: string | null; draft: string | null }>({ project: null, id: null, draft: null });
  const mine = sel.project === project;
  const selected = mine ? sel.id : null;
  const draft = mine ? sel.draft : null;
  const setSelected = (id: string | null) => setSel((s) => ({ ...s, project, id }));
  const setDraft = (d: string | null) => setSel((s) => ({ ...s, project, draft: d, ...(s.project === project ? {} : { id: null }) }));
  const exps = useExperiments(project);
  const opts = useOptimisations(project);
  if (!project) return <div className="empty">Select a project.</div>;
  const list = kind === 'experiment' ? exps : opts;
  const items: { id: string; name: string; detail: string; has_results: boolean; status?: string | null }[] =
    kind === 'experiment'
      ? (exps.data ?? []).map((e) => ({ id: e.id, name: e.name, detail: e.mode, has_results: e.has_results }))
      : (opts.data ?? []).map((o) => ({ id: o.id, name: o.name, detail: o.method, has_results: o.has_results, status: o.status }));
  const switchKind = (k: StudyKind) => {
    setKind(k);
    setSelected(null);
    setDraft(null);
  };
  return (
    <div className="panel" data-testid="studies">
      <div className="toolbar">
        {KINDS.map((k) => (
          <button key={k.id} className={`btn${kind === k.id ? ' on' : ''}`} aria-pressed={kind === k.id} onClick={() => switchKind(k.id)} data-testid={`studies-kind-${k.id}`}>
            {k.label}
          </button>
        ))}
        <button className="btn primary" onClick={() => setDraft(JSON.stringify(DEFINITION_TEMPLATES[kind], null, 2))} data-testid="study-new">
          New {kind}
        </button>
        <span className="dim">Runs never change a revision; an optimum is only offered as a draft for review.</span>
      </div>
      <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
        <div className="scroll" style={{ width: 260, flex: 'none', borderRight: '1px solid var(--line)', overflow: 'auto' }}>
          {list.status === 'loading' && !list.data && <Loading what={`${kind}s`} />}
          {list.error && <ErrorBanner error={list.error} />}
          {list.data && items.length === 0 && <div className="empty">No {kind}s defined.</div>}
          <ul className="list" role="listbox" aria-label={`${kind}s`}>
            {items.map((it) => (
              <li
                key={it.id}
                className="row clickable"
                role="option"
                aria-selected={it.id === selected && draft === null}
                tabIndex={0}
                onClick={() => (setSelected(it.id), setDraft(null))}
                onKeyDown={(e) => e.key === 'Enter' && (setSelected(it.id), setDraft(null))}
                data-testid={`study-${it.id}`}
              >
                <span className="grow" title={it.id}>
                  {it.name}
                </span>
                <span className="dim mono">{it.detail}</span>
                {it.status != null && (
                  <span className="tag" data-status={it.status}>
                    {it.status}
                  </span>
                )}
                {!it.has_results && <span className="faint">no run</span>}
              </li>
            ))}
          </ul>
        </div>
        <div className="panel-body" style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>
          {draft !== null ? (
            <DefinitionEditor
              key={kind}
              kind={kind}
              project={project}
              text={draft}
              onText={setDraft}
              onCancel={() => setDraft(null)}
              onSaved={(id) => (setDraft(null), setSelected(id))}
            />
          ) : selected === null ? (
            <div className="empty">Select a study, or define a new one.</div>
          ) : kind === 'experiment' ? (
            <ExperimentDetail key={selected} project={project} id={selected} onDuplicate={(d) => setDraft(JSON.stringify(d, null, 2))} />
          ) : (
            <OptimisationDetail key={selected} project={project} id={selected} onDuplicate={(d) => setDraft(JSON.stringify(d, null, 2))} />
          )}
        </div>
      </div>
    </div>
  );
}

// --- definition ----------------------------------------------------------------------------------

function DefinitionEditor(props: { kind: StudyKind; project: string; text: string; onText: (t: string) => void; onCancel: () => void; onSaved: (id: string) => void }) {
  const { kind, project, text } = props;
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const parsed = parseDefinition(text);
  const save = async () => {
    if (!('definition' in parsed)) return;
    setBusy(true);
    setError(null);
    try {
      const out = kind === 'experiment' ? await api.defineExperiment(project, parsed.definition) : await api.defineOptimisation(project, parsed.definition);
      await queryCache.invalidate(studiesKey(kind, project));
      props.onSaved(out.id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const details = error instanceof ApiError ? error.details : [];
  return (
    <div className="stack" style={{ padding: 'var(--sp-4)', gap: 'var(--sp-3)', display: 'flex', flexDirection: 'column' }} data-testid="study-editor">
      <div className="section-head">New {kind} definition</div>
      <p className="dim" style={{ margin: 0 }}>
        {kind === 'experiment'
          ? 'Fields: name, revision?, mode (grid | zip | random), seed, samples, parameters [{path, values | linspace | distribution} | {uncertainty}], outputs ["node.output"], and for random mode scheme (iid | lhs | sobol), replicates, statistics {confidence, quantiles}.'
          : 'Fields: name, revision?, design_variables [{path, lower, upper, initial?}], objective {output, sense, ref?}, constraints [{output, comparator, bound, ref?}], driver {method, maxiter, tol, popsize, seed, rhobeg}, finite_difference {scheme, relative_step?}, max_evaluations, constraint_tolerance, kkt_check, kkt_tolerance, seed.'}{' '}
        Values may carry units (“1.2 m”). The service checks the definition against the model and graph.
      </p>
      <textarea
        className={`input mono${'error' in parsed ? ' invalid' : ''}`}
        rows={18}
        spellCheck={false}
        value={text}
        onChange={(e) => props.onText(e.target.value)}
        aria-label={`${kind} definition (JSON)`}
        data-testid="study-definition"
      />
      {'error' in parsed && <div className="field-err">{parsed.error}</div>}
      <ErrorBanner error={error} />
      {details.length > 0 && (
        <ul className="field-err" data-testid="study-errors">
          {details.map((d, i) => (
            <li key={i}>
              {d.loc && <code>{d.loc}</code>} {d.msg}
            </li>
          ))}
        </ul>
      )}
      <div className="hstack" style={{ display: 'flex', gap: 'var(--sp-3)' }}>
        <button className="btn primary" disabled={busy || 'error' in parsed} onClick={() => void save()} data-testid="study-save">
          {busy ? 'Saving…' : 'Save definition'}
        </button>
        <button className="btn ghost" onClick={props.onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

function DefinitionView({ definition, onDuplicate }: { definition: Obj; onDuplicate: () => void }) {
  return (
    <details>
      <summary className="section-head" style={{ cursor: 'pointer' }}>
        Definition
        <span className="tools">
          <button className="btn ghost" onClick={(e) => (e.preventDefault(), onDuplicate())} data-testid="study-duplicate">
            Edit as new
          </button>
        </span>
      </summary>
      <pre className="mono" style={{ margin: 0, padding: 'var(--sp-4)', whiteSpace: 'pre-wrap' }} data-testid="study-definition-view">
        {JSON.stringify(definition, null, 2)}
      </pre>
    </details>
  );
}

// --- running ---------------------------------------------------------------------------------------

function RunControls({ kind, project, id, hasResults }: { kind: StudyKind; project: string; id: string; hasResults: boolean }) {
  const key = studyJobKey(kind, project, id);
  const all = useStore(studyJobs, (s) => s);
  const runs = useRuns(project);
  const busy = studyBusy(all, key);
  // a run of this study started elsewhere (another window, an agent): follow it too. Jobs this
  // client already saw finish are skipped by followStudyJob, so a stale list cannot revive one.
  useEffect(() => {
    const j = runningJobOf(runs.data, kind, id);
    if (j) void followStudyJob(kind, project, id, j);
  }, [runs.data, kind, project, id]);
  // every running job of the study, each with its own Cancel; else the last one that ended
  const active = activeJobs(all, key);
  const shown = active.length ? active : jobsOfStudy(all, key).slice(-1);
  const startError = all.startError[key];
  return (
    <div className="toolbar" data-testid="study-run">
      <button className="btn primary" disabled={busy} onClick={() => void runStudy(kind, project, id)} data-testid="study-run-start">
        {busy ? 'Running…' : hasResults ? 'Run again' : 'Run'}
      </button>
      {shown.map((t) => (
        <JobPill key={t.job.id} kind={kind} project={project} t={t} />
      ))}
      {startError != null && <ErrorBanner error={startError} />}
    </div>
  );
}

function JobPill({ kind, project, t }: { kind: StudyKind; project: string; t: TrackedJob }) {
  const { job, lost } = t;
  const prog = jobProgress(job);
  const running = job.state === 'running' && !lost;
  return (
    <span className="hstack" style={{ display: 'inline-flex', gap: 'var(--sp-3)' }} data-testid={`study-job-${job.id}`}>
      <span className={`pill ${running ? 'st-running' : ''}`} data-testid="study-job" data-state={lost ? 'unknown' : job.state}>
        <span className="dot" /> job {job.id.slice(0, 8)} · {lost ? `state unknown (last seen ${job.state})` : job.state}
        {prog && (
          <span data-testid="study-progress">
            {' '}
            · {prog.done}
            {prog.total !== null ? `/${prog.total}` : ''} {prog.unit}
            {kind === 'optimisation' && prog.total !== null ? ' (limit)' : ''}
          </span>
        )}
      </span>
      {running && (
        <button className="btn danger" onClick={() => void cancelStudyJob(project, job.id)} data-testid="study-run-cancel">
          Cancel
        </button>
      )}
      {job.error && <span className="err-text mono">{job.error}</span>}
      {lost != null && <span className="err-text">{lost instanceof Error ? lost.message : String(lost)}</span>}
    </span>
  );
}

// --- experiments ---------------------------------------------------------------------------------

function ExperimentDetail({ project, id, onDuplicate }: { project: string; id: string; onDuplicate: (d: Obj) => void }) {
  const q = useExperiment(project, id);
  if (q.status === 'loading' && !q.data) return <Loading what="experiment" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  const d = q.data;
  if (!d) return null;
  const def = d.definition;
  const res = d.results ? (d.results as Obj) : null;
  const rows = arr(res?.rows) as { status?: unknown }[];
  const stats = obj(res?.statistics) as ExperimentStatistics | null;
  return (
    <div data-testid={`experiment-${id}`}>
      <div className="section-head">
        {str(def.name) ?? id} <span className="dim mono">{id}</span>
        <span className="dim">· {str(def.mode)}</span>
      </div>
      <RunControls kind="experiment" project={project} id={id} hasResults={!!res} />
      <DefinitionView definition={def} onDuplicate={() => onDuplicate(def)} />
      {!res && <div className="empty">Not run yet.</div>}
      {res && (
        <>
          <div className="section-head">Last finished run</div>
          <dl className="props">
            <dt>complete</dt>
            <dd data-testid="experiment-complete">{res.complete === true ? 'yes' : res.complete === false ? 'no (stopped before every case ran)' : '—'}</dd>
            <dt>revision</dt>
            <dd className="mono">{shortHash(str(res.revision), 10)}</dd>
            <dt>cases</dt>
            <dd data-testid="experiment-cases">
              {caseStatusCounts(rows)
                .map(([s, n]) => `${n} ${s}`)
                .join(' · ') || 'none'}
            </dd>
            <dt>export</dt>
            <dd>
              <ExportButtons project={project} id={id} />
            </dd>
          </dl>
          {stats && <StatisticsView project={project} id={id} stored={stats} result={res} />}
          {!stats && <div className="dim" style={{ padding: 'var(--sp-4)' }}>Statistics are computed for random-mode experiments only.</div>}
        </>
      )}
    </div>
  );
}

function ExportButtons({ project, id }: { project: string; id: string }) {
  const [error, setError] = useState<unknown>(null);
  return (
    <>
      {(['csv', 'json'] as const).map((f) => (
        <button
          key={f}
          className="btn ghost"
          onClick={() => {
            setError(null);
            downloadFile(api.experimentExportUrl(project, id, f), `${id}.${f}`).catch((e: unknown) => setError(e));
          }}
        >
          {f.toUpperCase()}
        </button>
      ))}
      <ErrorBanner error={error} />
    </>
  );
}

function StatisticsView({ project, id, stored, result }: { project: string; id: string; stored: ExperimentStatistics; result: Obj }) {
  // statistics recomputed at another confidence / other quantiles belong to the run they were
  // computed from: kept across refetches of that run, dropped once another run's rows are shown
  const fp = useMemo(() => resultFingerprint(result), [result]);
  const [override, setOverride] = useState<{ fp: string; stats: ExperimentStatistics } | null>(null);
  const shown = override?.fp === fp ? override.stats : stored;
  const [conf, setConf] = useState(String(stored.confidence));
  const firstOut = obj(Object.values(stored.outputs)[0]);
  const [levels, setLevels] = useState(arr(firstOut?.quantiles).map((q) => String(obj(q)?.p ?? '')).filter(Boolean).join(', ') || '0.05, 0.5, 0.95');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const pc = parseConfidence(conf);
  const pq = parseQuantileLevels(levels);
  const recompute = async () => {
    if (!('value' in pc) || !('levels' in pq)) return;
    const base = fp; // the run shown when asked; a reply that arrives after another run is not shown
    setBusy(true);
    setError(null);
    try {
      setOverride({ fp: base, stats: await api.experimentStatistics(project, id, { confidence: pc.value, quantiles: pq.levels }) });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const cancelled = shown.cancelled_cases ?? [];
  return (
    <div data-testid="experiment-statistics">
      <div className="section-head">Monte Carlo statistics</div>
      <div className="toolbar">
        <label className="hstack">
          confidence
          <input className={`input mono${'error' in pc ? ' invalid' : ''}`} style={{ width: 70 }} value={conf} onChange={(e) => setConf(e.target.value)} data-testid="stats-confidence" />
        </label>
        <label className="hstack">
          quantiles
          <input className={`input mono${'error' in pq ? ' invalid' : ''}`} style={{ width: 180 }} value={levels} onChange={(e) => setLevels(e.target.value)} data-testid="stats-quantiles" />
        </label>
        <button className="btn" disabled={busy || 'error' in pc || 'error' in pq} onClick={() => void recompute()} data-testid="stats-recompute">
          {busy ? 'Computing…' : 'Recompute'}
        </button>
        {'error' in pc && <span className="field-err">{pc.error}</span>}
        {'error' in pq && <span className="field-err">{pq.error}</span>}
      </div>
      <ErrorBanner error={error} />
      <dl className="props">
        <dt>scheme</dt>
        <dd className="mono">
          {shown.scheme}
          {shown.replicates != null ? ` · ${shown.replicates} replicates` : ''}
        </dd>
        <dt>confidence</dt>
        <dd className="num" data-testid="stats-shown-confidence">
          {formatNumber(shown.confidence)}
        </dd>
        <dt>assumption</dt>
        <dd>{shown.assumption}</dd>
        {shown.note && (
          <>
            <dt>note</dt>
            <dd className="warn-text" data-testid="stats-note">
              {shown.note}
            </dd>
          </>
        )}
        <dt>cancelled cases</dt>
        <dd data-testid="stats-cancelled" title="Cases cancelled while running: not samples, neither successes nor failures">
          {cancelled.length ? `${cancelled.join(', ')} (not samples: neither successes nor failures)` : 'none'}
        </dd>
      </dl>
      {Object.entries(shown.outputs).map(([name, s]) => (
        <OutputStats key={name} name={name} s={obj(s) ?? {}} />
      ))}
    </div>
  );
}

function useFmt(unit: string | null): { fmt: (v: number) => string; unitText: string } {
  const disp = useDisplayUnit(unit ?? '1');
  if (!unit) return { fmt: (v) => formatNumber(v), unitText: '' };
  const probe = formatQuantity(1, unit, disp);
  return { fmt: (v) => formatQuantity(v, unit, disp).text, unitText: probe.unit };
}

export function OutputStats({ name, s }: { name: string; s: Obj }) {
  const unit = str(s.unit);
  const { fmt, unitText } = useFmt(unit);
  const v = (x: unknown) => (num(x) === null ? '—' : fmt(num(x) as number));
  const mi = obj(s.mean_interval) as StatInterval | null;
  const failures = obj(s.failures) ?? {};
  const repFail = arr(s.replicates_with_failures);
  const repEmpty = arr(s.replicates_without_value);
  const history = arr(s.history).map((h) => obj(h) ?? {});
  return (
    <div data-testid={`stats-${name}`} style={{ borderTop: '1px solid var(--line)' }}>
      <div className="section-head">
        <span className="mono">{name}</span>
        {unitText && <span className="dim">[{unitText}]</span>}
        <span className="dim">
          {String(s.n_ok ?? '—')} of {String(s.n_total ?? '—')} cases with a value
        </span>
        {s.conditional_on_success === true && (
          <span className="tag st-stale" data-testid="stats-conditional">
            conditional on success
          </span>
        )}
      </div>
      {typeof s.warning === 'string' && (
        <div className="banner warn" role="status" data-testid="stats-warning">
          {s.warning}
        </div>
      )}
      <dl className="props">
        <dt>mean</dt>
        <dd>
          <span className="num" data-testid="stats-mean">
            {v(s.mean)}
          </span>
          {mi && (
            <span className="dim" style={{ marginLeft: 'var(--sp-3)' }} data-testid="stats-mean-interval">
              {intervalText(mi, fmt) !== null
                ? `${intervalText(mi, fmt)} at ${formatNumber(Number(mi.confidence))}${mi.method ? ` (${mi.method})` : ''}`
                : `no interval${mi.reason ? `: ${mi.reason}` : ''}`}
            </span>
          )}
        </dd>
        <dt>std (sample)</dt>
        <dd className="num">{v(s.std)}</dd>
        <dt>min / max</dt>
        <dd className="num">
          {v(s.min)} / {v(s.max)}
        </dd>
        <dt>failed cases</dt>
        <dd data-testid="stats-failures">
          {String(s.n_failed ?? 0)}
          {Object.keys(failures).length > 0 && ` (${rawText(failures)})`}
        </dd>
        {repFail.length > 0 && (
          <>
            <dt>replicates with failures</dt>
            <dd className="warn-text mono">{repFail.join(', ')}</dd>
          </>
        )}
        {repEmpty.length > 0 && (
          <>
            <dt>replicates without value</dt>
            <dd className="warn-text mono">{repEmpty.join(', ')}</dd>
          </>
        )}
        {typeof s.quantile_estimator === 'string' && (
          <>
            <dt>quantile estimator</dt>
            <dd className="dim">{s.quantile_estimator}</dd>
          </>
        )}
      </dl>
      <table className="grid" data-testid="stats-quantiles-table">
        <thead>
          <tr>
            <th className="num">p</th>
            <th className="num">value</th>
            <th>interval</th>
            <th className="num">coverage</th>
            <th>ranks</th>
          </tr>
        </thead>
        <tbody>
          {arr(s.quantiles).map((qv, i) => {
            const q = obj(qv) ?? {};
            const iv = obj(q.interval) as StatInterval | null;
            const t = intervalText(iv, fmt);
            return (
              <tr key={i} data-testid={`stats-quantile-${String(q.p)}`}>
                <td className="num">{num(q.p) === null ? '—' : formatNumber(q.p as number)}</td>
                <td className="num">{v(q.value)}</td>
                <td title={iv?.reason || undefined}>
                  {t ?? <span className="dim">none</span>}
                  {iv?.reason ? <span className="dim"> · {iv.reason}</span> : null}
                </td>
                <td className="num">{num(iv?.coverage) === null ? '—' : formatNumber(iv?.coverage as number, 4)}</td>
                <td className="mono dim">{iv && (iv.lower_rank != null || iv.upper_rank != null) ? `${String(iv.lower_rank ?? '—')}…${String(iv.upper_rank ?? '—')}` : ''}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {history.length > 0 && (
        <details>
          <summary className="dim" style={{ cursor: 'pointer', padding: '0 var(--sp-4)' }}>
            Convergence of the mean ({history.length} points)
          </summary>
          <table className="grid">
            <thead>
              <tr>
                <th className="num">{'replicates' in (history[0] ?? {}) ? 'replicates' : 'samples'}</th>
                <th className="num">mean</th>
                <th className="num">interval half-width</th>
              </tr>
            </thead>
            <tbody>
              {history.map((h, i) => (
                <tr key={i}>
                  <td className="num">{String(h.samples ?? h.replicates ?? '')}</td>
                  <td className="num">{v(h.mean)}</td>
                  <td className="num">{v(h.half_width)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  );
}

// --- optimisations -------------------------------------------------------------------------------

function OptimisationDetail({ project, id, onDuplicate }: { project: string; id: string; onDuplicate: (d: Obj) => void }) {
  const q = useOptimisation(project, id);
  if (q.status === 'loading' && !q.data) return <Loading what="optimisation" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  const d = q.data;
  if (!d) return null;
  const def = d.definition;
  const res = d.results ? (d.results as Obj) : null;
  const driver = obj(def.driver);
  return (
    <div data-testid={`optimisation-${id}`}>
      <div className="section-head">
        {str(def.name) ?? id} <span className="dim mono">{id}</span>
        {driver && <span className="dim">· {str(driver.method)}</span>}
      </div>
      <RunControls kind="optimisation" project={project} id={id} hasResults={!!res} />
      <DefinitionView definition={def} onDuplicate={() => onDuplicate(def)} />
      {!res && <div className="empty">Not run yet.</div>}
      {res && <OptimisationResult project={project} id={id} res={res} />}
    </div>
  );
}

export function OptimisationResult({ project, id, res }: { project: string; id: string; res: Obj }) {
  const term = obj(res.termination) ?? {};
  const evals = obj(res.evaluations) ?? {};
  const opt = obj(res.optimum);
  const best = obj(res.best_feasible);
  // the optimum's objective unit (SI); best_feasible carries values only, in the same unit
  const objUnit = str(obj(opt?.objective)?.unit);
  const kkt = obj(res.kkt);
  const status = str(res.status);
  return (
    <div data-testid="optimisation-result">
      <div className="section-head">Last finished run</div>
      <dl className="props">
        <dt>status</dt>
        <dd>
          <span className="tag" data-testid="opt-status" data-status={status ?? ''}>
            {status ?? '—'}
          </span>
          {typeof res.status_reason === 'string' && (
            <span className="dim" style={{ marginLeft: 'var(--sp-3)' }} data-testid="opt-status-reason">
              {res.status_reason}
            </span>
          )}
        </dd>
        <dt>termination</dt>
        <dd className="mono" data-testid="opt-termination">{rawText(term)}</dd>
        <dt>evaluations</dt>
        <dd className="mono" data-testid="opt-evaluations">{rawText(evals)}</dd>
        <dt>base revision</dt>
        <dd className="mono">{shortHash(str(res.revision), 10) === '—' ? 'head at definition' : shortHash(str(res.revision), 10)}</dd>
      </dl>
      <div className="section-head">KKT check</div>
      {kkt ? (
        <>
          <dl className="props" data-testid="opt-kkt">
            {kktEntries(kkt).map(([k, t]) => (
              <KktRow key={k} name={k} text={t} />
            ))}
          </dl>
          <div className="dim" style={{ padding: '0 var(--sp-4) var(--sp-3)' }}>
            Keys and values exactly as returned by the service (numbers unrounded), in SI: multipliers in objective unit per constraint unit, bound multipliers in objective unit per variable unit. The
            check confirms a first-order KKT point to finite-difference accuracy only, not a global optimum.
          </div>
        </>
      ) : (
        <div className="dim" style={{ padding: 'var(--sp-4)' }}>
          The result has no KKT section.
        </div>
      )}
      <div className="section-head">Optimum</div>
      {opt ? <Optimum opt={opt} /> : <div className="empty">The run returned no optimum.</div>}
      {best && (
        <dl className="props" data-testid="opt-best-feasible">
          <dt>best feasible evaluation</dt>
          <dd>
            #{String(best.index)} · objective{' '}
            {num(best.objective) === null ? (
              '—'
            ) : objUnit ? (
              <QuantityText valueSi={best.objective as number} unit={objUnit} />
            ) : (
              <span className="num">{rawText(best.objective)} (SI)</span>
            )}
          </dd>
        </dl>
      )}
      <ProposeOptimum project={project} id={id} />
    </div>
  );
}

function KktRow({ name, text }: { name: string; text: string }) {
  // the key and the value exactly as the service returned them (no rounding, no relabelling)
  return (
    <>
      <dt className="mono">{name}</dt>
      <dd className="mono" style={{ wordBreak: 'break-word' }} title={text} data-testid={`kkt-${name}`}>
        {name === 'status' ? (
          <span className="tag" data-status={text}>
            {text}
          </span>
        ) : (
          text
        )}
      </dd>
    </>
  );
}

function Optimum({ opt }: { opt: Obj }) {
  const objective = obj(opt.objective) ?? {};
  const ounit = str(objective.unit) ?? '1';
  return (
    <div data-testid="opt-optimum">
      <dl className="props">
        <dt>feasible</dt>
        <dd data-testid="opt-feasible">{rawText(opt.feasible)}</dd>
        <dt>objective</dt>
        <dd>
          <span className="mono">{str(objective.name)}</span>
          &nbsp;=&nbsp;{num(objective.value) === null ? '—' : <QuantityText valueSi={objective.value as number} unit={ounit} />}
          <span className="dim">&nbsp;({str(objective.sense)})</span>
        </dd>
      </dl>
      <table className="grid" data-testid="opt-variables">
        <thead>
          <tr>
            <th>design variable</th>
            <th className="num">value</th>
            <th className="num">lower</th>
            <th className="num">upper</th>
            <th>at bound</th>
          </tr>
        </thead>
        <tbody>
          {arr(opt.variables).map((vv, i) => {
            const v = obj(vv) ?? {};
            const u = str(v.unit) ?? '1';
            const q = (x: unknown) => (num(x) === null ? '—' : <QuantityText valueSi={x as number} unit={u} />);
            return (
              <tr key={i}>
                <td className="mono">{str(v.name)}</td>
                <td className="num">{q(v.value)}</td>
                <td className="num">{q(v.lower)}</td>
                <td className="num">{q(v.upper)}</td>
                <td>{str(v.at_bound) ?? '—'}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {arr(opt.constraints).length > 0 && (
        <table className="grid" data-testid="opt-constraints">
          <thead>
            <tr>
              <th>constraint</th>
              <th className="num">value</th>
              <th>bound</th>
              <th className="num">margin</th>
              <th>satisfied</th>
            </tr>
          </thead>
          <tbody>
            {arr(opt.constraints).map((cv, i) => {
              const c = obj(cv) ?? {};
              const u = str(c.unit) ?? '1';
              const q = (x: unknown) => (num(x) === null ? '—' : <QuantityText valueSi={x as number} unit={u} />);
              return (
                <tr key={i}>
                  <td className="mono">{str(c.name)}</td>
                  <td className="num">{q(c.value)}</td>
                  <td>
                    {str(c.comparator)} {q(c.bound)}
                  </td>
                  <td className="num">{q(c.margin)}</td>
                  <td>{rawText(c.satisfied)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

function ProposeOptimum({ project, id }: { project: string; id: string }) {
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<ProposeOptimumResult | null>(null);
  const propose = async () => {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const out = await api.proposeOptimum(project, id, message.trim() || null);
      setDone(out);
      await queryCache.invalidate(`revisions:${project}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const rev = done ? obj(done.revision) : null;
  return (
    <div data-testid="opt-propose">
      <div className="section-head">Propose for review</div>
      <div className="toolbar">
        <input
          className="input"
          style={{ flex: 1 }}
          placeholder="message (optional; the service writes one from the optimum)"
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          aria-label="Draft revision message"
          data-testid="opt-propose-message"
        />
        <button className="btn primary" disabled={busy} onClick={() => void propose()} data-testid="opt-propose-button">
          {busy ? 'Proposing…' : 'Propose optimum as draft'}
        </button>
      </div>
      <div className="dim" style={{ padding: '0 var(--sp-4)' }}>
        The service creates a draft revision on the study’s base revision; the head does not move. Approve it in the Explorer after review.
      </div>
      <ErrorBanner error={error} />
      {rev && (
        <div className="banner info" role="status" data-testid="opt-proposed">
          Draft revision <span className="mono">{shortHash(str(rev.id), 10)}</span> ({str(rev.status) ?? 'status unknown'}) created with {done?.changes.length ?? 0} change(s).
        </div>
      )}
    </div>
  );
}
