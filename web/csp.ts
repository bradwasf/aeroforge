/**
 * Content-Security-Policy for the web UI (verify/web D4). Used by vite.config.ts to fill the
 * `<meta http-equiv="Content-Security-Policy">` placeholder in index.html, and documented as a
 * response header for production in docs/modules/web.md.
 *
 * The browser reaches the API only through the UI's own origin: every HTTP call is a relative
 * `/api/...` and the event socket is `ws(s)://<page host>/api/events` (src/api/client.ts), with
 * Vite's dev/preview proxy or a production reverse proxy forwarding to the service. So the API
 * origin as the browser sees it is the UI origin, and `connect-src` allows exactly that origin
 * over http(s) ('self') and ws(s) (listed explicitly: older engines do not let 'self' match ws:).
 *
 * Build policy: no inline script or style, no eval, no external origins, no plugins, no
 * framing of other content, no form posts, no <base> rewriting. React sets inline `style`
 * through the CSSOM, which `style-src` does not restrict.
 *
 * Dev policy (Vite dev server only): adds 'unsafe-inline' to script-src for the React Fast
 * Refresh preamble (an inline module script) and to style-src for the <style> elements Vite
 * injects for CSS hot reload. Never used for `vite build`.
 */
export type CspMode = 'build' | 'dev';

/** `http://host:port` → `ws://host:port` (https → wss). */
export function wsOriginOf(origin: string): string {
  const u = new URL(origin);
  if (u.protocol !== 'http:' && u.protocol !== 'https:') throw new Error(`UI origin must be http(s): ${origin}`);
  return `${u.protocol === 'https:' ? 'wss' : 'ws'}://${u.host}`;
}

export function cspDirectives(mode: CspMode, uiOrigin: string): Record<string, string[]> {
  const dev = mode === 'dev';
  return {
    'default-src': ["'none'"],
    'script-src': ["'self'", ...(dev ? ["'unsafe-inline'"] : [])],
    'style-src': ["'self'", ...(dev ? ["'unsafe-inline'"] : [])],
    'img-src': ["'self'", 'data:'], // data: for the inline SVG favicon
    'font-src': ["'self'"],
    'connect-src': ["'self'", wsOriginOf(uiOrigin)],
    'manifest-src': ["'self'"],
    'object-src': ["'none'"],
    'base-uri': ["'none'"],
    'form-action': ["'none'"],
  };
}

export function cspString(mode: CspMode, uiOrigin: string): string {
  return Object.entries(cspDirectives(mode, uiOrigin))
    .map(([k, v]) => `${k} ${v.join(' ')}`)
    .join('; ');
}

/**
 * Header-only directives recommended in production (a <meta> CSP cannot set them):
 * `frame-ancestors 'none'` stops other sites from framing the IDE.
 */
export const HEADER_ONLY_DIRECTIVES = "frame-ancestors 'none'";

export const CSP_PLACEHOLDER = '__AEROFORGE_CSP__';
