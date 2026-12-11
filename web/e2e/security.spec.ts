/**
 * Token bootstrap and API access control against the LIVE service, through a real browser.
 * Runs in both Playwright projects: `dev` (Vite dev server on the UI port, proxying /api) and
 * `served` (the built UI served by aeroforge-server itself, --ui-dir). Nothing is mocked.
 *
 * Expectations (fixed before running; docs/api.md "Authentication", docs/modules/web.md):
 *  B1 Opening `<ui>/#launch=<code>` signs the tab in: the fragment is gone from the URL, the
 *     token is in this origin's sessionStorage only (not localStorage, not a cookie), no request
 *     URL or Referer carried the code or the token, and the event socket is open.
 *  B2 A launch code works once: replaying it gives 401.
 *  B3 Without the token the API answers 401 (HTTP and WebSocket); with it, 200 / 101.
 *  B4 A foreign Origin is refused (403) even with the valid token, for reads, writes, the
 *     launch-code exchange and the WebSocket; a page on another local origin can neither read
 *     API data nor open the event socket.
 *  B5 The WebSocket works from the UI origin with the token, and only from allowed origins.
 *  B6 A tab without a token, or with a used link, shows the sign-in screen and does not retry.
 *  B7 `aeroforge ui` opens the IDE signed in; its redirect page holds a code, not the token.
 *  B8 Served UI: strict CSP header (no inline script). Report files are fetched with the token
 *     and downloaded; report.html carries its own CSP.
 *  B9 The server's log never contains the token, nor a live launch code (RW2: it is in an owner-only file).
 */
import { expect, test as base, type Page } from '@playwright/test';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { API_LOG, API_ORIGIN, API_PORT, STATE_DIR, mintLaunchCode, raw, readToken, signIn, wsHandshake } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

/** A page on another local web origin (a different loopback port), as any local app could serve. */
const test = base.extend<{ foreign: string }>({
  // eslint-disable-next-line no-empty-pattern
  foreign: async ({}, provide) => {
    const srv = http.createServer((_req, res) => {
      res.writeHead(200, { 'content-type': 'text/html' });
      res.end('<!doctype html><title>other local app</title>');
    });
    await new Promise<void>((r) => srv.listen(0, '127.0.0.1', r));
    await provide(`http://127.0.0.1:${(srv.address() as AddressInfo).port}`);
    await new Promise<void>((r) => srv.close(() => r()));
  },
});

/** Open a WebSocket in the page; resolve with what happened (no token or URL is logged). */
async function pageSocket(page: Page, url: string, protocols: string[]) {
  return page.evaluate(
    ([u, p]) =>
      new Promise<{ opened: boolean; protocol: string; first: string | null }>((resolve) => {
        const ws = new WebSocket(u as string, p as string[]);
        let opened = false;
        const done = (first: string | null) => {
          resolve({ opened, protocol: ws.protocol, first });
          ws.close();
        };
        ws.onopen = () => (opened = true);
        ws.onmessage = (m) => {
          const t = (JSON.parse(String(m.data)) as { type: string }).type;
          if (t === 'subscribed') done(t);
        };
        ws.onclose = () => done(null);
        setTimeout(() => done(null), 10_000);
      }),
    [url, protocols] as const,
  );
}

