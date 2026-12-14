/// <reference lib="dom" />
/**
 * Independent check: the served UI's security headers as two established browser engines
 * enforce them (Chromium in the `served` project; WebKit, the engine of the desktop app's
 * WKWebView, in `served-webkit`, enabled with AEROFORGE_E2E_WEBKIT=1). Nothing is mocked.
 *
 * References: W3C CSP Level 3 (§6.7.2.8: 'self' matches ws:/wss: on the page's host and port;
 * directive names §6), Fetch §3.6 (X-Content-Type-Options), W3C Referrer Policy §3 (tokens),
 * HTML §7.1.3 (Cross-Origin-Opener-Policy values).
 *
 *  P2.1 Sign-in by launch link on the API's own origin; the event socket opens although the
 *       build's meta policy names another port's ws origin (the desktop situation); no CSP
 *       violation during sign-in and a project listing; no console warning about a directive.
 *  P2.2 Injected inline script, inline handler, eval, new Function, string setTimeout,
 *       javascript: URL, data: and external scripts do not run; violations are reported; a fetch
 *       to another origin is blocked.
 *  P2.3 Another local origin cannot frame the served UI (frame-ancestors 'none').
 *  P2.4 Header values are valid per their specifications.
 *  G5   Token bootstrap in the engine: the exchange is a JSON POST with no Referer and no Cookie;
 *       the token lives in sessionStorage only; no later request URL holds the code or token;
 *       index.html has the no-referrer meta tag.
 *  G6   A rebound Host gets 421 Misdirected Request (RFC 9110 §15.5.20), over HTTP and on the
 *       WebSocket handshake.
 */
import {
  expect,
  test as base,
  type ConsoleMessage,
  type Page,
  type Request,
} from "@playwright/test";
import http from "node:http";
import type { AddressInfo } from "node:net";
import {
  API_ORIGIN,
  API_PORT,
  mintLaunchCode,
  raw,
  readToken,
  signIn,
  wsHandshake,
} from "./fixtures";

const test = base.extend<{ foreign: string }>({
  // eslint-disable-next-line no-empty-pattern
  foreign: async ({}, provide) => {
    const srv = http.createServer((req, res) => {
      res.writeHead(200, { "content-type": "text/html" });
      const target = new URL(req.url ?? "/", "http://x").searchParams.get(
        "frame",
      );
      res.end(
        `<!doctype html><title>other local app</title>${target ? `<iframe id="f" src="${target.replace(/"/g, "")}"></iframe>` : ""}`,
      );
    });
    await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    await provide(`http://127.0.0.1:${(srv.address() as AddressInfo).port}`);
    await new Promise<void>((r) => srv.close(() => r()));
  },
});

/** CSP Level 3 directive names (W3C CSP3 §6, plus the navigation/reporting directives). */
const CSP3_DIRECTIVES = new Set([
  "child-src",
  "connect-src",
  "default-src",
  "font-src",
  "frame-src",
  "img-src",
  "manifest-src",
  "media-src",
  "object-src",
  "script-src",
  "script-src-elem",
  "script-src-attr",
  "style-src",
  "style-src-elem",
  "style-src-attr",
  "worker-src",
  "base-uri",
  "sandbox",
  "form-action",
  "frame-ancestors",
  "report-uri",
  "report-to",
  "webrtc",
  "upgrade-insecure-requests",
]);
/** W3C Referrer Policy §3 tokens. */
const REFERRER_POLICIES = new Set([
  "no-referrer",
  "no-referrer-when-downgrade",
  "same-origin",
  "origin",
  "strict-origin",
  "origin-when-cross-origin",
  "strict-origin-when-cross-origin",
  "unsafe-url",
]);
/** HTML §7.1.3 COOP values. */
const COOP_VALUES = new Set([
  "unsafe-none",
  "same-origin-allow-popups",
  "same-origin",
  "noopener-allow-popups",
]);

const cspConsole = (m: ConsoleMessage) =>
  /content.security.policy|directive/i.test(m.text());

async function recordViolations(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __v: string[] };
    w.__v = [];
    document.addEventListener("securitypolicyviolation", (e) =>
      w.__v.push(`${e.effectiveDirective} ${e.blockedURI}`),
    );
  });
}

test("P2.1: sign-in on the served origin opens the socket with no CSP violation", async ({
  browser,
}) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const warnings: string[] = [];
  page.on("console", (m) => {
    if (cspConsole(m)) warnings.push(m.text());
  });
  await recordViolations(page);
  await signIn(page, API_ORIGIN); // waits for the event socket: data-state="open"
  const meta = await page
    .locator('meta[http-equiv="Content-Security-Policy"]')
    .getAttribute("content");
  // the meta policy names a ws origin on another port, so only 'self' can admit this socket
  expect(meta).toMatch(/connect-src 'self' ws:\/\/127\.0\.0\.1:\d+/);
  expect(meta).not.toContain(`ws://${new URL(API_ORIGIN).host}`);
  await page.waitForTimeout(1500);
  const violations = await page.evaluate(
    () => (window as unknown as { __v: string[] }).__v,
  );
  expect(violations).toEqual([]);
  expect(warnings).toEqual([]);
  await ctx.close();
});

