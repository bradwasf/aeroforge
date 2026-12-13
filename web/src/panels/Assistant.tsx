/**
 * Assistant panel (always present, autonomous agent mode on by default; nothing to enable).
 *
 * The service detects the agent CLIs installed on this machine (Claude Code, Codex, OpenCode,
 * Antigravity, …) and picks one automatically; the pickers here save the user's preference.
 * Opening the panel re-scans with cached probes; "Re-scan" re-checks sign-in. When nothing is
 * found the panel shows one calm line, nothing else (no modal, toast or badge).
 *
 * A chat runs the agent with AeroForge's tools only. Agent mode (on by default, per chat) lets
 * it act: create projects, commit revisions (labelled agent-applied, unreviewed), edit the
 * graph, run analyses within the budget and the chat's limits. Every tool call, revision and
 * run streams into the activity list. "Undo this agent session" restores every project the
 * chat changed in one call; projects it created can be deleted after a confirmation. The
 * agent's text is labelled `ai_hypothesis`. Nothing is simulated in the browser.
 */
import { useEffect, useRef, useState } from 'react';
import { ApiError, api } from '../api/client';
import { queryCache, useQuery } from '../api/query';
import type { AssistantStatus, ProviderInfo, UndoResult } from '../api/types';
import { ErrorBanner, Loading, Provenance, RevisionStatus } from '../components/bits';
import { applyEvent, newTurn, providerLine, type AssistantTurn } from '../lib/assistant';
import { openSettings, patch, selectProject, useApp } from '../state/app';
import { useDraft } from '../state/drafts';

const DATA_KEYS = ['projects', 'project', 'revisions', 'model', 'status', 'results', 'constraints', 'runs', 'reports'];

