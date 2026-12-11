/**
 * Independent end-to-end verification (verify/web) against the REAL service and UI started by
 * playwright.config.ts. Nothing is mocked or routed; values are cross-checked against the API.
 *
 * Expectations (fixed before running):
 *  V1  The service's capability counts are recorded. If it reports 0 node types or 0 graph
 *      templates, the graph tab shows an honest <Unavailable> state (data-unavailable), not an
 *      empty or fake graph.
 *  V2  "5.5 ft" entered in the root-chord field and committed is stored by the BACKEND as
 *      exactly 5.5 × 0.3048 (binary64, === ; NIST: 1 ft = 0.3048 m), read back through
 *      GET …/model; the SI field then shows "1.6764" and, with the display unit set to ft, "5.5 ft".
 *  V3  Display rounding is never written back: with a non-SI display unit (ft), focusing and
 *      leaving (blur, Enter) every length field without typing stages nothing, and after
 *      committing an unrelated edit every other model leaf is bit-identical to the parent
 *      revision (JSON deep equality of the whole model except the edited pointer).
 *  V4  Wrong-dimension input ("5.5 kg" for a length) is flagged in the field (aria-invalid) and
 *      the service's rejection is shown on commit; no revision is created.
 *  V5  Project names and commit messages containing markup are rendered as text (no script runs).
 *  V6  Approving a draft from the Explorer button makes it `approved` in the API, with an
 *      approval record; the Assistant panel shows the agents found on this machine (here the
 *      e2e fake CLI) and contains no approve control.
 *  V7  During the whole session the page makes no request to any origin other than the UI origin.
 *  V8  Layout: no horizontal page scroll at 390 px width; screenshots in light and dark.
 */
// Signed-in `page` and token-carrying `request` (fixtures.ts): the API requires its token.
import { expect, test, type APIRequestContext, type Page } from './fixtures';
import path from 'node:path';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const SHOTS = process.env.VERIFY_SHOTS_DIR ?? path.join('test-results', 'verify-shots');
const ORIGIN = `http://127.0.0.1:${process.env.AEROFORGE_E2E_UI_PORT ?? 47611}`;
const CHORD = '/geometry/wings/main_wing/sections/0/chord';

async function getJson<T>(request: APIRequestContext, url: string): Promise<T> {
  const r = await request.get(url);
  expect(r.ok(), `${url} → ${r.status()}`).toBe(true);
  return (await r.json()) as T;
}

interface Rev {
  id: string;
  parent: string | null;
  status: string;
  approval: unknown;
  is_head: boolean;
  message: string;
}
interface ModelResp {
  revision: Rev;
  model: Record<string, unknown>;
}

function ptr(doc: unknown, pointer: string): unknown {
  return pointer
    .split('/')
    .slice(1)
    .reduce<unknown>((n, s) => (n as Record<string, unknown>)[s], doc);
}
function withoutPointer(doc: unknown, pointer: string): unknown {
  const copy = structuredClone(doc) as Record<string, unknown>;
  const segs = pointer.split('/').slice(1);
  const last = segs.pop()!;
  (segs.reduce<unknown>((n, s) => (n as Record<string, unknown>)[s], copy) as Record<string, unknown>)[last] = '<edited>';
  return copy;
}

async function createProject(page: Page, name: string) {
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(MODEL!);
  await dlg.getByTestId('np-name').fill(name);
  await dlg.getByTestId('np-create').click();
  await expect(dlg).toHaveCount(0);
}

