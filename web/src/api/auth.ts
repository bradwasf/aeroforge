/**
 * API token bootstrap (docs/api.md, "Web UI token bootstrap").
 *
 * `aeroforge-server` (and the desktop app) open the IDE at `…/#token=<token>`. The fragment is
 * never sent to any server. At start-up, before any API call, the token moves from the
 * fragment to `sessionStorage` (per tab) and is removed from the address bar and history.
 * It is sent as `Authorization: Bearer` on every request and as a WebSocket subprotocol; it is
 * never put in a query string, `localStorage`, a cookie or a log.
 */
export const TOKEN_KEY = 'aeroforge.apiToken';
export const WS_SUBPROTOCOL = 'aeroforge.v1';
const FRAGMENT_RE = /(?:^#|&)token=([A-Za-z0-9_-]+)/;

interface Env {
  location: Pick<Location, 'hash' | 'pathname' | 'search'>;
  storage: Pick<Storage, 'getItem' | 'setItem'>;
  history: Pick<History, 'replaceState'>;
}

const browser = (): Env => ({ location, storage: sessionStorage, history });

/** Move a `#token=` fragment into session storage; return the token in effect (or null). */
export function bootstrapToken(env: Env = browser()): string | null {
  const m = FRAGMENT_RE.exec(env.location.hash);
  if (m) {
    env.storage.setItem(TOKEN_KEY, m[1] ?? '');
    env.history.replaceState(null, '', env.location.pathname + env.location.search);
  }
  return env.storage.getItem(TOKEN_KEY);
}

export function apiToken(storage?: Pick<Storage, 'getItem'>): string | null {
  try {
    // no sessionStorage (tests, workers) or blocked storage: no token
    return (storage ?? globalThis.sessionStorage)?.getItem(TOKEN_KEY) ?? null;
  } catch {
    return null;
  }
}

/** Headers for a raw `fetch` to the API. */
export function authHeaders(token: string | null = apiToken()): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** WebSocket subprotocol offer: the server selects `aeroforge.v1`; the token rides along. */
export function wsProtocols(token: string | null = apiToken()): string[] {
  return token ? [WS_SUBPROTOCOL, `aeroforge.token.${token}`] : [WS_SUBPROTOCOL];
}
