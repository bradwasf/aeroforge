#!/usr/bin/env node
/** Fails if src/api/schema.gen.ts is out of date with ../schemas/openapi.json (`npm run gen:api`). */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const tmp = mkdtempSync(path.join(os.tmpdir(), 'aeroforge-api-'));
const out = path.join(tmp, 'schema.gen.ts');
try {
  execFileSync('npx', ['openapi-typescript', '../schemas/openapi.json', '-o', out], { cwd: web, stdio: 'pipe' });
  const fresh = readFileSync(out, 'utf8');
  const committed = readFileSync(path.join(web, 'src/api/schema.gen.ts'), 'utf8');
  if (fresh !== committed) {
    console.error('src/api/schema.gen.ts is stale: run `npm run gen:api` and commit the result');
    process.exit(1);
  }
  console.log('API types are in sync with schemas/openapi.json');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
