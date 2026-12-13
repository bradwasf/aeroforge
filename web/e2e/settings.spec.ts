/**
 * Settings screen against the real API and UI. Expectations (fixed before running):
 *  SE1 Settings opens from the topbar gear, with Mod+, and from the palette (one command per
 *      section: "AI agent limits" opens that section on the Advanced tab).
 *  SE2 Changing "Analyses that may run at the same time" and saving: GET /api/settings has it.
 *  SE3 An out-of-range value shows its field error, Save stays disabled, nothing is saved.
 *  SE4 Raising an AI agent limit opens the confirmation (old → new · consequence); Cancel saves
 *      nothing, Raise limits saves it.
 *  SE5 After the custom endpoint's key is saved, the page says "Key saved", and no API
 *      response body ever contains the key.
 *  SE6 A value changed elsewhere while it is being edited here shows Keep mine / Use the new
 *      value; Keep mine then saves.
 *  SE7 A stored section with an unknown key is shown as invalid with the offending field;
 *      "Keep the valid fields" drops only that key.
 *  SE8 Theme and display units chosen in Settings are kept by the service (the `ui` section).
 *  SE9 At phone width the sheet fills the screen.
 * The shared e2e home is put back to the defaults afterwards.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { request as pwRequest } from '@playwright/test';
import { API_ORIGIN, expect, readToken, test, type APIRequestContext, type Page } from './fixtures';

const HOME = process.env.AEROFORGE_E2E_HOME;
const SECTIONS = ['execution', 'agent', 'assistant', 'imports', 'ui'];

async function values(request: APIRequestContext): Promise<Record<string, unknown>> {
  const r = await request.get('/api/settings');
  expect(r.ok()).toBe(true);
  return ((await r.json()) as { values: Record<string, unknown> }).values;
}

async function open(page: Page) {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
}

async function openSection(page: Page, id: string, level: 'Basic' | 'Advanced') {
  await page.getByTestId('open-settings').click();
  const sheet = page.getByTestId('settings');
  await expect(sheet).toBeVisible();
  await sheet.getByRole('tab', { name: level }).click();
  await sheet.getByTestId(`settings-nav-${id}`).click();
  await expect(sheet.getByTestId(`settings-section-${id}`)).toBeVisible();
  return sheet;
}

test.afterAll(async () => {
  const api = await pwRequest.newContext({ baseURL: API_ORIGIN, extraHTTPHeaders: { Authorization: `Bearer ${readToken()}` } });
  await api.put('/api/settings', { data: { changes: { 'assistant.custom.api_key': null } } });
  await api.put('/api/settings', { data: { reset: SECTIONS, confirm_loosen: true } });
  await api.dispose();
});

test('SE1: ways in', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const sheet = page.getByTestId('settings');
  await expect(sheet).toBeVisible();
  await expect(sheet.getByRole('tab', { name: 'Basic' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('settings-search')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);

  await page.keyboard.press('ControlOrMeta+Comma');
  await expect(sheet).toBeVisible();
  await page.getByTestId('settings-close').click();
  await expect(sheet).toHaveCount(0);

  await page.getByTestId('open-palette').click();
  await page.getByRole('combobox', { name: 'Command' }).fill('settings agent limits');
  await page.getByRole('option', { name: /AI agent limits/ }).first().click();
  await expect(sheet.getByRole('tab', { name: 'Advanced' })).toHaveAttribute('aria-selected', 'true');
  await expect(sheet.getByTestId('settings-section-agent_limits')).toBeVisible();
  await expect(sheet.getByTestId('settings-nav-agent_limits')).toHaveAttribute('aria-current', 'true');
});

test('SE2 + SE3: save a value; an invalid one saves nothing', async ({ page, request }) => {
  await open(page);
  const sheet = await openSection(page, 'performance', 'Basic');
  const input = sheet.getByTestId('setting-input-execution.max_workers');
  await expect(sheet.getByTestId('setting-execution.max_workers')).toContainText(/This computer has \d+ cores/);

  await input.fill('0');
  await expect(sheet.getByTestId('setting-error-execution.max_workers')).toContainText('from 1 to 256');
  await expect(sheet.getByTestId('settings-save-performance')).toBeDisabled();
  expect((await values(request))['execution.max_workers']).toBe(4);

  await input.fill('3');
  await expect(sheet.getByTestId('setting-error-execution.max_workers')).toHaveCount(0);
  await sheet.getByTestId('settings-save-performance').click();
  await expect(sheet.getByTestId('settings-notice')).toHaveText('Saved.');
  expect((await values(request))['execution.max_workers']).toBe(3);

  await sheet.getByTestId('setting-reset-execution.max_workers').click();
  await sheet.getByTestId('settings-save-performance').click();
  await expect(sheet.getByTestId('settings-notice')).toHaveText('Saved.');
  expect((await values(request))['execution.max_workers']).toBe(4);
});

test('SE4: raising an AI agent limit asks first', async ({ page, request }) => {
  await open(page);
  const sheet = await openSection(page, 'agent_limits', 'Advanced');
  const before = (await values(request))['agent.max_cases_per_run'] as number;
  await sheet.getByTestId('setting-input-agent.max_cases_per_run').fill(String(before + 500));
  await expect(sheet).toContainText('you will be asked to confirm');
  await sheet.getByTestId('settings-save-agent_limits').click();
  const dlg = page.getByTestId('settings-confirm');
  await expect(dlg).toBeVisible();
  await expect(dlg.getByTestId('settings-loosenings')).toContainText(`Experiment cases per run: ${before.toLocaleString('en-US').replace(/,/g, ' ')} → ${(before + 500).toLocaleString('en-US').replace(/,/g, ' ')}`);
  await expect(dlg.getByTestId('settings-loosenings')).toContainText('more cases');
  await dlg.getByTestId('settings-confirm-cancel').click();
  await expect(dlg).toHaveCount(0);
  expect((await values(request))['agent.max_cases_per_run']).toBe(before);

  await sheet.getByTestId('settings-save-agent_limits').click();
  await page.getByTestId('settings-confirm-ok').click();
  await expect(sheet.getByTestId('settings-notice')).toHaveText('Saved.');
  expect((await values(request))['agent.max_cases_per_run']).toBe(before + 500);

  // lowering needs no confirmation
  await sheet.getByTestId('setting-input-agent.max_cases_per_run').fill(String(before));
  await sheet.getByTestId('settings-save-agent_limits').click();
  await expect(sheet.getByTestId('settings-notice')).toHaveText('Saved.');
  await expect(page.getByTestId('settings-confirm')).toHaveCount(0);
});

test('SE5: the API key is saved and never read back', async ({ page, request }) => {
  const KEY = 'sk-e2e-0123456789abcdef';
  const bodies: string[] = [];
  page.on('response', async (r) => {
    if (r.url().includes('/api/')) bodies.push(await r.text().catch(() => ''));
  });
  const set = await request.put('/api/settings', { data: { changes: { 'assistant.custom.base_url': 'http://127.0.0.1:9/v1', 'assistant.custom.model': 'local' } } });
  expect(set.ok(), await set.text()).toBe(true);
  await open(page);
  const sheet = await openSection(page, 'custom_endpoint', 'Advanced');
  await sheet.getByTestId('secret-input').fill(KEY);
  await sheet.getByTestId('settings-save-custom_endpoint').click();
  await expect(sheet.getByTestId('secret-state')).toContainText('Key saved for http://127.0.0.1:9');
  await expect(sheet.getByTestId('secret-input')).toHaveCount(0);
  await sheet.getByRole('button', { name: 'Replace' }).click();
  await expect(sheet.getByTestId('secret-input')).toHaveValue(''); // never pre-filled
  expect(bodies.length).toBeGreaterThan(0);
  expect(bodies.filter((b) => b.includes(KEY))).toEqual([]);
  expect(JSON.stringify(await values(request))).not.toContain(KEY);
});

test('SE6: a change made elsewhere while editing', async ({ page, request }) => {
  await open(page);
  const sheet = await openSection(page, 'run_limits', 'Advanced');
  const input = sheet.getByTestId('setting-input-execution.node_timeout_s');
  await sheet.getByTestId('setting-unit-execution.node_timeout_s').selectOption('min');
  await input.fill('30');
  // another window (here: a script) saves the same setting
  const other = await request.put('/api/settings', { data: { changes: { 'execution.node_timeout_s': 7200 } } });
  expect(other.ok()).toBe(true);
  const note = sheet.getByTestId('setting-conflict-execution.node_timeout_s');
  await expect(note).toContainText('Changed in another window to 2 h');
  await note.getByRole('button', { name: 'Keep mine' }).click();
  await expect(note).toHaveCount(0);
  await sheet.getByTestId('settings-save-run_limits').click();
  await expect(sheet.getByTestId('settings-notice')).toHaveText('Saved.');
  expect((await values(request))['execution.node_timeout_s']).toBe(1800);
});

test('SE7: repair an invalid section by keeping the valid fields', async ({ page, request }) => {
  if (!HOME) throw new Error('AEROFORGE_E2E_HOME not set — run through `npm run e2e`');
  const file = path.join(HOME, 'config.json');
  let doc: Record<string, unknown> = {};
  try {
    doc = JSON.parse(readFileSync(file, 'utf8')) as Record<string, unknown>;
  } catch {
    /* no file yet */
  }
  writeFileSync(file, JSON.stringify({ ...doc, imports: { max_triangles: 2000, bogus: 1 } }));
  await open(page);
  const sheet = await openSection(page, 'imports', 'Advanced');
  const banner = sheet.getByTestId('settings-problem-imports');
  await expect(banner).toContainText('imports.bogus');
  await expect(sheet.getByTestId('settings-nav-imports')).toContainText('invalid');
  await banner.getByTestId('settings-repair-imports').click();
  await expect(banner).toHaveCount(0);
  await expect(sheet.getByTestId('settings-notice')).toContainText('removed imports.bogus');
  const v = await values(request);
  expect(v['imports.max_triangles']).toBe(2000);
  const r = await request.get('/api/settings');
  expect(((await r.json()) as { errors: unknown[] }).errors).toEqual([]);
});

test('SE8: appearance applies at once and is kept by the service', async ({ page, request }) => {
  await open(page);
  const sheet = await openSection(page, 'appearance', 'Basic');
  await sheet.getByTestId('setting-input-ui.theme').getByRole('radio', { name: 'dark' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await sheet.getByRole('combobox', { name: 'Length unit' }).selectOption('ft');
  await expect.poll(async () => (await values(request))['ui.theme']).toBe('dark');
  await expect.poll(async () => (await values(request))['ui.display_units']).toEqual({ m: 'ft' });
  // another origin or window gets them from the service
  await request.put('/api/settings', { data: { changes: { 'ui.theme': 'light' } } });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
});

test('SE9: full screen at phone width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await open(page);
  await page.getByTestId('open-settings').click();
  const box = await page.getByTestId('settings').boundingBox();
  expect(box?.width).toBe(390);
  expect(box?.height).toBe(800);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBe(0);
});
