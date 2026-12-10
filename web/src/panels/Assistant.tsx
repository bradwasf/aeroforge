/**
 * Assistant panel. The assistant is a service-side client for a user-configured
 * OpenAI-compatible endpoint, disabled by default (ARCHITECTURE §6). This panel shows exactly
 * what the service reports. When enabled, chat goes through `POST /api/assistant/chat`; the
 * reply text is labelled `ai_hypothesis` and any tool calls (which can only create draft
 * revisions) are listed verbatim. Nothing is simulated in the browser.
 */
import { useState } from 'react';
import { ApiError, api } from '../api/client';
import { useQuery, queryCache } from '../api/query';
import type { AssistantReply } from '../api/types';
import { ErrorBanner, Loading, Provenance, Unavailable } from '../components/bits';
import { useDraft } from '../state/drafts';
import { useApp } from '../state/app';

interface Turn {
  role: 'user' | 'assistant';
  content: string;
  reply?: AssistantReply;
}

export function Assistant() {
  const q = useQuery('assistant', api.assistantStatus);
  const project = useApp((s) => s.project);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useDraft(busy ? 'assistant reply in progress' : text.trim() ? 'unsent assistant message' : null);

  if (q.status === 'loading' && !q.data) return <Loading what="assistant status" />;
  if (q.error && !q.data) {
    if (q.error instanceof ApiError && q.error.status === 404)
      return <Unavailable title="Assistant not available" capability="assistant endpoint in the service API" />;
    return <ErrorBanner error={q.error} />;
  }
  const s = q.data;
  if (!s) return null;
  if (!s.enabled)
    return (
      <div data-testid="assistant">
        <Unavailable title="Assistant not configured" capability="AI endpoint (OpenAI-compatible), disabled by default">
          The service reports the assistant is disabled. Enable it in the AeroForge home <code>config.json</code> on the server with a base URL, model and API-key
          environment variable, then refresh. Engineering numbers never come from the assistant; it can only propose draft revisions for human approval.
          <dl className="props" style={{ padding: '8px 0 0' }}>
            <dt>base URL</dt>
            <dd className="mono">{s.base_url ?? '—'}</dd>
            <dt>model</dt>
            <dd className="mono">{s.model ?? '—'}</dd>
            <dt>API key env</dt>
            <dd className="mono">
              {s.api_key_env ?? '—'} {s.api_key_env && (s.api_key_present ? '(present)' : '(not set)')}
            </dd>
            <dt>tool tier</dt>
            <dd className="mono">{s.tier}</dd>
          </dl>
          <button className="btn" onClick={() => void queryCache.invalidate('assistant')}>
            Re-check
          </button>
        </Unavailable>
      </div>
    );

  const send = async () => {
    const content = text.trim();
    if (!content) return;
    const next: Turn[] = [...turns, { role: 'user', content }];
    setTurns(next);
    setText('');
    setBusy(true);
    setError(null);
    try {
      const reply = await api.assistantChat({ messages: next.map(({ role, content: c }) => ({ role, content: c })), project });
      setTurns([...next, { role: 'assistant', content: reply.text, reply }]);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel" data-testid="assistant">
      <div className="toolbar">
        <span className="mono">{s.model}</span>
        <span className="faint mono">{s.base_url}</span>
        <span className="faint">tier {s.tier}</span>
      </div>
      <div className="panel-body" style={{ padding: 8 }}>
        {turns.length === 0 && <div className="empty">Ask about the current project. Proposed changes arrive as draft revisions marked AI.</div>}
        {turns.map((t, i) => (
          <div key={i} className="stack" style={{ marginBottom: 10, gap: 4 }}>
            <div className="hstack dim" style={{ fontSize: 'var(--fs-xs)' }}>
              {t.role === 'user' ? 'you' : (t.reply?.model ?? 'assistant')}
              {t.reply && <Provenance value={t.reply.provenance} long />}
            </div>
            <div style={{ whiteSpace: 'pre-wrap' }}>{t.content}</div>
            {t.reply && t.reply.tool_calls.length > 0 && (
              <details>
                <summary className="dim">{t.reply.tool_calls.length} tool call(s)</summary>
                <pre className="mono" style={{ fontSize: 'var(--fs-xs)', whiteSpace: 'pre-wrap' }}>
                  {JSON.stringify(t.reply.tool_calls, null, 2)}
                </pre>
              </details>
            )}
          </div>
        ))}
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
          placeholder="Message (⌘↵ to send)"
          aria-label="Message to assistant"
          disabled={busy}
        />
        <div className="hstack">
          <button className="btn primary" onClick={() => void send()} disabled={busy || !text.trim()}>
            {busy ? 'Waiting…' : 'Send'}
          </button>
        </div>
      </div>
    </div>
  );
}
