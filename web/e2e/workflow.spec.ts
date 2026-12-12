/**
 * Full engineering loop against the real API: create a project from a model file, run the
 * analysis graph, edit a parameter with a unit ("… ft"), observe staleness with reasons,
 * re-run, and read results with units and provenance. No request is mocked.
 */
// Signed-in `page` and token-carrying `request` (fixtures.ts): the API requires its token.
import { expect, test, type APIRequestContext, type Page } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const CHORD = '/geometry/wings/main_wing/sections/0/chord';

async function getJson<T>(request: APIRequestContext, url: string): Promise<T> {
  const r = await request.get(url);
  expect(r.ok(), `${url} → ${r.status()}`).toBe(true);
  return (await r.json()) as T;
}

interface ApiQuantity {
  path: string;
  value: number | number[];
  unit: string;
  provenance: string;
}
interface ApiResult {
  node: string;
  state: string;
  provenance: string | null;
  quantities?: ApiQuantity[];
}

async function waitIdle(page: Page) {
  // every node settled: nothing queued/running, run-progress indicator gone
  await expect(page.getByTestId('run-progress')).toHaveCount(0, { timeout: 120_000 });
  await expect(page.locator('[data-testid^="node-"][data-state="running"]')).toHaveCount(0);
}

test('create → run → edit → stale → re-run → results', async ({ page, request }) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');

  // --- create project from the model file, graph template chosen by vehicle class
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(MODEL!);
  await dlg.getByTestId('np-name').fill('E2E straight wing');
  await dlg.getByTestId('np-create').click();
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId('tree-/geometry/wings/main_wing')).toBeVisible();
  const projects = await getJson<{ id: string; name: string | null }[]>(request, '/api/projects');
  const pid = projects.filter((p) => p.name === 'E2E straight wing').at(-1)?.id;
  expect(pid, 'project created through the UI is listed by the API').toBeTruthy();

  // --- graph: initially everything is stale (never run); run all
  await page.getByTestId('tab-graph').click();
  const nodes = page.locator('[data-testid^="node-"]');
  await expect(nodes.first()).toBeVisible();
  const n = await nodes.count();
  expect(n).toBeGreaterThan(0);
  await expect(page.locator('[data-testid^="node-"][data-state="stale"]')).toHaveCount(n);
  await page.getByTestId('run-all').click();
  await waitIdle(page);
  await expect(page.locator('[data-testid^="node-"][data-state="fresh"]').first()).toBeVisible();
  const freshBefore = await page.locator('[data-testid^="node-"][data-state="fresh"]').count();
  expect(freshBefore).toBeGreaterThan(0);

  // --- edit the main-wing root chord with a unit, commit
  await page.getByTestId('tree-/geometry/wings/main_wing').click();
  const chord = page.getByTestId('param-/geometry/wings/main_wing/sections/0/chord');
  await chord.fill('5.5 ft');
  await chord.press('Enter');
  await page.getByTestId('preview-impact').click();
  await expect(page.getByTestId('impact')).toContainText('would become stale');
  await page.getByTestId('commit-message').fill('e2e: root chord 5.5 ft');
  await page.getByTestId('commit-edits').click();
  // the new head shows the converted SI value (5.5 ft = 1.6764 m exactly)
  await expect(page.getByTestId(`param-${CHORD}`)).toHaveValue(/^1\.6764$/);
  // ... and the backend stored exactly 5.5 × 0.3048 (NIST SP 811: 1 ft = 0.3048 m, exact), as binary64
  const head = await getJson<{ model: unknown }>(request, `/api/projects/${pid}/model`);
  const stored = CHORD.split('/').slice(1).reduce<unknown>((n, k) => (n as Record<string, unknown>)[k], head.model);
  expect(stored).toBe(5.5 * 0.3048);

  // --- staleness: at least one node depends on the wing chord and is now stale, with reasons
  const stale = page.locator('[data-testid^="node-"][data-state="stale"]');
  await expect(stale.first()).toBeVisible();
  await stale.first().click();
  await expect(page.getByTestId('stale-reasons')).toContainText('/geometry/wings/main_wing');

  // --- re-run and inspect results
  await page.getByTestId('run-all').click();
  await waitIdle(page);
  await expect(page.locator('[data-testid^="node-"][data-state="stale"]')).toHaveCount(0);
  await page.getByTestId('tab-results').click();
  const results = page.getByTestId('results');
  // a node is selected (the stale node clicked above): show every node's results
  await results.getByRole('checkbox', { name: /all nodes/ }).check();
  // Every scalar quantity of every fresh node, as returned by the API, is shown with exactly
  // that SI value (data-value-si is String(value) of the same JSON number: tolerance 0) and the
  // same provenance class.
  const api = await getJson<{ revision: string; results: ApiResult[] }>(request, `/api/projects/${pid}/results`);
  const fresh = api.results.filter((r) => r.state === 'fresh');
  expect(fresh.length, 'nodes with results after the re-run').toBeGreaterThan(0);
  let checked = 0;
  for (const r of fresh) {
    const section = results.getByTestId(`result-${r.node}`);
    await expect(section).toBeVisible();
    if (r.provenance) await expect(section.locator(`[data-provenance="${r.provenance}"]`).first()).toBeVisible();
    for (const q of r.quantities ?? []) {
      if (Array.isArray(q.value)) continue;
      const row = section.getByTestId(`q-${q.path}`);
      // the value cell (the uncertainty cell carries its own ± bound when a node reports one)
      const value = row.getByTestId('q-value').locator('[data-value-si]');
      await expect(value).toHaveAttribute('data-value-si', String(q.value));
      await expect(value).toHaveAttribute('data-unit-si', q.unit);
      await expect(row.locator('[data-provenance]')).toHaveAttribute('data-provenance', q.provenance);
      checked++;
    }
  }
  expect(checked, 'scalar result quantities compared with the API').toBeGreaterThan(0);

  // --- compare head with its parent: the chord change appears in the model diff
  await page.getByTestId('tab-compare').click();
  await expect(page.getByTestId('model-diff')).toContainText(CHORD);
});