test('B1/B2/B3/B5: launch link signs in; token only in sessionStorage; code single use', async ({ page, baseURL }) => {
  const token = readToken();
  const seen: { url: string; referer: string | undefined }[] = [];
  page.on('request', (r) => seen.push({ url: r.url(), referer: r.headers()['referer'] }));
  const code = await signIn(page, baseURL!);

  // B1: the address bar and history entry no longer hold the code
  expect(page.url()).toBe(`${baseURL}/`);
  const store = (await page.evaluate(
    '({ session: Object.fromEntries(Object.entries(sessionStorage)), local: Object.values(localStorage).join("\\n"), cookie: document.cookie })',
  )) as { session: Record<string, string>; local: string; cookie: string };
  expect(store.session['aeroforge.apiToken']).toBe(token);
  expect(store.local).not.toContain(token);
  expect(store.cookie).toBe('');
  expect(seen.length).toBeGreaterThan(3);
  for (const r of seen) {
    expect(r.url).not.toContain(token);
    expect(r.url.replace(/#.*$/, '')).not.toContain(code); // only the first navigation's fragment holds it
    expect(r.referer ?? '').not.toContain(code);
    expect(r.referer ?? '').not.toContain(token);
  }
  const navigations = seen.filter((r) => r.url.includes(code));
  expect(navigations.length).toBeLessThanOrEqual(1);

  // B2: the code was consumed by the UI
  const replay = await raw('POST', '/api/auth/exchange', { Origin: new URL(baseURL!).origin, 'Content-Type': 'application/json' }, JSON.stringify({ code }));
  expect(replay.status).toBe(401);
  expect(replay.body).not.toContain(token);

  // B3 in the browser: same-origin requests without the header are refused, with it accepted
  const statuses = await page.evaluate(async (t) => {
    const without = await fetch('/api/projects');
    const withTok = await fetch('/api/projects', { headers: { Authorization: `Bearer ${t}` } });
    return [without.status, withTok.status];
  }, token);
  expect(statuses).toEqual([401, 200]);

  // B5: the UI origin's socket with the token is accepted (aeroforge.v1 selected) …
  const wsUrl = `${baseURL!.replace(/^http/, 'ws')}/api/events`;
  const ok = await pageSocket(page, wsUrl, ['aeroforge.v1', `aeroforge.token.${token}`]);
  expect(ok).toEqual({ opened: true, protocol: 'aeroforge.v1', first: 'subscribed' });
  // … and refused without it (B3)
  const noTok = await pageSocket(page, wsUrl, ['aeroforge.v1']);
  expect(noTok.opened).toBe(false);
  const wrong = await pageSocket(page, wsUrl, ['aeroforge.v1', 'aeroforge.token.wrong']);
  expect(wrong.opened).toBe(false);
});

test('B3/B4/B5: raw requests: no token 401, token 200, foreign Origin 403 even with the token', async ({ baseURL }) => {
  const token = readToken();
  const auth = { Authorization: `Bearer ${token}` };
  const json = { 'Content-Type': 'application/json' };
  const ui = new URL(baseURL!).origin;
  expect((await raw('GET', '/api/projects')).status).toBe(401);
  expect((await raw('GET', '/api/projects', auth)).status).toBe(200);
  expect((await raw('GET', '/api/projects', { ...auth, Origin: ui })).status).toBe(200);
  for (const origin of ['http://evil.example', 'null', 'http://127.0.0.1:1', `${ui}.evil.example`]) {
    expect((await raw('GET', '/api/projects', { ...auth, Origin: origin })).status, origin).toBe(403);
    expect((await raw('PUT', '/api/settings', { ...auth, ...json, Origin: origin }, '{"execution": {}}')).status, origin).toBe(403);
  }
  // launch-code exchange: only a UI Origin can redeem; refused attempts do not burn the code
  const { code } = await mintLaunchCode(token);
  const body = JSON.stringify({ code });
  expect((await raw('POST', '/api/auth/exchange', json, body)).status).toBe(401); // no Origin: token required
  expect((await raw('POST', '/api/auth/exchange', { ...json, Origin: 'http://evil.example' }, body)).status).toBe(403);
  const good = await raw('POST', '/api/auth/exchange', { ...json, Origin: ui }, body);
  expect(good.status).toBe(200);
  expect(good.headers['cache-control']).toBe('no-store');
  expect(JSON.parse(good.body)).toEqual({ token });
  // minting needs the token
  expect((await raw('POST', '/api/auth/launch-code')).status).toBe(401);

  // WebSocket handshakes on the API port, status as the server answers them
  const protos = ['aeroforge.v1', `aeroforge.token.${token}`];
  expect(await wsHandshake({ origin: ui, protocols: protos })).toEqual({ status: 101, protocol: 'aeroforge.v1' });
  expect((await wsHandshake({ origin: ui, protocols: ['aeroforge.v1'] })).status).toBe(401);
  expect((await wsHandshake({ origin: 'http://evil.example', protocols: protos })).status).toBe(403);
  expect((await wsHandshake({ origin: 'http://127.0.0.1:1', protocols: protos })).status).toBe(403);
  expect((await wsHandshake({ origin: 'null', protocols: protos })).status).toBe(403);
  expect((await wsHandshake({ host: `attacker.example:${API_PORT}`, origin: `http://attacker.example:${API_PORT}`, protocols: protos })).status).toBe(421);
});

test('B4: a page on another local origin cannot read API data, the token, or open the socket', async ({ page, baseURL, foreign }) => {
  const token = readToken();
  await signIn(page, baseURL!);
  const other = await page.context().newPage();
  await other.goto(foreign);
  const attempt = await other.evaluate(
    async ([apiOrigin, ui, t]) => {
      const out: Record<string, string> = {};
      for (const [k, url, init] of [
        ['ui-proxy', `${ui}/api/projects`, { headers: { Authorization: `Bearer ${t}` } }],
        ['api', `${apiOrigin}/api/projects`, { headers: { Authorization: `Bearer ${t}` } }],
        ['api-simple', `${apiOrigin}/api/projects`, {}],
        ['exchange', `${apiOrigin}/api/auth/exchange`, { method: 'POST', body: '{"code":"x"}', headers: { 'Content-Type': 'text/plain' } }],
      ] as [string, string, RequestInit][]) {
        try {
          const r = await fetch(url, init);
          out[k] = `read ${r.status} ${(await r.text()).slice(0, 40)}`;
        } catch (e) {
          out[k] = `blocked ${(e as Error).name}`;
        }
      }
      out.session = JSON.stringify(Object.keys(sessionStorage));
      return out;
    },
    [API_ORIGIN, new URL(baseURL!).origin, token] as const,
  );
  // every cross-origin read is blocked by the browser (no CORS grant for this origin)
  expect(attempt['ui-proxy']).toMatch(/^blocked/);
  expect(attempt.api).toMatch(/^blocked/);
  expect(attempt['api-simple']).toMatch(/^blocked/);
  expect(attempt.exchange).toMatch(/^blocked/);
  expect(attempt.session).toBe('[]'); // sessionStorage is per origin (port included)
  // the event socket refuses this origin even with the real token (worst case)
  for (const ws of [`ws://127.0.0.1:${API_PORT}/api/events`, `${baseURL!.replace(/^http/, 'ws')}/api/events`]) {
    const r = await pageSocket(other, ws, ['aeroforge.v1', `aeroforge.token.${token}`]);
    expect(r.opened, ws).toBe(false);
  }
  await other.close();
});

test('B6: no token or a used link shows the sign-in screen and stops calling the API', async ({ browser, baseURL }) => {
  const ctx = await browser.newContext({ baseURL });
  const page = await ctx.newPage();
  let apiCalls = 0;
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.startsWith('/api/')) apiCalls++;
  });
  await page.goto('/');
  await expect(page.getByTestId('auth-required')).toBeVisible();
  await expect(page.getByTestId('auth-required')).toContainText('aeroforge ui');
  await page.waitForTimeout(3000);
  expect(apiCalls).toBe(0);
  // a used code
  const { code } = await mintLaunchCode();
  await raw('POST', '/api/auth/exchange', { Origin: new URL(baseURL!).origin, 'Content-Type': 'application/json' }, JSON.stringify({ code }));
  const before = apiCalls;
  await page.goto(`/#launch=${code}`);
  await expect(page.getByTestId('auth-required')).toContainText(/expired or was already used/);
  expect(page.url()).toBe(`${baseURL}/`);
  await page.waitForTimeout(3000);
  expect(apiCalls - before).toBe(1); // just the one exchange attempt, no loop
  await ctx.close();
});

