/**
 * Keyboard map and responsive layout regressions (verify/web D11, D12) against the real API
 * and UI. Expectations (fixed before running):
 *  S1  Every documented view shortcut (docs/modules/web.md: Alt+1…6, Alt+P, Alt+I, Alt+0) shows
 *      its tab from any other tab, including tabs whose panel is not mounted.
 *  S2  Mod+Enter commits staged edits while the Parameters panel is not shown; the API then has
 *      a second revision holding the staged value, and the inspector shows Parameters.
 *  S3  At 390 px: no horizontal page overflow; the layout switches to region tabs; the shown
 *      region fills the width; view shortcuts also switch the region.
 */
// Signed-in `page` and token-carrying `request` (fixtures.ts): the API requires its token.
import { expect, test, type Page } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const CHORD = '/geometry/wings/main_wing/sections/0/chord';

async function open(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
}

const selected = (page: Page, tab: string) => expect(page.getByTestId(`tab-${tab}`)).toHaveAttribute('aria-selected', 'true', { timeout: 3000 });

test('S1: view shortcuts work from any tab', async ({ page }) => {
  await open(page);
  const keys: [string, string][] = [
    ['Alt+2', 'graph'], ['Alt+3', 'plots'], ['Alt+4', 'compare'], ['Alt+5', 'requirements'], ['Alt+6', 'report'], ['Alt+1', 'viewport'],
    ['Alt+I', 'results'], ['Alt+P', 'parameters'],
  ];
  for (const [key, tab] of keys) {
    await page.getByTestId('tab-assistant').click(); // unmounts Parameters/Results
    await page.getByTestId('tab-runs').click(); // unmounts Console
    await page.getByTestId('new-project').focus();
    await page.keyboard.press(key);
    await selected(page, tab);
  }
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('Alt+0');
  await selected(page, 'console');
});

test('S2: Mod+Enter commits while the Parameters panel is hidden', async ({ page, request }) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  await open(page);
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(MODEL);
  await dlg.getByTestId('np-name').fill('shortcut commit');
  await dlg.getByTestId('np-create').click();
  await expect(dlg).toHaveCount(0);
  const pid = ((await (await request.get('/api/projects')).json()) as { id: string; name: string }[]).filter((p) => p.name === 'shortcut commit').at(-1)!.id;
  await page.getByTestId('tree-/geometry/wings/main_wing').click();
  const chord = page.getByTestId(`param-${CHORD}`);
  await chord.fill('1.75');
  await chord.press('Enter');
  await page.getByTestId('tab-assistant').click(); // Parameters unmounted
  await page.getByTestId('tab-graph').click();
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('ControlOrMeta+Enter');
  await selected(page, 'parameters');
  await expect(page.getByTestId('commit-edits')).toHaveCount(0);
  await expect.poll(async () => ((await (await request.get(`/api/projects/${pid}/revisions`)).json()) as unknown[]).length).toBe(2);
  const model = (await (await request.get(`/api/projects/${pid}/model`)).json()) as { model: unknown };
  const stored = CHORD.split('/').slice(1).reduce<unknown>((n, k) => (n as Record<string, unknown>)[k], model.model);
  expect(stored).toBe(1.75);
});

test('S3: phone width (390 px) uses region tabs without overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect(page.locator('main[data-layout="narrow"]')).toBeVisible();
  const overflow = (await page.evaluate('document.documentElement.scrollWidth - window.innerWidth')) as number;
  expect(overflow).toBeLessThanOrEqual(0);
  await selected(page, 'workspace');
  const vp = await page.getByTestId('viewport').boundingBox();
  expect(vp?.width ?? 0).toBeGreaterThan(300); // the centre workspace fills the width
  await page.getByTestId('tab-explorer').click();
  await expect(page.getByTestId('explorer')).toBeVisible();
  await expect(page.getByTestId('viewport')).toBeHidden();
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('Alt+P');
  await selected(page, 'inspector');
  await selected(page, 'parameters');
  await page.getByTestId('tab-inspector').focus();
  await page.keyboard.press('Alt+2');
  await selected(page, 'workspace');
  await selected(page, 'graph');
  for (const pane of ['explorer', 'workspace', 'inspector', 'output']) {
    await page.getByTestId(`tab-${pane}`).click();
    expect((await page.evaluate('document.documentElement.scrollWidth - window.innerWidth')) as number, pane).toBeLessThanOrEqual(0);
  }
});
