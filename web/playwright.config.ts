/**
 * End-to-end tests against the REAL service and UI (no API mocking).
 *
 * Both servers are started by Playwright on the reserved ports and stopped afterwards;
 * `reuseExistingServer: false` makes the run fail if a port is already taken rather than
 * silently testing some other process. The API gets an isolated, fresh AEROFORGE_HOME under
 * web/.cache so tests never touch real projects. Run via `npm run e2e` (scripts/e2e.mjs sets
 * PLAYWRIGHT_BROWSERS_PATH to the project-local web/.cache/ms-playwright).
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
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } } }],
  webServer: [
    {
      command: `uv run --no-sync aeroforge-server --port ${apiPort} --home "${home}"`,
      cwd: repoRoot,
      url: `http://127.0.0.1:${apiPort}/api/health`,
      env: { AEROFORGE_HOME: home },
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
