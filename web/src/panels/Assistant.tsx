/**
 * Assistant panel. The AI assistant is a service-side, user-configured client for an
 * OpenAI-compatible endpoint, disabled by default (ARCHITECTURE §6). The UI only reflects what
 * the service reports; it never fabricates assistant output. Numbers from the assistant would
 * come only from tool calls and carry the `ai_hypothesis` provenance class.
 */
import { api } from '../api/client';
import { useQuery } from '../api/query';
import { ErrorBanner, Loading, Unavailable } from '../components/bits';

export function Assistant() {
  const q = useQuery('assistant', api.assistantStatus);
  if (q.status === 'loading' && !q.data) return <Loading what="assistant status" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  const s = q.data;
  if (!s || s.kind === 'missing')
    return (
      <Unavailable title="Assistant not available" capability="assistant status endpoint in the service API">
        This version of the AeroForge service does not expose an assistant. Engineering numbers in AeroForge come only from analyses; an assistant, when
        configured, can only propose draft revisions that a human approves.
      </Unavailable>
    );
  if (!s.configured)
    return (
      <Unavailable title="Assistant not configured" capability="AI endpoint (OpenAI-compatible), disabled by default">
        The service reports no AI endpoint is configured{s.reason ? `: ${s.reason}` : '.'} Configure one on the server to enable it. Nothing here is
        simulated.
      </Unavailable>
    );
  return (
    <Unavailable title="Assistant configured" capability="assistant chat UI">
      The service reports an AI endpoint{s.model ? ` (${s.model})` : ''} is configured. A chat client is not part of this UI build yet; agents can use the MCP
      server, whose changes arrive here as draft revisions marked AI.
    </Unavailable>
  );
}
