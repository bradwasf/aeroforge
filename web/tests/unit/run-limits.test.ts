/**
 * Run limits: the service enforces the execution limits while a run executes, so the UI neither
 * asks for a pre-run estimate nor sends `override_budget` (keeping graph limits above the
 * defaults is a human-session API option the UI does not offer).
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const srcDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../src');
const files = (d: string): string[] => readdirSync(d).flatMap((f) => (statSync(path.join(d, f)).isDirectory() ? files(path.join(d, f)) : [path.join(d, f)]));
const app = files(srcDir).filter((f) => /\.tsx?$/.test(f) && !/\.test\.ts$/.test(f) && !f.endsWith('schema.gen.ts'));
const rel = (f: string) => path.relative(srcDir, f);

describe('run limits', () => {
  it('no source file sends override_budget: true', () => {
    expect(app.filter((f) => /override_budget:\s*(?!\s|false\b)/.test(readFileSync(f, 'utf8'))).map(rel)).toEqual([]);
  });
  it('the pre-run estimate endpoint is not used', () => {
    expect(app.filter((f) => /\/estimate['"`]/.test(readFileSync(f, 'utf8'))).map(rel)).toEqual([]);
  });
});