test("P2.2: injected script, eval and exfiltration are blocked on the served origin", async ({
  browser,
}) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signIn(page, API_ORIGIN);
  const r = await page.evaluate(async () => {
    const w = window as unknown as Record<string, unknown>;
    const violations: string[] = [];
    document.addEventListener("securitypolicyviolation", (e) =>
      violations.push(`${e.effectiveDirective} ${e.blockedURI}`),
    );
    const add = (el: Element) => document.body.append(el);
    const s1 = document.createElement("script");
    s1.textContent = "window.__p_inline = 1";
    add(s1);
    const d = document.createElement("div");
    d.innerHTML =
      '<img src="/p2-missing.png" onerror="window.__p_handler = 1">';
    add(d);
    // run eval/new Function from a later task (a driver's own evaluate may be exempt)
    setTimeout(() => {
      try {
        (0, eval)("window.__p_eval = 1");
      } catch {
        /* blocked */
      }
      try {
        new Function("window.__p_function = 1")();
      } catch {
        /* blocked */
      }
      try {
        (setTimeout as unknown as (code: string, ms: number) => void)(
          "window.__p_timeout = 1",
          0,
        );
      } catch {
        /* blocked */
      }
    }, 50);
    const a = document.createElement("a");
    a.href = "javascript:window.__p_jsurl=1";
    add(a);
    a.click();
    const s2 = document.createElement("script");
    s2.src = "data:text/javascript,window.__p_data=1";
    add(s2);
    const s3 = document.createElement("script");
    s3.src = "http://127.0.0.1:9/p2.js";
    add(s3);
    let exfil = "sent";
    try {
      await fetch("http://127.0.0.1:9/steal", { mode: "no-cors" });
    } catch (e) {
      exfil = `blocked ${(e as Error).name}`;
    }
    await new Promise((res) => setTimeout(res, 1500));
    const keys = [
      "__p_inline",
      "__p_handler",
      "__p_eval",
      "__p_function",
      "__p_timeout",
      "__p_jsurl",
      "__p_data",
    ];
    return { ran: keys.filter((k) => w[k] === 1), violations, exfil };
  });
  expect(r.ran).toEqual([]);
  expect(r.exfil).toMatch(/^blocked/);
  const dirs = r.violations.map((v) => v.split(" ")[0]);
  expect(
    dirs.some((x) => x.startsWith("script-src")),
    r.violations.join("; "),
  ).toBe(true);
  expect(dirs, r.violations.join("; ")).toContain("connect-src");
  // the external script was refused by policy (a violation names it), not merely unreachable
  expect(
    r.violations.some(
      (v) => v.startsWith("script-src") && v.includes("127.0.0.1:9"),
    ),
    r.violations.join("; "),
  ).toBe(true);
  await ctx.close();
});

test("P2.3: another local origin cannot frame the served UI", async ({
  browser,
  foreign,
}) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  // positive control: the same harness frames another local origin that does not forbid it
  const plain = http.createServer((_req, res) => {
    res.writeHead(200, { "content-type": "text/html" });
    res.end("<!doctype html><title>frameable page</title><p>ok</p>");
  });
  await new Promise<void>((r) => plain.listen(0, "127.0.0.1", r));
  const other = `http://127.0.0.1:${(plain.address() as AddressInfo).port}`;
  try {
    await page.goto(`${foreign}/?frame=${encodeURIComponent(`${other}/`)}`);
    await page.waitForTimeout(2000);
    const control = page.frames().find((f) => f !== page.mainFrame());
    expect(new URL(control!.url()).origin).toBe(other);
    expect(await control!.evaluate(() => document.title)).toBe(
      "frameable page",
    );
  } finally {
    await new Promise<void>((r) => plain.close(() => r()));
  }
  await page.goto(`${foreign}/?frame=${encodeURIComponent(`${API_ORIGIN}/`)}`);
  await page.waitForTimeout(2000);
  const child = page.frames().find((f) => f !== page.mainFrame());
  expect(child).toBeDefined();
  const hasUi = await child!
    .evaluate(
      () =>
        Boolean(document.getElementById("root")) ||
        document.title === "AeroForge",
    )
    .catch(() => false);
  expect(hasUi).toBe(false);
  await ctx.close();
});

