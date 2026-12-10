#!/usr/bin/env node
/**
 * Fails if any package in package-lock.json declares a licence outside the allow-list
 * (permissive or GPL-3.0-compatible). `npm run licenses`; prints a summary by licence.
 * SPDX expressions with OR pass if any alternative is allowed; AND requires all.
 */
import { readFileSync } from 'node:fs';

const ALLOWED = new Set([
  'MIT', 'ISC', 'BSD-2-Clause', 'BSD-3-Clause', 'Apache-2.0', '0BSD', 'CC0-1.0', 'Unlicense',
  'BlueOak-1.0.0', 'Python-2.0', 'MPL-2.0', 'CC-BY-4.0', 'Zlib', 'GPL-3.0-or-later', 'LGPL-3.0-or-later',
]);

const ok = (expr) => {
  const e = expr.replace(/[()]/g, ' ').trim();
  if (/\bOR\b/.test(e)) return e.split(/\bOR\b/).some((p) => ok(p));
  if (/\bAND\b/.test(e)) return e.split(/\bAND\b/).every((p) => ok(p));
  return ALLOWED.has(e.trim());
};

const lock = JSON.parse(readFileSync(new URL('../package-lock.json', import.meta.url), 'utf8'));
const by = new Map();
const bad = [];
for (const [path, meta] of Object.entries(lock.packages)) {
  if (!path) continue;
  const name = path.replace(/.*node_modules\//, '');
  const lic = typeof meta.license === 'string' ? meta.license : 'UNKNOWN';
  by.set(lic, (by.get(lic) ?? 0) + 1);
  if (!ok(lic)) bad.push(`${name}@${meta.version}: ${lic}`);
}
for (const [l, n] of [...by].sort((a, b) => b[1] - a[1])) console.log(`${String(n).padStart(4)}  ${l}`);
if (bad.length) {
  console.error(`\nDisallowed or unknown licences:\n  ${bad.join('\n  ')}`);
  process.exit(1);
}
console.log('\nall licences allowed');