test('B7: `aeroforge ui` opens the IDE signed in, via a redirect page that holds no token', async ({ page, baseURL }, info) => {
  test.skip(info.project.name !== 'served', 'the CLI opens the launch origin, which is the served UI');
  const token = readToken();
  const tmp = mkdtempSync(path.join(repoRoot, 'web', '.cache', 'browser-'));
  try {
    const recorder = path.join(tmp, 'record.cjs');
    const out = path.join(tmp, 'opened.txt');
    writeFileSync(recorder, `require('fs').writeFileSync(${JSON.stringify(out)}, process.argv[2]);`);
    const r = spawnSync('uv', ['run', '--no-sync', 'aeroforge', 'ui', '--port', String(API_PORT), '--state-dir', STATE_DIR], {
      cwd: repoRoot,
      env: { ...process.env, BROWSER: `${process.execPath} ${recorder} %s` },
      encoding: 'utf8',
      timeout: 60_000,
    });
    expect(r.status, r.stderr).toBe(0);
    expect(r.stdout + r.stderr).not.toContain(token);
    const opened = readFileSync(out, 'utf8').trim();
    expect(opened.startsWith('file://')).toBe(true);
    const pageFile = fileURLToPath(opened);
    const html = readFileSync(pageFile, 'utf8');
    expect(html).not.toContain(token);
    expect(html).toContain(`${API_ORIGIN}/#launch=`);
    await page.goto('about:blank');
    await page.evaluate(() => sessionStorage.clear()).catch(() => undefined);
    await page.goto(pathToFileURL(pageFile).href);
    await page.waitForURL(`${baseURL}/`);
    await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
    expect(await page.evaluate(() => sessionStorage.getItem('aeroforge.apiToken'))).toBe(token);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

test('B8: CSP on the served UI; reports are downloaded with the token and carry their own CSP', async ({ page, baseURL }, info) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  const token = readToken();
  const doc = await raw('GET', '/', {}, undefined, Number(new URL(baseURL!).port));
  if (info.project.name === 'served') {
    const csp = String(doc.headers['content-security-policy']);
    expect(csp).toBe(
      "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; " +
        `connect-src 'self' ws://127.0.0.1:${API_PORT}; manifest-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`,
    );
    expect(doc.headers['x-content-type-options']).toBe('nosniff');
    expect(doc.headers['referrer-policy']).toBe('no-referrer');
  }
  expect(doc.body).toContain('http-equiv="Content-Security-Policy"');
  expect(doc.body).toContain('<meta name="referrer" content="no-referrer"');

  // a project and a report through the API, then download it through the UI
  const auth = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
  const created = await raw('POST', '/api/projects', auth, JSON.stringify({ name: `csp ${info.project.name}`, model: JSON.parse(readFileSync(MODEL, 'utf8')) }));
  expect(created.status, created.body).toBe(201);
  const pid = (JSON.parse(created.body) as { id: string }).id;
  const job = JSON.parse((await raw('POST', `/api/projects/${pid}/reports`, auth, '{}')).body) as { id: string };
  let result: { id: string } | null = null;
  for (let i = 0; i < 240 && !result; i++) {
    const j = JSON.parse((await raw('GET', `/api/runs/${job.id}`, auth)).body) as { state: string; result: { id: string } | null };
    if (j.state !== 'running') {
      expect(j.state).toBe('completed');
      result = j.result;
    } else await new Promise((r) => setTimeout(r, 500));
  }
  expect(result).not.toBeNull();
  const served = await raw('GET', `/api/projects/${pid}/reports/${result!.id}/report.html`, { Authorization: `Bearer ${token}` });
  expect(served.headers['content-security-policy']).toMatch(/^sandbox; default-src 'none';.*frame-ancestors 'none'/);
  expect((await raw('GET', `/api/projects/${pid}/reports/${result!.id}/report.html`)).status).toBe(401);

  await signIn(page, baseURL!);
  await page.getByTestId(`project-${pid}`).click();
  await page.getByTestId('tab-report').click();
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId(`download-${result!.id}-report.html`).click()]);
  expect(download.url()).toMatch(/^blob:/);
  const file = await download.path();
  const html = readFileSync(file, 'utf8');
  expect(html).toContain(`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">`);
  expect(html).not.toContain('<script');
});

test('B9: the server log never contains the token, nor a live launch code', async () => {
  const token = readToken();
  const log = readFileSync(API_LOG, 'utf8');
  expect(log).not.toContain(token);
  // stdout is a file, not a terminal: the launch link goes to an owner-only file (RW2)
  expect(log).not.toContain('#launch=');
  const linkFile = path.join(STATE_DIR, 'server', `launch-url-${API_PORT}`);
  expect(log).toContain(linkFile);
  if (process.platform !== 'win32') expect(statSync(linkFile).mode & 0o777).toBe(0o600);
  expect(readFileSync(linkFile, 'utf8')).toMatch(new RegExp(`^${API_ORIGIN}/#launch=[A-Za-z0-9_-]{75}\n$`));
});
