/**
 * Full engineering loop against the real API: create a project from a model file, run the
 * analysis graph, edit a parameter with a unit ("… ft"), observe staleness with reasons,
 * re-run, and read results with units and provenance. No request is mocked.
 */
import { expect, test, type Page } from '@playwright/test';

const MODEL = process.env.AEROFORGE_E2E_MODEL;

async function waitIdle(page: Page) {
  // every node settled: nothing queued/running, run-progress indicator gone
  await expect(page.getByTestId('run-progress')).toHaveCount(0, { timeout: 120_000 });
  await expect(page.locator('[data-testid^="node-"][data-state="running"]')).toHaveCount(0);
}

test('create → run → edit → stale → re-run → results', async ({ page }) => {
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
  await expect(page.getByTestId('param-/geometry/wings/main_wing/sections/0/chord')).toHaveValue(/^1\.6764$/);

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
  await results.getByRole('checkbox', { name: /all nodes/ }).check().catch(() => undefined);
  const firstQ = results.locator('[data-testid^="q-"]').first();
  await expect(firstQ).toBeVisible();
  await expect(firstQ.locator('[data-provenance]')).toHaveCount(1);

  // --- compare head with its parent: the chord change appears in the model diff
  await page.getByTestId('tab-compare').click();
  await expect(page.getByTestId('model-diff')).toContainText('/geometry/wings/main_wing/sections/0/chord');
});