test('verify/web: units, rounding, errors, XSS, approval, network, layout', async ({ page, request }) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  const foreign: string[] = [];
  page.on('request', (r) => {
    const u = r.url();
    if (!u.startsWith(ORIGIN) && !u.startsWith('data:') && !u.startsWith('blob:')) foreign.push(u);
  });
  page.on('websocket', (ws) => {
    if (!ws.url().startsWith(`${ORIGIN.replace(/^http/, 'ws')}/`)) foreign.push(ws.url());
  });
  const dialogs: string[] = [];
  page.on('dialog', (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });

  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');

  // ---- V1 capabilities
  const nodeTypes = await getJson<unknown[]>(request, '/api/node-types');
  const templates = await getJson<unknown[]>(request, '/api/graph-templates');
  test.info().annotations.push({ type: 'service capabilities', description: `node types: ${nodeTypes.length}, graph templates: ${templates.length}` });

  // ---- V5 markup in names is text
  const evil = `verify <img src=x onerror="window.__xss=1"> wing`;
  await createProject(page, evil);
  await expect(page.getByRole('option', { name: /verify <img src=x/ })).toBeVisible();
  const projects = await getJson<{ id: string; name: string }[]>(request, '/api/projects');
  const proj = projects.find((p) => p.name === evil);
  expect(proj, 'project created with the literal name').toBeTruthy();
  const pid = proj!.id;

  await page.getByTestId('tab-graph').click();
  if (nodeTypes.length === 0 || templates.length === 0) {
    await expect(page.locator('[data-unavailable="graph definition (project graph.json)"]')).toBeVisible();
    await expect(page.locator('[data-testid^="node-"]')).toHaveCount(0);
  }
  await page.screenshot({ path: path.join(SHOTS, 'graph-unavailable.png') });

  // ---- V2 unit entry round-trip through the backend
  await page.getByTestId('tree-/geometry/wings/main_wing').click();
  const chord = page.getByTestId(`param-${CHORD}`);
  await expect(chord).toHaveValue('1.6');
  const base = await getJson<ModelResp>(request, `/api/projects/${pid}/model`);
  await chord.fill('5.5 ft');
  await chord.press('Enter');
  await page.getByTestId('commit-message').fill('verify: chord <script>window.__xss=2</script>');
  await page.getByTestId('commit-edits').click();
  await expect(chord).toHaveValue('1.6764');
  const after = await getJson<ModelResp>(request, `/api/projects/${pid}/model`);
  expect(after.revision.parent).toBe(base.revision.id);
  expect(ptr(after.model, CHORD)).toBe(5.5 * 0.3048);
  expect(withoutPointer(after.model, CHORD)).toEqual(withoutPointer(base.model, CHORD));
  await expect(page.getByText('verify: chord <script>window.__xss=2</script>').first()).toBeVisible();

  // ---- V3 display rounding is not written back
  const lengthFields = page.locator('[data-testid^="param-/geometry/wings/main_wing/"][aria-label$="(m)"]');
  const nLen = await lengthFields.count();
  expect(nLen).toBeGreaterThan(3);
  await page.getByLabel('display unit for m').first().selectOption('ft');
  await expect(chord).toHaveValue('5.5 ft');
  const le = page.getByTestId('param-/geometry/wings/main_wing/sections/1/leading_edge/0');
  await expect(le).toHaveValue(/^6\.889763\d ft$/); // 2.1 m / 0.3048 = 6.88976377… shown with 8 significant digits
  for (let i = 0; i < nLen; i++) {
    const f = lengthFields.nth(i);
    await f.focus();
    await f.press('Enter');
    await f.focus();
    await f.blur();
  }
  await expect(page.getByTestId('commit-edits')).toHaveCount(0); // nothing staged
  const twist = page.getByTestId('param-/geometry/wings/main_wing/sections/0/twist');
  await twist.fill('2.5 deg');
  await twist.press('Enter');
  await page.getByTestId('commit-edits').click();
  await expect(page.getByTestId('commit-edits')).toHaveCount(0);
  const after2 = await getJson<ModelResp>(request, `/api/projects/${pid}/model`);
  expect(after2.revision.parent).toBe(after.revision.id);
  expect(ptr(after2.model, '/geometry/wings/main_wing/sections/0/twist')).toBe(2.5 * (Math.PI / 180));
  expect(withoutPointer(after2.model, '/geometry/wings/main_wing/sections/0/twist')).toEqual(
    withoutPointer(after.model, '/geometry/wings/main_wing/sections/0/twist'),
  );
  await page.getByLabel('display unit for m').first().selectOption('m');

  // ---- V4 wrong dimension
  const revsBefore = await getJson<Rev[]>(request, `/api/projects/${pid}/revisions`);
  await chord.fill('5.5 kg');
  await expect(chord).toHaveAttribute('aria-invalid', 'true');
  await chord.press('Enter');
  await page.getByTestId('commit-edits').click();
  await expect(page.getByTestId('edit-error')).toBeVisible();
  await expect(page.getByTestId('edit-error')).toContainText(/kg|dimension|length/i);
  await page.getByTestId('edit-error').screenshot({ path: path.join(SHOTS, 'wrong-dimension-error.png') });
  expect(await getJson<Rev[]>(request, `/api/projects/${pid}/revisions`)).toHaveLength(revsBefore.length);
  await page.getByRole('button', { name: 'Discard' }).click();

  // ---- V6 approval and assistant
  await page.getByTestId('tab-graph').click(); // any center tab; right pane → assistant
  await page.getByTestId('tab-assistant').click();
  const assistant = page.getByTestId('assistant');
  await expect(assistant.getByTestId('assistant-providers')).toBeAttached();
  await expect(assistant.getByRole('button', { name: /approve/i })).toHaveCount(0);
  await page.getByTestId('approve').click();
  await expect(page.getByTestId('approve')).toHaveCount(0);
  const head = (await getJson<Rev[]>(request, `/api/projects/${pid}/revisions`)).find((r) => r.is_head)!;
  expect(head.status).toBe('approved');
  expect(head.approval).toBeTruthy();
  test.info().annotations.push({ type: 'approval record', description: JSON.stringify(head.approval) });

  // ---- V5 (cont.) no script ran
  expect(await page.evaluate('typeof window.__xss')).toBe('undefined');
  expect(dialogs).toEqual([]);

  // ---- V8 layout and themes
  await page.screenshot({ path: path.join(SHOTS, 'ide-1600-auto.png') });
  for (const theme of ['light', 'dark'] as const) {
    await page.evaluate(`document.documentElement.dataset.theme = '${theme}'`);
    await page.screenshot({ path: path.join(SHOTS, `ide-1600-${theme}.png`) });
  }
  // ---- V7 no foreign requests
  expect(foreign).toEqual([]);
});

