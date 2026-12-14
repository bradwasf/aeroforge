/**
 * End-to-end tests against the REAL service and UI (no API mocking).
 *
 * Both servers are started by Playwright on the reserved ports and stopped afterwards;
 * `reuseExistingServer: false` makes the run fail if a port is already taken rather than
 * silently testing some other process. The API gets an isolated, fresh AEROFORGE_HOME and
 * state directory (its token file) under web/.cache so tests never touch real projects or the
 * user's running server. Run via `npm run e2e` (scripts/e2e.mjs builds the UI and sets
 * PLAYWRIGHT_BROWSERS_PATH to the project-local web/.cache/ms-playwright).
 *
 * Two projects, one API server:
 *  - `dev`: the Vite dev server on the UI port, proxying /api to the API (every spec);
 *  - `served`: the built UI (web/dist) served by aeroforge-server itself (`--ui-dir`), same
 *    origin as the API (the security spec: sign-in, socket, CSP, report download).
 * The API allows the UI port's origins explicitly (`--ui-origin`), so alternate ports work.
 * Its output goes to web/.cache/e2e-api.log, which the security spec checks for the token.
 */
import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const webDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(webDir, '..');
const home = process.env.AEROFORGE_E2E_HOME ?? path.join(webDir, '.cache', 'e2e-home');
// Reserved ports by default; scripts/e2e.mjs passes alternates when other sessions hold them.
const apiPort = Number(process.env.AEROFORGE_E2E_API_PORT ?? 47610);
const uiPort = Number(process.env.AEROFORGE_E2E_UI_PORT ?? 47611);
const uiOrigin = `http://127.0.0.1:${uiPort}`;
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const stateDir = process.env.AEROFORGE_E2E_STATE ?? path.join(webDir, '.cache', 'e2e-state');
const apiLog = process.env.AEROFORGE_E2E_API_LOG ?? path.join(webDir, '.cache', 'e2e-api.log');
const dist = path.join(webDir, 'dist');
const components = process.env.AEROFORGE_E2E_COMPONENTS ?? path.join(webDir, '.cache', 'e2e-components');
const agents = process.env.AEROFORGE_E2E_AGENTS ?? path.join(webDir, '.cache', 'e2e-agents');

export default defineConfig({
  testDir: './e2e',
  timeout: 180_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  outputDir: 'test-results',
  use: {
    baseURL: uiOrigin,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    viewport: { width: 1600, height: 1000 },
  },
  projects: [
    {
      name: 'dev',
      testIgnore: /verify_web_desktop_engines\.spec\.ts$/,
      use: { ...devices['Desktop Chrome'], baseURL: uiOrigin, viewport: { width: 1600, height: 1000 } },
    },
    {
      name: 'served',
      testMatch: /(security|layout|verify_web_desktop_engines)\.spec\.ts$/,
      use: { ...devices['Desktop Chrome'], baseURL: apiOrigin, viewport: { width: 1600, height: 1000 } },
    },
    // WebKit, the engine of the desktop app's WKWebView: opt in with AEROFORGE_E2E_WEBKIT=1
    // (needs `npx playwright install webkit` into web/.cache/ms-playwright)
    ...(process.env.AEROFORGE_E2E_WEBKIT === '1'
      ? [{
          name: 'served-webkit',
          testMatch: /verify_web_desktop_engines\.spec\.ts$/,
          use: { ...devices['Desktop Safari'], baseURL: apiOrigin, viewport: { width: 1600, height: 1000 } },
        }]
      : []),
  ],
  webServer: [
    {
      command:
        `uv run --no-sync aeroforge-server --port ${apiPort} --home "${home}" --ui-dir "${dist}" ` +
        `--ui-origin ${uiOrigin} --ui-origin http://localhost:${uiPort} > "${apiLog}" 2>&1`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${apiPort}/api/health`,
      env: {
        AEROFORGE_HOME: home,
        AEROFORGE_STATE_DIR: stateDir,
        // an isolated component store (Settings → Components writes its sources)
        AEROFORGE_COMPONENTS_DIR: components,
        // fake agent CLIs only (scripts/e2e.mjs); the assistant spec scripts them
        AEROFORGE_AGENT_PATH: [path.join(agents, 'bin'), '/usr/bin', '/bin'].join(path.delimiter),
        FAKE_AGENT_SCRIPT: path.join(agents, 'script.json'),
        FAKE_AGENT_LOG: path.join(agents, 'log.jsonl'),
      },
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
    },
    {
      command: `npx vite --host 127.0.0.1 --port ${uiPort} --strictPort`,
      cwd: webDir,
      env: { AEROFORGE_API_ORIGIN: `http://127.0.0.1:${apiPort}` },
      url: uiOrigin,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
