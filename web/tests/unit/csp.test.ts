/**
 * Content-Security-Policy (verify/web D4): the policy builder in csp.ts and its placeholder in
 * index.html. The policy strings are compared exactly, so any widening shows up here.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { CSP_PLACEHOLDER, cspDirectives, cspString, HEADER_ONLY_DIRECTIVES, wsOriginOf } from '../../csp';

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');

describe('CSP', () => {
  it('the header the service sends with the built UI is the build policy plus frame-ancestors', () => {
    // python/aeroforge/server/app.py `ui_csp(host)`: its string literals, joined, with {host}
    const py = readFileSync(path.resolve(webDir, '../python/aeroforge/server/app.py'), 'utf8');
    const fn = py.slice(py.indexOf('def ui_csp('), py.indexOf('class _UiFiles'));
    const literal = [...fn.slice(fn.indexOf('return (')).matchAll(/f?"([^"]*)"/g)].map((m) => m[1]).join('');
    expect(literal.replace('{host}', '127.0.0.1:47610')).toBe(`${cspString('build', 'http://127.0.0.1:47610')}; ${HEADER_ONLY_DIRECTIVES}`);
  });
  it('build policy: self only, no inline code, connections only to the UI origin (http + ws)', () => {
    expect(cspString('build', 'http://127.0.0.1:47611')).toBe(
      "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; " +
        "connect-src 'self' ws://127.0.0.1:47611; manifest-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'",
    );
  });
  it('build policy never allows inline code, eval or wildcard/external sources', () => {
    const all = Object.values(cspDirectives('build', 'https://ide.example.test')).flat();
    for (const bad of ["'unsafe-inline'", "'unsafe-eval'", "'unsafe-hashes'", '*', 'http:', 'https:', 'ws:', 'wss:', 'blob:']) expect(all).not.toContain(bad);
    expect(cspDirectives('build', 'https://ide.example.test')['connect-src']).toEqual(["'self'", 'wss://ide.example.test']);
  });
  it('dev policy adds only the inline allowances Vite dev needs', () => {
    const b = cspDirectives('build', 'http://127.0.0.1:47611');
    const d = cspDirectives('dev', 'http://127.0.0.1:47611');
    expect(d['script-src']).toEqual(["'self'", "'unsafe-inline'"]);
    expect(d['style-src']).toEqual(["'self'", "'unsafe-inline'"]);
    expect({ ...d, 'script-src': b['script-src'], 'style-src': b['style-src'] }).toEqual(b);
  });
  it('ws origin follows the page scheme', () => {
    expect(wsOriginOf('http://127.0.0.1:47611')).toBe('ws://127.0.0.1:47611');
    expect(wsOriginOf('https://a.example:8443/x')).toBe('wss://a.example:8443');
    expect(() => wsOriginOf('ftp://a')).toThrow();
  });
  it('index.html declares the meta tag before any script, filled by vite.config.ts', () => {
    const html = readFileSync(path.join(webDir, 'index.html'), 'utf8');
    const meta = html.indexOf(`<meta http-equiv="Content-Security-Policy" content="${CSP_PLACEHOLDER}" />`);
    expect(meta).toBeGreaterThan(0);
    expect(meta).toBeLessThan(html.indexOf('<script'));
    expect(html).not.toMatch(/<script(?![^>]*\bsrc=)[^>]*>/); // no inline scripts
    expect(readFileSync(path.join(webDir, 'vite.config.ts'), 'utf8')).toMatch(/plugins: \[react\(\), csp\(\)\]/);
  });
});
