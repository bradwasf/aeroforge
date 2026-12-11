/**
 * Assistant chat model: folds the service's streamed chat events (`POST /api/assistant/chat`,
 * NDJSON) into a turn the panel renders. Pure functions, no I/O.
 *
 * Event types (aeroforge.ai.assistant): `session`, `text` (delta), `agent_tool` (what the
 * agent CLI says it calls; display only), `tool_call` (the authoritative call through
 * AeroForge's gateway), `revision`, `project`, `head`, `run`, `limit`, `status`, `error`,
 * `undo`, `done`.
 */
export interface ChatEvent {
  type: string;
  [k: string]: unknown;
}

export interface Activity {
  kind: 'tool' | 'revision' | 'project' | 'head' | 'run' | 'limit' | 'status' | 'error';
  text: string;
  ok: boolean;
  project?: string | null;
  revision?: string | null;
  runId?: string | null;
  status?: string | null;
}

export interface AssistantTurn {
  prompt: string;
  text: string;
  activity: Activity[];
  done: boolean;
  ok: boolean | null;
  error: { reason: string; message: string } | null;
  model: string | null;
  provider: string | null;
  mode: 'agent' | 'propose' | null;
}

export function newTurn(prompt: string): AssistantTurn {
  return { prompt, text: '', activity: [], done: false, ok: null, error: null, model: null, provider: null, mode: null };
}

const s = (v: unknown): string | null => (typeof v === 'string' ? v : null);

/** Apply one streamed event to a turn (returns a new object). */
export function applyEvent(t: AssistantTurn, ev: ChatEvent): AssistantTurn {
  switch (ev.type) {
    case 'session':
      return { ...t, provider: s(ev.provider_name) ?? s(ev.provider), model: s(ev.model), mode: ev.mode === 'propose' ? 'propose' : 'agent' };
    case 'text':
      return { ...t, text: t.text + (s(ev.delta) ?? '') };
    case 'tool_call': {
      const err = ev.ok ? '' : ' — refused or failed';
      return push(t, { kind: 'tool', ok: Boolean(ev.ok), text: `${s(ev.name) ?? '?'}${err}`, project: s(ev.project) });
    }
    case 'revision':
      return push(t, {
        kind: 'revision',
        ok: true,
        text: `revision ${(s(ev.revision) ?? '').slice(0, 12)}${ev.message ? ` — ${s(ev.message)}` : ''}`,
        project: s(ev.project),
        revision: s(ev.revision),
        status: s(ev.status),
      });
    case 'project':
      return push(t, { kind: 'project', ok: true, text: `project ${s(ev.project)} ${s(ev.action) ?? ''}`.trim(), project: s(ev.project) });
    case 'head':
      return push(t, { kind: 'head', ok: true, text: `head moved to ${(s(ev.revision) ?? '').slice(0, 12)}`, project: s(ev.project), revision: s(ev.revision) });
    case 'run': {
      const state = s(ev.state) ?? '';
      const label = `${s(ev.kind) ?? 'run'} ${(s(ev.run_id) ?? '').slice(0, 8)} ${state}${ev.error ? ` — ${s(ev.error)}` : ''}`;
      const existing = t.activity.findIndex((a) => a.kind === 'run' && a.runId === s(ev.run_id));
      const item: Activity = { kind: 'run', ok: state !== 'failed', text: label, project: s(ev.project), runId: s(ev.run_id), status: state };
      if (existing >= 0) {
        const activity = t.activity.slice();
        activity[existing] = item;
        return { ...t, activity };
      }
      return push(t, item);
    }
    case 'limit':
      return push(t, { kind: 'limit', ok: false, text: s(ev.message) ?? 'limit reached' });
    case 'status':
      return push(t, { kind: 'status', ok: true, text: s(ev.message) ?? '' });
    case 'error':
      return { ...t, error: { reason: s(ev.reason) ?? 'error', message: s(ev.message) ?? 'error' } };
    case 'done':
      return { ...t, done: true, ok: Boolean(ev.ok), text: t.text || s(ev.text) || '', model: s(ev.model) ?? t.model };
    default:
      return t;
  }
}

function push(t: AssistantTurn, a: Activity): AssistantTurn {
  return { ...t, activity: [...t.activity, a] };
}

/** Human-readable sign-in / availability line for a provider (never runs anything). */
export function providerLine(p: {
  name: string;
  found: boolean;
  usable: boolean;
  enabled: boolean;
  turns_supported: boolean;
  auth: string;
  login_command: string | null;
  version: string | null;
  message: string;
  consent_required?: boolean;
  consented?: boolean;
}): { state: 'ready' | 'not_found' | 'signed_out' | 'off' | 'consent' | 'unsupported' | 'unknown'; text: string } {
  if (!p.found) return { state: 'not_found', text: 'not found' };
  if (!p.turns_supported) return { state: 'unsupported', text: p.message || 'not supported' };
  if (p.auth === 'signed_out')
    return { state: 'signed_out', text: p.login_command ? `not signed in — run \`${p.login_command}\` in a terminal` : 'not signed in' };
  if (!p.enabled) return { state: 'off', text: 'found, switched off' };
  if (p.consent_required && !p.consented) return { state: 'consent', text: p.message || 'found — needs your one-time consent below' };
  if (p.usable) return { state: 'ready', text: `found${p.version ? ` · ${p.version}` : ''}${p.auth === 'signed_in' ? ' · signed in' : ''}` };
  return { state: 'unknown', text: p.message || 'not available' };
}