test("P2.4: the served UI headers are valid per their specifications", async () => {
  readToken(); // the server is up and this run's token file exists
  const r = await raw("GET", "/");
  expect(r.status).toBe(200);
  const h = r.headers as Record<string, string>;
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(REFERRER_POLICIES.has(h["referrer-policy"].trim())).toBe(true);
  expect(COOP_VALUES.has(h["cross-origin-opener-policy"].trim())).toBe(true);
  expect(h["cross-origin-opener-policy"].trim()).toBe("same-origin"); // W214
  const names = h["content-security-policy"]
    .split(";")
    .map((d) => d.trim().split(/\s+/)[0])
    .filter(Boolean);
  expect(names.filter((n) => !CSP3_DIRECTIVES.has(n))).toEqual([]);
  expect(new Set(names).size).toBe(names.length); // a repeated directive is ignored by CSP3 §2.2.1
});

test("G5: the exchange and the token stay out of URLs, Referer, cookies and localStorage", async ({
  browser,
}) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  type Seen = {
    url: string;
    method: string;
    headers: Record<string, string>;
    body: string | null;
    sent: boolean;
    nav: boolean;
  };
  const seen: Seen[] = [];
  const byReq = new Map<Request, Seen>();
  // Once a request has finished, allHeaders() gives the headers actually sent; Chromium's
  // provisional headers() list an empty `referer` entry even when no Referer goes on the wire.
  // (WebKit never reports the first navigation as finished: its provisional headers are kept.)
  page.on("request", (q) => {
    const r = {
      url: q.url(),
      method: q.method(),
      headers: q.headers(),
      body: q.postData(),
      sent: false,
      nav: q.isNavigationRequest(),
    };
    seen.push(r);
    byReq.set(q, r);
  });
  const settle = async (q: Request) => {
    const r = byReq.get(q);
    if (r) Object.assign(r, { headers: await q.allHeaders(), sent: true });
  };
  page.on("requestfinished", settle);
  page.on("requestfailed", settle);
  const { code } = await mintLaunchCode();
  await page.goto(`${API_ORIGIN}/#launch=${code}`);
  await expect(page.getByTestId("connection")).toHaveAttribute(
    "data-state",
    "open",
  );
  const token = readToken();
  await expect
    .poll(() => seen.filter((r) => !r.sent && !r.nav).map((r) => r.url))
    .toEqual([]);
  const ex = seen.filter(
    (r) => new URL(r.url).pathname === "/api/auth/exchange",
  );
  expect(ex.length).toBe(1);
  expect(ex[0].method).toBe("POST");
  expect(ex[0].headers["content-type"] ?? "").toMatch(/^application\/json/);
  expect(JSON.parse(ex[0].body ?? "null")).toEqual(
    expect.objectContaining({ code }),
  );
  for (const r of seen) {
    const h = Object.fromEntries(
      Object.entries(r.headers).map(([k, v]) => [k.toLowerCase(), v]),
    );
    expect(h.referer, r.url).toBeUndefined();
    expect(h.cookie, r.url).toBeUndefined();
    expect(r.url.includes(token), r.url).toBe(false);
  }
  // only the first navigation carried the code (in its fragment, never sent)
  for (const r of seen.slice(1))
    expect(r.url.includes(code), r.url).toBe(false);
  const store = await page.evaluate(() => ({
    session: Object.keys(sessionStorage).map(
      (k) => sessionStorage.getItem(k) ?? "",
    ),
    local: Object.keys(localStorage).map((k) => localStorage.getItem(k) ?? ""),
    cookie: document.cookie,
    hash: location.hash,
    referrerMeta:
      document
        .querySelector('meta[name="referrer"]')
        ?.getAttribute("content") ?? null,
  }));
  expect(store.session).toContain(token);
  expect(store.local.some((v) => v.includes(token))).toBe(false);
  expect(store.cookie).toBe("");
  expect(store.hash).toBe("");
  expect(store.referrerMeta).toBe("no-referrer");
  await ctx.close();
});

test("G6: a rebound Host gets 421 over HTTP and on the WebSocket handshake", async () => {
  const token = readToken();
  const rebound = `attacker.example:${API_PORT}`;
  const r = await raw("GET", "/api/session", {
    Host: rebound,
    Authorization: `Bearer ${token}`,
  });
  expect(r.status).toBe(421);
  const ws = await wsHandshake({
    host: rebound,
    origin: API_ORIGIN,
    protocols: ["aeroforge.v1", `aeroforge.token.${token}`],
  });
  expect(ws.status).toBe(421);
  // control: the same requests with the real Host are accepted
  expect(
    (await raw("GET", "/api/session", { Authorization: `Bearer ${token}` }))
      .status,
  ).toBe(200);
  expect(
    (
      await wsHandshake({
        origin: API_ORIGIN,
        protocols: ["aeroforge.v1", `aeroforge.token.${token}`],
      })
    ).status,
  ).toBe(101);
});
