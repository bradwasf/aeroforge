/**
 * Token bootstrap (src/api/auth.ts) and its use by the HTTP client and the event socket.
 * Browser globals (location, history, sessionStorage, localStorage, fetch, WebSocket) are
 * scripted stand-ins; the module code is the real one.
 *
 * Expectations (fixed before running; docs/modules/web.md "Token bootstrap"):
 *  A1 `#launch=<code>` is removed from the address bar and history entry before any request.
 *  A2 The code is exchanged with one same-origin POST /api/auth/exchange (JSON body, no
 *     credentials, no referrer); the token is stored in sessionStorage only.
 *  A3 Every API request carries `Authorization: Bearer <token>`; no request URL contains the
 *     token or the code.
 *  A4 The WebSocket offers ['aeroforge.v1', 'aeroforge.token.<token>']; its URL has no token.
 *  A5 A failed exchange or a 401 shows the sign-in state, forgets the token and stops
 *     reconnecting the socket.
 *  A6 A legacy `#token=` fragment is stripped and never stored.
 *  A7 (T21) A code handed over with the in-page `aeroforge:launch` event is exchanged the same
 *     way, without touching the URL; non-string or malformed codes are ignored.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemStorage {
  m = new Map<string, string>();
  getItem(k: string) {
    return this.m.get(k) ?? null;
  }
  setItem(k: string, v: string) {
    this.m.set(k, String(v));
  }
  removeItem(k: string) {
    this.m.delete(k);
  }
}

const TOKEN = 'T'.repeat(43);
const CODE = 'c0de_' + 'x'.repeat(38);
let session: MemStorage;
let local: MemStorage;
let loc: { hash: string; pathname: string; search: string; protocol: string; host: string };
let replaced: string[];
let requests: { url: string; method: string; headers: Headers; body: string | null; init?: RequestInit }[];
let responder: (url: string, method: string) => Response;
let sockets: { url: string; protocols?: string[] | undefined; onclose: (() => void) | null; onopen: (() => void) | null }[];

class RelRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === 'string' ? new URL(input, 'http://127.0.0.1:47611') : input, init);
  }
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

beforeEach(() => {
  vi.resetModules();
  session = new MemStorage();
  local = new MemStorage();
  loc = { hash: '', pathname: '/', search: '', protocol: 'http:', host: '127.0.0.1:47611' };
  replaced = [];
  requests = [];
  sockets = [];
  responder = () => json(200, {});
  vi.stubGlobal('sessionStorage', session);
  vi.stubGlobal('localStorage', local);
  vi.stubGlobal('location', loc);
  vi.stubGlobal('history', {
    replaceState: (_s: unknown, _t: string, url: string) => {
      replaced.push(url);
      loc.hash = '';
    },
  });
  vi.stubGlobal('Request', RelRequest);
  vi.stubGlobal('fetch', async (input: Request | string, init?: RequestInit) => {
    const req = typeof input === 'string' ? new RelRequest(input, init) : input;
    requests.push({ url: req.url, method: req.method, headers: req.headers, body: req.body ? await req.clone().text() : null, init });
    return responder(new URL(req.url).pathname, req.method);
  });
  vi.stubGlobal(
    'WebSocket',
    class {
      onopen: (() => void) | null = null;
      onclose: (() => void) | null = null;
      onmessage = null;
      onerror = null;
      constructor(
        readonly url: string,
        readonly protocols?: string[],
      ) {
        sockets.push(this);
      }
      close() {}
    },
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('token bootstrap', () => {
  it('A1/A2: strips the fragment first, exchanges the code, stores the token in sessionStorage only', async () => {
    loc.hash = `#launch=${CODE}`;
    loc.search = '?x=1';
    responder = (p) => {
      expect(replaced).toEqual(['/?x=1']); // stripped before the request left
      return p === '/api/auth/exchange' ? json(200, { token: TOKEN }) : json(404, {});
    };
    const auth = await import('../../src/api/auth');
    const st = await auth.bootstrapAuth();
    expect(st.state).toBe('ok');
    expect(requests).toHaveLength(1);
    const r = requests[0]!;
    expect(r.method).toBe('POST');
    expect(new URL(r.url).pathname).toBe('/api/auth/exchange');
    expect(r.url).not.toContain(CODE);
    expect(JSON.parse(r.body!)).toEqual({ code: CODE });
    expect(r.headers.get('content-type')).toBe('application/json');
    expect(r.headers.get('authorization')).toBeNull();
    expect(r.init?.credentials).toBe('omit');
    expect(r.init?.referrerPolicy).toBe('no-referrer');
    expect(session.getItem(auth.TOKEN_KEY)).toBe(TOKEN);
    expect([...local.m.values()].join()).not.toContain(TOKEN);
    expect(loc.hash).toBe('');
  });

  it('A5: an expired or used code shows the sign-in state', async () => {
    loc.hash = `#launch=${CODE}`;
    responder = () => json(401, { error: { code: 'invalid_launch_code', message: 'x', details: null } });
    const auth = await import('../../src/api/auth');
    const st = await auth.bootstrapAuth();
    expect(st.state).toBe('required');
    expect(st.reason).toMatch(/expired|already used/);
    expect(session.getItem(auth.TOKEN_KEY)).toBeNull();
    expect(replaced).toHaveLength(1);
  });

  it('a stale link does not sign out a tab that already has a token', async () => {
    session.setItem('aeroforge.apiToken', TOKEN);
    loc.hash = `#launch=${CODE}`;
    responder = () => json(401, {});
    const auth = await import('../../src/api/auth');
    expect((await auth.bootstrapAuth()).state).toBe('ok');
    expect(session.getItem(auth.TOKEN_KEY)).toBe(TOKEN);
  });

  it('no code and no token: sign-in required, no request made', async () => {
    const auth = await import('../../src/api/auth');
    expect((await auth.bootstrapAuth()).state).toBe('required');
    expect(requests).toHaveLength(0);
    expect(replaced).toHaveLength(0);
  });

  it('A6: a legacy #token= fragment is stripped and never stored', async () => {
    loc.hash = `#token=${TOKEN}`;
    const auth = await import('../../src/api/auth');
    expect((await auth.bootstrapAuth()).state).toBe('required');
    expect(replaced).toEqual(['/']);
    expect(session.m.size + local.m.size).toBe(0);
    expect(requests).toHaveLength(0);
  });

  it('a launch link opened in an already loaded tab (hashchange only) signs in', async () => {
    const listeners: (() => void)[] = [];
    responder = () => json(200, { token: TOKEN });
    const auth = await import('../../src/api/auth');
    await auth.bootstrapAuth();
    expect(auth.authStore.get().state).toBe('required');
    auth.installLaunchListener({ addEventListener: (_t: string, fn: () => void) => listeners.push(fn) } as unknown as Window);
    loc.hash = '#other';
    listeners[0]!();
    expect(requests).toHaveLength(0);
    loc.hash = `#launch=${CODE}`;
    listeners[0]!();
    await vi.waitFor(() => expect(auth.authStore.get().state).toBe('ok'));
    expect(replaced).toEqual(['/']);
    expect(session.getItem(auth.TOKEN_KEY)).toBe(TOKEN);
  });

  it('A7 the desktop shell hands a code over by in-page event, with no URL change', async () => {
    const listeners = new Map<string, (e: Event) => void>();
    responder = () => json(200, { token: TOKEN });
    const auth = await import('../../src/api/auth');
    await auth.bootstrapAuth();
    auth.installLaunchListener({ addEventListener: (t: string, fn: (e: Event) => void) => listeners.set(t, fn) } as unknown as Window);
    const fire = (detail: unknown) => listeners.get(auth.LAUNCH_EVENT)!(new CustomEvent(auth.LAUNCH_EVENT, { detail }));
    fire(42);
    fire('short');
    expect(requests).toHaveLength(0);
    fire(CODE);
    await vi.waitFor(() => expect(auth.authStore.get().state).toBe('ok'));
    expect(requests).toHaveLength(1);
    expect(requests[0]!.url).not.toContain(CODE);
    expect(JSON.parse(requests[0]!.body!)).toEqual({ code: CODE });
    expect(replaced).toEqual([]);
    expect(session.getItem(auth.TOKEN_KEY)).toBe(TOKEN);
  });

  it.each(['#launch=', '#launch=short', '#launch=has%20space' + 'x'.repeat(20), '#launch=' + 'a'.repeat(300)])('malformed code %s is stripped and not sent', async (hash) => {
    loc.hash = hash;
    const auth = await import('../../src/api/auth');
    await auth.bootstrapAuth();
    expect(replaced).toHaveLength(1);
    expect(requests).toHaveLength(0);
  });
});

describe('authenticated transport', () => {
  it('A3: every typed and raw request carries the bearer header; no URL carries the token', async () => {
    session.setItem('aeroforge.apiToken', TOKEN);
    responder = (p) => (p === '/openapi.json' ? json(200, { paths: {} }) : json(200, []));
    const { api } = await import('../../src/api/client');
    await api.listProjects();
    await api.proposeChange('p', { edits: [], message: 'm' });
    await api.findRoute(() => true);
    expect(requests.length).toBe(3);
    for (const r of requests) {
      expect(r.headers.get('authorization')).toBe(`Bearer ${TOKEN}`);
      expect(r.url).not.toContain(TOKEN);
    }
  });

  it('A5: a 401 forgets the token and shows sign-in', async () => {
    session.setItem('aeroforge.apiToken', TOKEN);
    responder = () => json(401, { error: { code: 'unauthorized', message: 'missing or invalid API token', details: null } });
    const { api, ApiError } = await import('../../src/api/client');
    const { authStore, getToken } = await import('../../src/api/auth');
    const err = await api.listProjects().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(authStore.get().state).toBe('required');
    expect(getToken()).toBeNull();
  });

  it('A4: the socket offers the token as a subprotocol, never in the URL', async () => {
    session.setItem('aeroforge.apiToken', TOKEN);
    const { startLive } = await import('../../src/api/live');
    const stop = startLive();
    expect(sockets).toHaveLength(1);
    expect(sockets[0]!.protocols).toEqual(['aeroforge.v1', `aeroforge.token.${TOKEN}`]);
    expect(sockets[0]!.url).toBe('ws://127.0.0.1:47611/api/events?since=0');
    stop();
  });

  it('A5: a refused handshake probes REST; a 401 there stops the reconnects', async () => {
    vi.useFakeTimers();
    session.setItem('aeroforge.apiToken', TOKEN);
    responder = () => json(401, { error: { code: 'unauthorized', message: 'x', details: null } });
    const { startLive } = await import('../../src/api/live');
    const { authStore } = await import('../../src/api/auth');
    const stop = startLive();
    sockets[0]!.onclose!(); // never opened: handshake refused
    await vi.runAllTimersAsync();
    expect(requests.map((r) => new URL(r.url).pathname)).toEqual(['/api/session']);
    expect(authStore.get().state).toBe('required');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sockets).toHaveLength(1); // no reconnect loop
    stop();
  });

  it('A5: a dropped socket that had opened reconnects without probing', async () => {
    vi.useFakeTimers();
    session.setItem('aeroforge.apiToken', TOKEN);
    const { startLive } = await import('../../src/api/live');
    const stop = startLive();
    sockets[0]!.onopen!();
    sockets[0]!.onclose!();
    await vi.advanceTimersByTimeAsync(1000);
    expect(sockets).toHaveLength(2);
    expect(requests.filter((r) => new URL(r.url).pathname === '/api/session')).toHaveLength(0);
    stop();
  });
});

describe('static rules', () => {
  const src = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../src');
  const read = (f: string) => readFileSync(path.join(src, f), 'utf8');
  it('the token is never written to localStorage or a cookie, nor logged', () => {
    const auth = read('api/auth.ts');
    expect(auth).not.toMatch(/localStorage\s*\./);
    expect(auth).not.toMatch(/document\.cookie/);
    expect(auth).not.toMatch(/console\./);
    for (const f of ['api/client.ts', 'api/live.ts', 'App.tsx', 'main.tsx']) {
      expect(read(f)).not.toMatch(/getToken\(\)[^;\n]*(log|console)/);
    }
  });
  it('report files are fetched with the header, not linked', () => {
    const report = read('panels/Report.tsx');
    expect(report).not.toMatch(/href=\{api\.reportFileUrl/);
    expect(report).toMatch(/downloadFile\(api\.reportFileUrl/);
  });
});