/*
 * V8b (expectation fixed before running): at 390 px width the page has no horizontal scroll and
 * the centre workspace stays usable. V9: the project list's revision count matches the API after
 * a commit. V10 (keyboard, docs/modules/web.md): Mod+K opens the palette with focus in its input,
 * Escape closes it and returns focus to the element focused before; Alt+2 shows the graph tab.
 */
test('V8b: narrow layout (390 px)', async ({ page }) => {
  // defect D11 fixed on feat/web (was test.fail): fixed three-pane layout overflows horizontally at phone width; centre workspace collapses
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.screenshot({ path: path.join(SHOTS, 'ide-390.png') });
  const overflow = (await page.evaluate('document.documentElement.scrollWidth - window.innerWidth')) as number;
  test.info().annotations.push({ type: 'horizontal overflow at 390px (px)', description: String(overflow) });
  expect(overflow).toBeLessThanOrEqual(0);
});

test('V9: project list revision count follows commits', async ({ page, request }) => {
  // defect D10 fixed on feat/web (was test.fail): revision events do not invalidate the project list; "N rev" stays stale
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set');
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await createProject(page, 'verify rev count');
  const pid = (await getJson<{ id: string; name: string }[]>(request, '/api/projects')).find((p) => p.name === 'verify rev count')!.id;
  await page.getByTestId('tree-/geometry/wings/main_wing').click();
  const chord = page.getByTestId(`param-${CHORD}`);
  await chord.fill('1.7');
  await chord.press('Enter');
  await page.getByTestId('commit-edits').click();
  await expect(page.getByTestId('commit-edits')).toHaveCount(0);
  const n = (await getJson<Rev[]>(request, `/api/projects/${pid}/revisions`)).length;
  expect(n).toBe(2);
  await expect(page.getByTestId(`project-${pid}`)).toContainText(`${n} rev`, { timeout: 5000 });
});

test('V10a: palette focus management and Alt+1', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  const before = page.getByTestId('new-project');
  await before.focus();
  await page.keyboard.press('ControlOrMeta+k');
  const input = page.getByPlaceholder('Type a command…');
  await expect(input).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(input).toHaveCount(0);
  await expect(before).toBeFocused();
  await page.getByTestId('tab-graph').click();
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('Alt+1');
  await expect(page.getByTestId('tab-viewport')).toHaveAttribute('aria-selected', 'true');
});

test('V10b: documented view shortcuts work from any tab', async ({ page }) => {
  // defect D12 fixed on feat/web (was test.fail): Alt+2…6 / Alt+P / Alt+I / Alt+0 are registered by the target panel, which is unmounted until shown
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId('tab-viewport').click();
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('Alt+2');
  await expect(page.getByTestId('tab-graph')).toHaveAttribute('aria-selected', 'true', { timeout: 3000 });
  await page.getByTestId('tab-assistant').click();
  await page.getByTestId('new-project').focus();
  await page.keyboard.press('Alt+P');
  await expect(page.getByTestId('tab-parameters')).toHaveAttribute('aria-selected', 'true', { timeout: 3000 });
});
