/**
 * Independent verification (verify/web): static security, keyboard-map and contrast checks over
 * the web sources.
 *
 * Expectations (fixed before running):
 *  E-S1 No raw-HTML sinks in application code (dangerouslySetInnerHTML, innerHTML, outerHTML,
 *       insertAdjacentHTML, document.write, eval, new Function): user-entered names and notes
 *       are rendered as React text only.
 *  E-S2 Revision approval (`api.approveRevision`) is called only from src/panels/Explorer.tsx
 *       (a button handler and a palette command, both human UI actions). The Assistant panel
 *       imports neither the command registry nor anything that can reach approve.
 *  E-S3 index.html and the dev/preview server load nothing from another origin and bind
 *       127.0.0.1 only.
 *  E-S4 A Content-Security-Policy is declared (meta tag or server header) restricting scripts
 *       and connections to self.
 *  E-K1 Every shortcut in the documented keyboard map (docs/modules/web.md) is registered by a
 *       command in src, and vice versa.
 *  E-K2 Alt-letter shortcuts work on macOS, where Option+letter changes KeyboardEvent.key
 *       (US layout: Option+P → "π", Option+I → dead key) but KeyboardEvent.code stays "KeyP".
 *  E-A1 WCAG 2.x SC 1.4.3: text colour tokens have contrast ≥ 4.5:1 against the panel and
 *       chrome backgrounds (bg-0, bg-1, bg-2) in both themes (UI text is 10.5–14 px, so the
 *       large-text 3:1 exception does not apply). Contrast formula: WCAG 2.2 relative luminance.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { matches, parseCombo } from './lib/keys';

const srcDir = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(srcDir, '..');
const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((f) => {
    const p = path.join(dir, f);
    return statSync(p).isDirectory() ? files(p) : [p];
  });
const appSources = files(srcDir).filter((f) => /\.(ts|tsx)$/.test(f) && !/\.test\.ts$/.test(f) && !f.endsWith('schema.gen.ts'));
const read = (f: string) => readFileSync(f, 'utf8');
const rel = (f: string) => path.relative(webDir, f);

describe('E-S1: no raw HTML sinks', () => {
  it('none in application sources', () => {
    const sink = /dangerouslySetInnerHTML|\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|\beval\(|new Function\(/;
    expect(appSources.filter((f) => sink.test(read(f))).map(rel)).toEqual([]);
  });
});

describe('E-S2: approval is reachable only from the Explorer UI', () => {
  it('approveRevision call sites', () => {
    const callers = appSources.filter((f) => /\.approveRevision\(/.test(read(f))).map(rel);
    expect(callers).toEqual(['src/panels/Explorer.tsx']);
  });
  it('Assistant panel cannot reach commands or approval', () => {
    const a = read(path.join(srcDir, 'panels/Assistant.tsx'));
    expect(a).not.toMatch(/lib\/commands|runCommand|approve|setHead|proposeChange|setGraph/);
    // the only API calls it makes:
    expect([...new Set([...a.matchAll(/api\.(\w+)/g)].map((m) => m[1]))].sort()).toEqual([
      'assistantCancel',
      'assistantChat',
      'assistantConsent', // one-time consent to a partially restricted provider
      'assistantDeleteCreated',
      'assistantRefresh',
      'assistantSettings',
      'assistantStatus',
      'assistantUndo',
      'assistantWithdrawConsent',
    ]);
  });
});

describe('E-S3: local only', () => {
  it('index.html references no other origin', () => {
    const html = read(path.join(webDir, 'index.html'));
    const refs = [...html.matchAll(/\b(?:src|href)="([^"]+)"/g)].map((m) => m[1]!);
    expect(refs.filter((r) => !r.startsWith('/') && !r.startsWith('data:'))).toEqual([]);
  });
  it('dev and preview servers bind 127.0.0.1 with strictPort', () => {
    const v = read(path.join(webDir, 'vite.config.ts'));
    expect(v.match(/host:\s*'127\.0\.0\.1'/g)).toHaveLength(2);
    expect(v.match(/strictPort:\s*true/g)).toHaveLength(2);
    expect(v).not.toMatch(/host:\s*(true|'0\.0\.0\.0')/);
  });
});

describe('E-S4: CSP', () => {
  it('defect D4 (fixed): no Content-Security-Policy is declared for the UI', () => {
    const html = read(path.join(webDir, 'index.html'));
    const vite = read(path.join(webDir, 'vite.config.ts'));
    expect(/Content-Security-Policy/i.test(html) || /Content-Security-Policy/i.test(vite)).toBe(true);
  });
});

// docs/modules/web.md "Keyboard map" (a3efb39), expanded: "Alt+1 … Alt+6", "F / O / I / Shift+F / T / S".
const DOCUMENTED = [
  'Mod+K', 'Mod+Shift+P', 'Mod+,', 'Mod+Shift+L', 'Mod+Shift+R', 'Mod+Alt+N', 'Mod+Shift+E', 'Mod+Enter', 'Mod+Shift+Enter',
  'Mod+R', 'Mod+.', 'Mod+Shift+K', 'Alt+1', 'Alt+2', 'Alt+3', 'Alt+4', 'Alt+5', 'Alt+6', 'Alt+P', 'Alt+I', 'Alt+0',
  'F', 'O', 'I', 'Shift+F', 'T', 'S', 'Escape',
];

describe('E-K1: keyboard map matches the registered commands', () => {
  it('same set', () => {
    const registered = appSources.flatMap((f) => [...read(f).matchAll(/shortcut:\s*'([^']+)'/g)].map((m) => m[1]!));
    expect(new Set(registered).size).toBe(registered.length); // no duplicate bindings
    expect([...registered].sort()).toEqual([...DOCUMENTED].sort());
  });
  it('the documented table still lists these keys', () => {
    const doc = read(path.resolve(webDir, '../docs/modules/web.md'));
    for (const k of ['Mod+K', 'Mod+Shift+P', 'Mod+Alt+N', 'Mod+.', 'Alt+1 … Alt+6', 'Alt+P / Alt+I', 'F / O / I / Shift+F / T / S']) expect(doc).toContain(k);
  });
});

describe('E-K2: Alt-letter shortcuts on macOS', () => {
  const ev = (key: string, code: string) => ({ key, code, altKey: true, metaKey: false, ctrlKey: false, shiftKey: false });
  it('Alt+digit works via the code fallback', () => {
    expect(matches(ev('¡', 'Digit1'), parseCombo('Alt+1'), true)).toBe(true);
  });
  it('defect D5 (fixed): Alt+P / Alt+I never match on macOS (Option changes e.key; no code fallback for letters)', () => {
    expect(matches(ev('π', 'KeyP'), parseCombo('Alt+P'), true)).toBe(true);
    expect(matches(ev('Dead', 'KeyI'), parseCombo('Alt+I'), true)).toBe(true);
  });
});

// ------------------------------------------------------------------------------------------
const css = read(path.join(srcDir, 'styles/tokens.css'));
function themeTokens(selector: string): Record<string, string> {
  const i = css.indexOf(selector);
  if (i < 0) throw new Error(`selector ${selector} not in tokens.css`);
  const body = css.slice(i, css.indexOf('}', i));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})\b/g)].map((m) => [m[1]!, m[2]!]));
}
const lum = (hex: string) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
};
const contrast = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};
const THEMES = { light: themeTokens(":root[data-theme='light']"), dark: themeTokens(":root[data-theme='dark'] {") };
const BGS = ['bg-0', 'bg-1', 'bg-2'];
const failures = (fgs: string[]) =>
  Object.entries(THEMES).flatMap(([name, t]) =>
    fgs.flatMap((fg) => BGS.filter((bg) => contrast(t[fg]!, t[bg]!) < 4.5).map((bg) => `${name} ${fg}/${bg} ${contrast(t[fg]!, t[bg]!).toFixed(2)}`)),
  );

describe('E-A1: text contrast (WCAG 1.4.3, ≥ 4.5:1)', () => {
  it('sanity: WCAG formula gives 21:1 for black on white', () => expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 10));
  it('primary text, accent and error/ok/warn colours pass', () => {
    expect(failures(['fg-0', 'fg-1', 'accent', 'err', 'warn', 'ok'])).toEqual([]);
  });
  it('defect D7 (fixed): .faint (fg-3), .dim (fg-2) on inputs, and the stale/unavailable state colours are below 4.5:1', () => {
    expect(failures(['fg-2', 'fg-3', 'st-stale', 'st-unavailable'])).toEqual([]);
  });
});

/*
 * E-L1 (expectation fixed before running): the production bundle redistributes the npm runtime
 * closure (MIT: react, react-dom, scheduler, three, uplot, openapi-fetch,
 * openapi-typescript-helpers). MIT requires the copyright and permission notice to accompany
 * copies, and the bundle keeps no licence comments, so THIRD_PARTY_NOTICES.md must list each.
 */
describe('E-L1: notices for bundled npm packages', () => {
  const lock = JSON.parse(read(path.join(webDir, 'package-lock.json'))) as { packages: Record<string, { dev?: boolean; license?: string }> };
  const runtime = Object.entries(lock.packages)
    .filter(([k, v]) => k && !v.dev)
    .map(([k]) => k.replace(/^.*node_modules\//, ''));
  it('runtime closure is MIT only (GPL-3.0-or-later compatible)', () => {
    expect(runtime.length).toBeGreaterThan(0);
    for (const k of runtime) expect(lock.packages[`node_modules/${k}`]!.license, k).toBe('MIT');
  });
  it('defect D9 (fixed): THIRD_PARTY_NOTICES.md does not cover the bundled npm packages', () => {
    const notices = read(path.resolve(webDir, '../THIRD_PARTY_NOTICES.md'));
    expect(runtime.filter((k) => !new RegExp(`(^|[\\s/#])${k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'm').test(notices))).toEqual([]);
  });
});
