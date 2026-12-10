/**
 * Sign-in to the local API (docs/modules/web.md "Token bootstrap", docs/api.md).
 *
 * The service mints a per-start API token. The UI never sees it in a URL: the launch URL that
 * `aeroforge-server` prints, or that `aeroforge ui` opens, carries a single-use, short-lived
 * *launch code* in its fragment (`#launch=<code>`). At start-up, before anything renders or
 * calls the API, `bootstrapAuth()`:
 *   1. reads the fragment and removes it from the address bar and the session history entry
 *      (`history.replaceState`), synchronously, before any network request;
 *   2. exchanges the code for the token with a same-origin `POST /api/auth/exchange` (JSON
 *      body; the service checks the page's Origin). The token arrives in a response body that
 *      no other origin can read;
 *   3. keeps the token in `sessionStorage` (this origin and this tab only; never
 *      `localStorage`, a cookie, a URL or a log line).
 * Every API request then carries `Authorization: Bearer <token>` (client.ts), and the event
 * WebSocket offers it as the subprotocol `aeroforge.token.<token>` (live.ts).
 *
 * A 401 anywhere (no token, a restarted server, a new tab) switches the app to a blocking
 * "sign in again" screen; nothing retries in a loop.
 */
import { createStore } from '../lib/store';

export const TOKEN_KEY = 'aeroforge.apiToken';
export const EXCHANGE_PATH = '/api/auth/exchange';
export const WS_PROTOCOL = 'aeroforge.v1';
export const WS_TOKEN_PREFIX = 'aeroforge.token.';
/** In-page event carrying a launch code from the desktop shell (see installLaunchListener). */
export const LAUNCH_EVENT = 'aeroforge:launch';
const LAUNCH_CODE_RE = /^[A-Za-z0-9_-]{16,256}$/;

export type AuthState = 'unknown' | 'ok' | 'required';
export interface Auth {
  state: AuthState;
  /** why sign-in is required (shown to the user; never contains the token or the code) */
  reason: string | null;
}

export const authStore = createStore<Auth>({ state: 'unknown', reason: null });

function storage(): Storage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null; // storage disabled
  }
}

export function getToken(): string | null {
  try {
    return storage()?.getItem(TOKEN_KEY) ?? null;
  } catch {
    return null;
  }
}

function setToken(token: string | null) {
  try {
    const s = storage();
    if (!s) return;
    if (token) s.setItem(TOKEN_KEY, token);
    else s.removeItem(TOKEN_KEY);
  } catch {
    /* storage disabled: the session then lasts until the next 401 */
  }
}

/** `Authorization` header for the current token, or nothing. */
export function authHeaders(): Record<string, string> {
  const t = getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

/** WebSocket subprotocol offer carrying the token (the server selects `aeroforge.v1`). */
export function wsProtocols(): string[] {
  const t = getToken();
  return t ? [WS_PROTOCOL, WS_TOKEN_PREFIX + t] : [WS_PROTOCOL];
}

/** The service refused our credential: forget it and ask the user to sign in again. */
export function markUnauthorized(reason = 'The API refused this session (the server was restarted, or this tab never signed in).') {
  setToken(null);
  if (authStore.get().state !== 'required') authStore.set({ state: 'required', reason });
}

/**
 * Read `#launch=<code>` and strip the whole fragment from the address bar and the current
 * history entry. A legacy `#token=` fragment is stripped too and never stored.
 */
export function takeLaunchCode(loc: Pick<Location, 'hash' | 'pathname' | 'search'> = location, hist: Pick<History, 'replaceState'> = history): string | null {
  const hash = loc.hash;
  if (!hash || hash === '#') return null;
  const params = new URLSearchParams(hash.slice(1));
  if (!params.has('launch') && !params.has('token')) return null;
  hist.replaceState(null, '', loc.pathname + loc.search);
  const code = params.get('launch');
  return code && LAUNCH_CODE_RE.test(code) ? code : null;
}

/**
 * A launch link opened in a tab that already shows the UI only changes the fragment (no page
 * load), so sign in again on `hashchange` when the new fragment carries a launch code.
 */
export function installLaunchListener(target: Pick<Window, 'addEventListener'> = window): void {
  target.addEventListener('hashchange', () => {
    if (/(^#|&)(launch|token)=/.test(location.hash)) void bootstrapAuth();
  });
  // The desktop app hands its launch code to the page by script (Tauri `eval`), not in a URL:
  // `dispatchEvent(new CustomEvent('aeroforge:launch', {detail: code}))` (docs/design/desktop-updater.md §3.4).
  target.addEventListener(LAUNCH_EVENT, (e: Event) => {
    const code = (e as CustomEvent<unknown>).detail;
    if (typeof code === 'string' && LAUNCH_CODE_RE.test(code)) void bootstrapAuth(code);
  });
}

/** Run once before the app renders (and again for a launch link, see above). Never throws. */
export async function bootstrapAuth(given?: string): Promise<Auth> {
  let code: string | null = given ?? null;
  if (!code) {
    try {
      code = takeLaunchCode();
    } catch {
      code = null;
    }
  }
  if (code) {
    try {
      const r = await fetch(EXCHANGE_PATH, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }),
        cache: 'no-store',
        credentials: 'omit',
        referrerPolicy: 'no-referrer',
      });
      const body = (await r.json().catch(() => null)) as { token?: unknown } | null;
      if (r.ok && typeof body?.token === 'string' && body.token) {
        setToken(body.token);
        authStore.set({ state: 'ok', reason: null });
        return authStore.get();
      }
      // A valid session in this tab survives a stale link (e.g. a reload of an old URL).
      if (!getToken()) {
        authStore.set({ state: 'required', reason: r.status === 401 ? 'This sign-in link has expired or was already used.' : `Sign-in failed (HTTP ${r.status}).` });
        return authStore.get();
      }
    } catch {
      if (!getToken()) {
        authStore.set({ state: 'required', reason: 'The API server is not reachable.' });
        return authStore.get();
      }
    }
  }
  authStore.set(getToken() ? { state: 'ok', reason: null } : { state: 'required', reason: 'This tab is not signed in.' });
  return authStore.get();
}
