/**
 * Shared e2e fixtures: sign-in against the REAL service (docs/modules/web.md "Token bootstrap").
 *
 * The API requires its per-start token on every non-public request. The specs therefore use:
 *  - `page`: signed in the way a user is. A single-use launch code is minted from the running
 *    server (`POST /api/auth/launch-code` with the token, the same call `aeroforge ui` makes),
 *    and the page opens `<ui>/#launch=<code>`. The UI exchanges the code and keeps the token in
 *    sessionStorage, which survives the specs' own `page.goto('/')` in the same tab.
 *  - `request`: Playwright's API client with `Authorization: Bearer <token>` (a script-style
 *    client, no Origin), used by specs to cross-check values against the API.
 * The token is read from the server's owner-only token file under the e2e state directory.
 */
import { test as base, expect, request as pwRequest, type Page } from '@playwright/test';
import { readFileSync, statSync } from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const API_PORT = Number(process.env.AEROFORGE_E2E_API_PORT ?? 47610);
export const UI_PORT = Number(process.env.AEROFORGE_E2E_UI_PORT ?? 47611);
export const API_ORIGIN = `http://127.0.0.1:${API_PORT}`;
export const STATE_DIR = process.env.AEROFORGE_E2E_STATE ?? path.join(webDir, '.cache', 'e2e-state');
export const API_LOG = process.env.AEROFORGE_E2E_API_LOG ?? path.join(webDir, '.cache', 'e2e-api.log');
export const TOKEN_FILE = path.join(STATE_DIR, 'server', `api-token-${API_PORT}`);

export function readToken(): string {
  if (process.platform !== 'win32') {
    const mode = statSync(TOKEN_FILE).mode & 0o777;
    if (mode !== 0o600) throw new Error(`${TOKEN_FILE} has mode ${mode.toString(8)}, expected 600`);
  }
  return readFileSync(TOKEN_FILE, 'utf8').trim();
}

export interface RawResponse {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: string;
}

/** A raw HTTP request to the API port (exact headers; nothing added but Host). */
export function raw(method: string, pathname: string, headers: Record<string, string> = {}, body?: string, port = API_PORT): Promise<RawResponse> {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: '127.0.0.1', port, method, path: pathname, headers: { Host: `127.0.0.1:${port}`, ...headers, ...(body !== undefined ? { 'Content-Length': String(Buffer.byteLength(body)) } : {}) } },
      (res) => {
        let data = '';
        res.setEncoding('utf8');
        res.on('data', (c: string) => (data += c));
        res.on('end', () => resolve({ status: res.statusCode ?? 0, headers: res.headers, body: data }));
      },
    );
    req.on('error', reject);
    if (body !== undefined) req.write(body);
    req.end();
  });
}

/**
 * WebSocket opening handshake on the raw socket; resolves with the HTTP status the server
 * answers (101 = accepted) and the selected subprotocol.
 */
export function wsHandshake(opts: { port?: number; host?: string; origin?: string; protocols?: string[] }): Promise<{ status: number; protocol: string | undefined }> {
  const port = opts.port ?? API_PORT;
  const headers: Record<string, string> = {
    Host: opts.host ?? `127.0.0.1:${port}`,
    Connection: 'Upgrade',
    Upgrade: 'websocket',
    'Sec-WebSocket-Version': '13',
    'Sec-WebSocket-Key': Buffer.from('aeroforge-e2e-k!').toString('base64'),
  };
  if (opts.origin) headers.Origin = opts.origin;
  if (opts.protocols) headers['Sec-WebSocket-Protocol'] = opts.protocols.join(', ');
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: '/api/events', headers });
    req.on('upgrade', (res, socket) => {
      socket.destroy();
      resolve({ status: res.statusCode ?? 0, protocol: res.headers['sec-websocket-protocol'] as string | undefined });
    });
    req.on('response', (res) => {
      res.resume();
      resolve({ status: res.statusCode ?? 0, protocol: undefined });
    });
    req.on('error', reject);
    req.end();
  });
}

/** Mint a single-use launch code (what `aeroforge ui` does). */
export async function mintLaunchCode(token = readToken()): Promise<{ code: string; url: string }> {
  const r = await raw('POST', '/api/auth/launch-code', { Authorization: `Bearer ${token}` });
  if (r.status !== 200) throw new Error(`launch-code → HTTP ${r.status}`);
  return JSON.parse(r.body) as { code: string; url: string };
}

/** Sign a page in through the UI's real bootstrap: open `<baseURL>/#launch=<code>`. */
export async function signIn(page: Page, baseURL: string): Promise<string> {
  const { code } = await mintLaunchCode();
  await page.goto(`${baseURL}/#launch=${code}`);
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  return code;
}

export const test = base.extend<{ apiToken: string }>({
  // eslint-disable-next-line no-empty-pattern
  apiToken: async ({}, provide) => provide(readToken()),
  page: async ({ page, baseURL }, provide) => {
    await signIn(page, baseURL!);
    await provide(page);
  },
  request: async ({ baseURL, apiToken }, provide) => {
    const ctx = await pwRequest.newContext({ baseURL, extraHTTPHeaders: { Authorization: `Bearer ${apiToken}` } });
    await provide(ctx);
    await ctx.dispose();
  },
});
export { expect };
export type { APIRequestContext, Page } from '@playwright/test';