export function Assistant() {
  const q = useQuery('assistant', api.assistantStatus);
  const project = useApp((s) => s.project);
  const [turns, setTurns] = useState<AssistantTurn[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [touched, setTouched] = useState<{ projects: string[]; created: string[] }>({ projects: [], created: [] });
  const [mode, setMode] = useState<'agent' | 'propose' | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [undo, setUndo] = useState<UndoResult | null>(null);
  const abort = useRef<AbortController | null>(null);
  useDraft(busy ? 'assistant reply in progress' : text.trim() ? 'unsent assistant message' : null);

  useEffect(() => () => abort.current?.abort(), []);
  const s = q.data;
  const agentMode = (mode ?? s?.default_mode ?? 'agent') === 'agent';

  const rescan = async () => {
    setScanning(true);
    try {
      queryCache.set('assistant', await api.assistantRefresh());
    } catch (e) {
      setError(e);
    } finally {
      setScanning(false);
    }
  };
  const save = async (body: Parameters<typeof api.assistantSettings>[0]) => {
    try {
      queryCache.set('assistant', await api.assistantSettings(body));
    } catch (e) {
      setError(e);
    }
  };

  const consent = async (id: string, installId: string | null) => {
    try {
      queryCache.set('assistant', installId === null ? await api.assistantWithdrawConsent(id) : await api.assistantConsent(id, installId));
    } catch (e) {
      setError(e);
    }
  };

  if (q.status === 'loading' && !s) return <Loading what="assistant" />;
  if (q.error && !s) {
    if (q.error instanceof ApiError && q.error.status === 404) return <div className="empty">This service has no assistant.</div>;
    return <ErrorBanner error={q.error} />;
  }
  if (!s) return null;
  const current = s.providers.find((p) => p.id === s.provider) ?? null;

  const send = async () => {
    const content = text.trim();
    if (!content || busy) return;
    setText('');
    setBusy(true);
    setError(null);
    setUndo(null);
    const idx = turns.length;
    setTurns((t) => [...t, newTurn(content)]);
    const ctl = new AbortController();
    abort.current = ctl;
    try {
      await api.assistantChat(
        { message: content, session, project, mode: agentMode ? 'agent' : 'propose' },
        (ev) => {
          if (ev.type === 'session' && typeof ev.session === 'string') setSession(ev.session);
          if (ev.type === 'done' && ev.session && typeof ev.session === 'object') {
            const sum = ev.session as { touched_projects?: string[]; created_projects?: string[] };
            setTouched({ projects: sum.touched_projects ?? [], created: sum.created_projects ?? [] });
          }
          if (ev.type === 'revision' || ev.type === 'project' || ev.type === 'head' || ev.type === 'run' || ev.type === 'undo')
            for (const k of DATA_KEYS) void queryCache.invalidate(k);
          setTurns((t) => t.map((x, i) => (i === idx ? applyEvent(x, ev) : x)));
        },
        ctl.signal,
      );
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) setError(e);
    } finally {
      setBusy(false);
      abort.current = null;
      for (const k of DATA_KEYS) void queryCache.invalidate(k);
    }
  };
  const stop = async () => {
    if (session) await api.assistantCancel(session).catch(setError);
  };
  const undoSession = async () => {
    if (!session) return;
    try {
      const r = await api.assistantUndo(session);
      setUndo(r);
      setSession(null);
      setTouched({ projects: [], created: r.created });
      for (const k of DATA_KEYS) void queryCache.invalidate(k);
    } catch (e) {
      setError(e);
    }
  };
  const deleteCreated = async () => {
    const created = undo?.created ?? [];
    const sid = undo?.session;
    if (!sid || created.length === 0) return;
    if (!window.confirm(`Move ${created.length} project(s) the agent created to the trash folder?\n\n${created.join('\n')}`)) return;
    try {
      await api.assistantDeleteCreated(sid, created);
      if (project && created.includes(project)) selectProject(null);
      setUndo({ ...undo!, created: [] });
      setTouched({ projects: [], created: [] });
      for (const k of DATA_KEYS) void queryCache.invalidate(k);
    } catch (e) {
      setError(e);
    }
  };
  const newChat = () => {
    setTurns([]);
    setSession(null);
    setTouched({ projects: [], created: [] });
    setUndo(null);
    setError(null);
  };

  return (
    <div className="panel" data-testid="assistant">
      <div className="toolbar" style={{ flexWrap: 'wrap', gap: 6 }}>
        <ProviderPicker s={s} disabled={busy} onPick={(id) => void save({ provider: id })} />
        {current && <ModelPicker p={current} disabled={busy} onPick={(model, effort) => void save({ providers: { [current.id]: { model, effort } } })} />}
        <label className="hstack" title="Agent mode: the assistant acts (projects, revisions, graph, runs, reports). Changes are labelled agent-applied, unreviewed, and can be undone. Off: it can only propose drafts.">
          <input type="checkbox" data-testid="agent-mode" checked={agentMode} onChange={(e) => setMode(e.target.checked ? 'agent' : 'propose')} disabled={busy} />
          Agent mode
        </label>
        <button className="btn" data-testid="assistant-rescan" onClick={() => void rescan()} disabled={scanning} title="Look for agent CLIs and re-check sign-in">
          {scanning ? 'Scanning…' : 'Re-scan'}
        </button>
        {turns.length > 0 && !busy && (
          <button className="btn" onClick={newChat}>
            New chat
          </button>
        )}
        <button className="btn ghost" data-testid="assistant-more-settings" onClick={() => openSettings('assistant')} title="Provider, models, chat limits and the custom endpoint">
          More settings…
        </button>
      </div>
      <div className="panel-body" style={{ padding: 8 }}>
        {!s.available && (
          <p className="dim" data-testid="assistant-not-connected" style={{ margin: '4px 0 8px' }}>
            {s.message}
          </p>
        )}
        {s.settings_error && (
          <p className="dim hstack" style={{ flexWrap: 'wrap' }} data-testid="assistant-settings-error">
            <span>Assistant settings ignored: {s.settings_error}</span>
            <button className="btn" onClick={() => openSettings('assistant')} data-testid="assistant-open-settings">
              Open Settings
            </button>
          </p>
        )}
        <Providers
          s={s}
          onEnable={(id, enabled) => void save({ providers: { [id]: { enabled } } })}
          onConsent={(id, installId) => void consent(id, installId)}
          open={!s.available}
        />
        {s.available && turns.length === 0 && (
          <div className="empty">
            {agentMode
              ? 'Ask for anything from a quick question to “make me a plane and test it”. The agent works with AeroForge tools only; what it changes is labelled agent-applied and can be undone.'
              : 'Propose-only: the assistant reads and proposes draft revisions for human review.'}
          </div>
        )}
        {turns.map((t, i) => (
          <Turn key={i} t={t} />
        ))}
        {(session || undo) && (touched.projects.length > 0 || touched.created.length > 0 || undo) && (
          <div className="stack" style={{ gap: 4, marginTop: 8 }} data-testid="assistant-session">
            {session && !busy && touched.projects.length + touched.created.length > 0 && (
              <div className="hstack">
                <button className="btn" data-testid="assistant-undo" onClick={() => void undoSession()} title="Restore every project this chat changed (history is kept)">
                  Undo this agent session
                </button>
                <span className="faint">
                  touched: {[...touched.projects, ...touched.created.filter((p) => !touched.projects.includes(p))].join(', ')}
                </span>
              </div>
            )}
            {undo && (
              <div className="dim" data-testid="assistant-undo-result">
                Restored {undo.restored.map((r) => r.project).join(', ') || 'nothing'}
                {undo.errors.length > 0 && ` (${undo.errors.length} failed)`}.
                {undo.created.length > 0 && (
                  <>
                    {' '}
                    Created by the agent: {undo.created.join(', ')}{' '}
                    <button className="btn" data-testid="assistant-delete-created" onClick={() => void deleteCreated()}>
                      Delete created…
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        )}
        <ErrorBanner error={error} />
      </div>
      <div style={{ padding: 8, borderTop: '1px solid var(--line)' }} className="stack">
        <textarea
          className="input"
          rows={3}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void send();
            }
          }}
          placeholder={s.available ? 'Message (⌘↵ to send)' : 'No AI agent connected'}
          aria-label="Message to assistant"
          data-testid="assistant-input"
          disabled={busy || !s.available}
        />
        <div className="hstack">
          {busy ? (
            <button className="btn" data-testid="assistant-stop" onClick={() => void stop()}>
              Stop
            </button>
          ) : (
            <button className="btn primary" data-testid="assistant-send" onClick={() => void send()} disabled={!text.trim() || !s.available}>
              Send
            </button>
          )}
          {current && (
            <span className="faint">
              {current.name}
              {agentMode ? ' · agent mode' : ' · propose-only'}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

function ProviderPicker({ s, disabled, onPick }: { s: AssistantStatus; disabled: boolean; onPick: (id: string | null) => void }) {
  const found = s.providers.filter((p) => p.found);
  if (found.length === 0) return <span className="faint">no agent</span>;
  const auto = s.providers.find((p) => p.id === s.provider);
  return (
    <select className="select" aria-label="AI provider" data-testid="provider-picker" value={s.chosen ?? ''} disabled={disabled} onChange={(e) => onPick(e.target.value || null)}>
      <option value="">Automatic{auto ? ` (${auto.name})` : ''}</option>
      {found.map((p) => (
        <option key={p.id} value={p.id} disabled={!p.usable && p.id !== s.chosen}>
          {p.name}
          {p.usable ? '' : ` — ${providerLine(p).text}`}
        </option>
      ))}
    </select>
  );
}

function ModelPicker({ p, disabled, onPick }: { p: ProviderInfo; disabled: boolean; onPick: (model: string | null, effort: string | null) => void }) {
  const [draft, setDraft] = useState(p.model ?? '');
  const model = p.models.find((m) => m.id === p.model);
  if (p.models.length === 0)
    return (
      <input
        className="input mono"
        style={{ width: 220 }}
        aria-label="Model"
        placeholder={`${p.name} default model`}
        value={draft}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => draft !== (p.model ?? '') && onPick(draft.trim() || null, null)}
      />
    );
  return (
    <>
      <select className="select" aria-label="Model" data-testid="model-picker" value={p.model ?? ''} disabled={disabled} onChange={(e) => onPick(e.target.value, null)}>
        {p.models.map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </select>
      {model && (model.efforts?.length ?? 0) > 0 && (
        <select className="select" aria-label="Effort" value={p.effort ?? model.default_effort ?? ''} disabled={disabled} onChange={(e) => onPick(p.model, e.target.value)}>
          {(model.efforts ?? []).map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      )}
    </>
  );
}

function Providers({
  s,
  onEnable,
  onConsent,
  open,
}: {
  s: AssistantStatus;
  onEnable: (id: string, enabled: boolean) => void;
  onConsent: (id: string, installId: string | null) => void;
  open: boolean;
}) {
  return (
    <details open={open} style={{ marginBottom: 8 }}>
      <summary className="dim">Agents on this machine</summary>
      <ul className="list" data-testid="assistant-providers">
        {s.providers.map((p) => {
          const line = providerLine(p);
          const partial = p.found && p.turns_supported && p.tools_restricted !== 'full';
          return (
            <li key={p.id} className="stack" style={{ gap: 2, padding: '4px 0' }} data-testid={`provider-${p.id}`} data-state={line.state}>
              <div className="hstack">
                <span className="grow">
                  {p.name}
                  {p.id === s.provider && <span className="tag"> in use</span>}
                  {p.found && p.turns_supported && (
                    <span className="faint" title={p.restriction_note}>
                      {' '}
                      · {p.tools_restricted === 'full' ? 'AeroForge tools only' : 'keeps its own tools'}
                    </span>
                  )}
                </span>
                {p.found && p.turns_supported && (
                  <label className="hstack faint" title="Use this agent for chats">
                    <input type="checkbox" data-testid={`provider-use-${p.id}`} checked={p.enabled} onChange={(e) => onEnable(p.id, e.target.checked)} />
                    use
                  </label>
                )}
              </div>
              <span className={line.state === 'ready' ? 'dim' : 'faint'}>{line.text}</span>
              {partial && <span className="faint">{p.restriction_note}</span>}
              {partial && p.consent_required && p.enabled && !p.consented && p.consent_text && p.install_id && (
                <div className="stack" style={{ gap: 4, padding: 6, border: '1px solid var(--border, #8884)', borderRadius: 4 }}>
                  <p style={{ margin: 0 }} data-testid={`consent-text-${p.id}`}>
                    {p.consent_text}
                  </p>
                  <div className="hstack">
                    <button className="btn" data-testid={`consent-${p.id}`} onClick={() => onConsent(p.id, p.install_id ?? null)}>
                      I understand — use {p.name}
                    </button>
                  </div>
                </div>
              )}
              {partial && p.consent_required && p.consented && (
                <span className="faint hstack">
                  You consented for this installation.
                  <button className="btn" data-testid={`consent-withdraw-${p.id}`} onClick={() => onConsent(p.id, null)}>
                    Withdraw
                  </button>
                </span>
              )}
              {p.notes.map((n, i) => (
                <span key={i} className="faint">
                  {n}
                </span>
              ))}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

function Turn({ t }: { t: AssistantTurn }) {
  return (
    <div className="stack" style={{ marginBottom: 10, gap: 4 }} data-testid="assistant-turn">
      <div className="dim" style={{ fontSize: 'var(--fs-xs)' }}>
        you
      </div>
      <div style={{ whiteSpace: 'pre-wrap' }}>{t.prompt}</div>
      <div className="hstack dim" style={{ fontSize: 'var(--fs-xs)' }}>
        {t.provider ?? 'assistant'}
        {t.model && <span className="mono faint">{t.model}</span>}
        {t.mode && <span className="faint">{t.mode === 'agent' ? 'agent mode' : 'propose-only'}</span>}
        <Provenance value="ai_hypothesis" long />
        {!t.done && <span className="faint">working…</span>}
      </div>
      {t.activity.length > 0 && (
        <ul className="list" data-testid="assistant-activity" style={{ fontSize: 'var(--fs-xs)' }}>
          {t.activity.map((a, i) => (
            <li key={i} className="hstack" data-kind={a.kind} data-ok={String(a.ok)}>
              <span className={a.ok ? 'faint' : 'st-failed'}>{a.kind}</span>
              <span className="grow mono">{a.text}</span>
              {a.status && a.kind === 'revision' && <RevisionStatus status={a.status} />}
              {a.project && (
                <button
                  className="btn"
                  onClick={() => {
                    selectProject(a.project!);
                    if (a.revision) patch({ revision: a.revision });
                  }}
                  title={`Open ${a.project}${a.revision ? ` at ${a.revision.slice(0, 12)}` : ''}`}
                >
                  open
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {t.text && <div style={{ whiteSpace: 'pre-wrap' }}>{t.text}</div>}
      {t.error && (
        <div className={t.error.reason === 'no_provider' ? 'dim' : 'st-failed'} data-testid="assistant-error" data-reason={t.error.reason}>
          {t.error.reason === 'cancelled' ? 'Stopped.' : t.error.message}
        </div>
      )}
    </div>
  );
}
