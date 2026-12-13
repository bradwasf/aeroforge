#!/usr/bin/env node
/**
 * `npm run e2e`: checks the ports are free (reserved 47610/47611 by default; override with
 * AEROFORGE_E2E_API_PORT / AEROFORGE_E2E_UI_PORT when other sessions hold them), prepares a
 * fresh isolated AEROFORGE_HOME, state directory (token file) and test model, builds the UI
 * (web/dist, served by the API in the `served` project), installs Chromium into the
 * project-local web/.cache/ms-playwright if missing, then runs Playwright (which starts and
 * stops the real API and UI).
 */
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(webDir, '..');
const cache = path.join(webDir, '.cache');
const browsers = path.join(cache, 'ms-playwright');
const home = path.join(cache, 'e2e-home');
const state = path.join(cache, 'e2e-state');
const apiLog = path.join(cache, 'e2e-api.log');
// the same store as playwright.config.ts: an AEROFORGE_E2E_COMPONENTS override is honoured, so
// the folder cleared here is the one the test server uses
const components = process.env.AEROFORGE_E2E_COMPONENTS ?? path.join(cache, 'e2e-components');

const portFree = (port) =>
  new Promise((resolve) => {
    const s = net.createServer();
    s.once('error', () => resolve(false));
    s.once('listening', () => s.close(() => resolve(true)));
    s.listen(port, '127.0.0.1');
  });

const apiPort = Number(process.env.AEROFORGE_E2E_API_PORT ?? 47610);
const uiPort = Number(process.env.AEROFORGE_E2E_UI_PORT ?? 47611);
for (const port of [apiPort, uiPort]) {
  if (!(await portFree(port))) {
    console.error(`port ${port} is in use on 127.0.0.1 — stop that process first (e2e never reuses or kills it)`);
    process.exit(2);
  }
}

rmSync(home, { recursive: true, force: true });
mkdirSync(home, { recursive: true });
rmSync(state, { recursive: true, force: true });
mkdirSync(state, { recursive: true, mode: 0o700 });
rmSync(apiLog, { force: true });
rmSync(components, { recursive: true, force: true });

// The `served` project needs the production build (strict CSP, no dev allowances).
if (!process.env.AEROFORGE_E2E_SKIP_BUILD) {
  const b = spawnSync('npm', ['run', 'build'], { cwd: webDir, stdio: 'inherit' });
  if (b.status !== 0) process.exit(b.status ?? 1);
}

// The e2e model is the backend's own TEST-ONLY fixture (made-up numbers, meta.data_status =
// "test_fixture"), exported through the Python package so it always matches the schema.
const fixture = path.join(cache, 'e2e-aircraft.json');
const py = execFileSync(
  'uv',
  ['run', '--no-sync', 'python', '-c', 'import json,sys; from aeroforge.testing import example_aircraft_dict; json.dump(example_aircraft_dict(), sys.stdout)'],
  { cwd: repoRoot, encoding: 'utf8' },
);
writeFileSync(fixture, py);

// A fake agent CLI (tests/fake_agents) for the assistant spec: the API searches only this
// folder for agent CLIs (AEROFORGE_AGENT_PATH), so the machine's real Claude Code, Codex, …
// are never probed or run. The spec writes the fake's script before each chat.
const agents = path.join(cache, 'e2e-agents');
rmSync(agents, { recursive: true, force: true });
execFileSync('uv', ['run', '--no-sync', 'python', 'tests/fake_agents/make_bin.py', path.join(agents, 'bin'), 'claude'], { cwd: repoRoot });

const env = {
  ...process.env,
  AEROFORGE_E2E_AGENTS: agents,
  AEROFORGE_E2E_COMPONENTS: components,
  PLAYWRIGHT_BROWSERS_PATH: browsers,
  AEROFORGE_E2E_HOME: home,
  AEROFORGE_E2E_STATE: state,
  AEROFORGE_E2E_API_LOG: apiLog,
  AEROFORGE_E2E_MODEL: fixture,
  AEROFORGE_E2E_API_PORT: String(apiPort),
  AEROFORGE_E2E_UI_PORT: String(uiPort),
};
if (!existsSync(browsers)) {
  const r = spawnSync('npx', ['playwright', 'install', 'chromium'], { cwd: webDir, env, stdio: 'inherit' });
  if (r.status !== 0) process.exit(r.status ?? 1);
}
const r = spawnSync('npx', ['playwright', 'test', ...process.argv.slice(2)], { cwd: webDir, env, stdio: 'inherit' });
process.exit(r.status ?? 1);
