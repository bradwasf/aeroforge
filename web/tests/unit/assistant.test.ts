import { describe, expect, it } from 'vitest';
import { applyEvent, newTurn, providerLine, type ChatEvent } from '../../src/lib/assistant';
import { ndjsonParser } from '../../src/lib/ndjson';

describe('ndjsonParser', () => {
  it('parses lines split across chunks and skips blanks and junk', () => {
    const got: unknown[] = [];
    const bad: string[] = [];
    const p = ndjsonParser((v) => got.push(v), (l) => bad.push(l));
    p.push('{"type":"sess');
    p.push('ion","session":"s1"}\n\n{"type":"text","delta":"a"}\nnot json\n{"type":"done"}');
    expect(got).toEqual([{ type: 'session', session: 's1' }, { type: 'text', delta: 'a' }]);
    p.end();
    expect(got.at(-1)).toEqual({ type: 'done' });
    expect(bad).toEqual(['not json']);
  });
});

describe('applyEvent', () => {
  const run = (events: ChatEvent[]) => events.reduce(applyEvent, newTurn('make a plane'));

  it('builds text, activity with links and the final state', () => {
    const t = run([
      { type: 'session', session: 's', provider: 'claude', provider_name: 'Claude Code', model: 'm', mode: 'agent' },
      { type: 'tool_call', name: 'create_project', ok: true, project: null },
      { type: 'project', project: 'p1', action: 'created' },
      { type: 'revision', project: 'p1', revision: 'abcdef0123456789', status: 'agent_applied', message: 'init' },
      { type: 'run', run_id: 'r1234567890', kind: 'run', project: 'p1', state: 'started' },
      { type: 'text', delta: 'Wing loading ' },
      { type: 'run', run_id: 'r1234567890', kind: 'run', project: 'p1', state: 'completed' },
      { type: 'text', delta: '42' },
      { type: 'done', ok: true, text: 'Wing loading 42', model: 'm' },
    ]);
    expect(t.provider).toBe('Claude Code');
    expect(t.mode).toBe('agent');
    expect(t.text).toBe('Wing loading 42');
    expect(t.done && t.ok).toBe(true);
    expect(t.activity.map((a) => a.kind)).toEqual(['tool', 'project', 'revision', 'run']);
    const rev = t.activity[2]!;
    expect(rev.status).toBe('agent_applied');
    expect(rev.revision).toBe('abcdef0123456789');
    expect(t.activity[3]!.status).toBe('completed'); // the run row is updated in place
  });

  it('records refusals, limits and errors', () => {
    const t = run([
      { type: 'tool_call', name: 'apply_change', ok: false },
      { type: 'limit', message: 'tool-call limit reached (2)' },
      { type: 'error', reason: 'limit', message: 'tool-call limit reached (2)' },
      { type: 'done', ok: false },
    ]);
    expect(t.activity[0]!.ok).toBe(false);
    expect(t.activity[0]!.text).toContain('refused');
    expect(t.activity[1]!.kind).toBe('limit');
    expect(t.error).toEqual({ reason: 'limit', message: 'tool-call limit reached (2)' });
    expect(t.ok).toBe(false);
  });

  it('uses the final text when nothing streamed', () => {
    expect(run([{ type: 'done', ok: true, text: 'hello' }]).text).toBe('hello');
  });
});

describe('providerLine', () => {
  const base = { name: 'Claude Code', found: true, usable: true, enabled: true, turns_supported: true, auth: 'signed_in', login_command: 'claude auth login', version: '2.1.0', message: '' };
  it('shows the provider’s own login command when signed out (never runs it)', () => {
    expect(providerLine({ ...base, usable: false, auth: 'signed_out' })).toEqual({
      state: 'signed_out',
      text: 'not signed in — run `claude auth login` in a terminal',
    });
  });
  it('covers found / not found / off / unsupported', () => {
    expect(providerLine(base).state).toBe('ready');
    expect(providerLine(base).text).toContain('2.1.0');
    expect(providerLine({ ...base, found: false }).state).toBe('not_found');
    expect(providerLine({ ...base, enabled: false, usable: false }).state).toBe('off');
    expect(providerLine({ ...base, turns_supported: false, usable: false, message: 'detected only' }).text).toBe('detected only');
  });
});
