/**
 * M2 vertical slice in the web IDE, against the real API (no mocking): the Navion from public
 * data (data/reference/navion/navion.aircraft.json) through the twelve slice steps —
 * requirements, configuration (template auto → fixed_wing), geometry in the 3-D viewport,
 * aerodynamics, mass and propulsion, performance, stability, 6-DOF simulation, a parameter
 * edit with a unit, incremental recompute, revision comparison and the report.
 */
import { expect, test, type APIRequestContext, type Page } from './fixtures';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const NAVION = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../data/reference/navion/navion.aircraft.json');
const CHORD = '/geometry/wings/htail/sections/0/chord';
const PIPELINE = ['geometry', 'mass', 'propulsion', 'aero', 'polar', 'aero_lattice', 'static_stability', 'derivatives', 'dynamics', 'simulation', 'envelope', 'mission'];

async function getJson<T>(request: APIRequestContext, url: string): Promise<T> {
  const r = await request.get(url);
  expect(r.ok(), `${url} → ${r.status()}`).toBe(true);
  return (await r.json()) as T;
}

async function waitIdle(page: Page) {
  await expect(page.getByTestId('run-progress')).toHaveCount(0, { timeout: 170_000 });
  await expect(page.locator('[data-testid^="node-"][data-state="running"]')).toHaveCount(0);
}

interface ApiResult {
  node: string;
  state: string;
  quantities?: { path: string; value: number | number[]; unit: string; provenance: string }[];
}

test('Navion slice: create → 3-D view → run → edit → incremental re-run → compare → report', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');

  // steps 1–2: project from the public-data model; the template is chosen by vehicle class
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(NAVION);
  await dlg.getByTestId('np-name').fill('E2E Navion slice');
  await dlg.getByTestId('np-create').click();
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId('tree-/geometry/wings/htail')).toBeVisible();
  const projects = await getJson<{ id: string; name: string | null }[]>(request, '/api/projects');
  const pid = projects.filter((p) => p.name === 'E2E Navion slice').at(-1)?.id;
  expect(pid).toBeTruthy();
  const req = await getJson<{ requirements: { id: string; constraints: string[] }[] }>(request, `/api/projects/${pid}/requirements`);
  expect(req.requirements.map((r) => r.id).sort()).toEqual(['REQ-HQ', 'REQ-RANGE']);

  // step 3: the viewport draws the service's lofted mesh (structural frame, metres)
  const vp = page.getByTestId('viewport');
  await expect(vp).toContainText(/10 components · \d+ triangles/);
  await expect(vp).not.toContainText('No geometry mesh from the service');
  await expect(page.getByTestId('mesh-no-metadata')).toHaveCount(0);

  // steps 4–8: the full pipeline as real graph nodes; run all
  await page.getByTestId('tab-graph').click();
  for (const n of PIPELINE) await expect(page.getByTestId(`node-${n}`)).toHaveAttribute('data-state', 'stale');
  await page.getByTestId('run-all').click();
  await waitIdle(page);
  for (const n of PIPELINE) await expect(page.getByTestId(`node-${n}`)).toHaveAttribute('data-state', 'fresh');
  const res = await getJson<{ revision: string; results: ApiResult[] }>(request, `/api/projects/${pid}/results`);
  const q = (node: string, p: string) => res.results.find((r) => r.node === node)?.quantities?.find((x) => x.path === p);
  expect(q('derivatives', '/Cm_alpha')?.unit).toBe('1/rad');
  expect(q('derivatives', '/Cm_alpha')?.provenance).toBe('solver_output');
  expect(q('dynamics', '/short_period_zeta')?.value as number).toBeGreaterThan(0);
  expect(q('mission', '/range')?.unit).toBe('m');
  expect(q('simulation', '/flagged_samples')?.value).toBe(0);

  // results panel shows the dynamics node's values exactly as the API returns them
  await page.getByTestId('tab-results').click();
  const results = page.getByTestId('results');
  const zeta = q('dynamics', '/short_period_zeta')!;
  const row = results.getByTestId('result-dynamics').getByTestId('q-/short_period_zeta');
  await expect(row.getByTestId('q-value').locator('[data-value-si]')).toHaveAttribute('data-value-si', String(zeta.value));

  // step 9: edit the tail chord with a unit
  await page.getByTestId('tree-/geometry/wings/htail').click();
  const chord = page.getByTestId(`param-${CHORD}`);
  await chord.fill('4.3 ft');
  await chord.press('Enter');
  await page.getByTestId('preview-impact').click();
  await expect(page.getByTestId('impact')).toContainText('would become stale');
  await page.getByTestId('commit-message').fill('e2e: htail root chord 4.3 ft');
  await page.getByTestId('commit-edits').click();
  await expect(page.getByTestId(`param-${CHORD}`)).toHaveValue(/^1\.31064$/);

  // step 10: only the analyses that depend on the edit are stale; mass and propulsion stay fresh
  await page.getByTestId('tab-graph').click();
  for (const n of ['geometry', 'aero', 'aero_lattice', 'static_stability', 'derivatives', 'dynamics', 'simulation', 'mission'])
    await expect(page.getByTestId(`node-${n}`)).toHaveAttribute('data-state', 'stale');
  for (const n of ['mass', 'propulsion']) await expect(page.getByTestId(`node-${n}`)).toHaveAttribute('data-state', 'fresh');
  await page.getByTestId('run-all').click();
  await waitIdle(page);
  await expect(page.locator('[data-testid^="node-"][data-state="stale"]')).toHaveCount(0);

  // step 11: revision comparison shows the edit
  await page.getByTestId('tab-compare').click();
  await expect(page.getByTestId('model-diff')).toContainText(CHORD);

  // step 12: report with provenance
  await page.getByTestId('tab-report').click();
  await page.getByTestId('generate-report').click();
  await expect(page.getByTestId('report-ready')).toBeVisible({ timeout: 120_000 });
});

for (const assisted of [true, false]) {
  test(`Bundled Navion with measured aileron yaw ${assisted ? 'on' : 'off'}`, async ({ page, request }) => {
    const name = `Bundled Navion ${assisted ? 'assisted' : 'unassisted'}`;
    await page.goto('/');
    await page.getByTestId('new-project').click();
    await page.getByTestId('np-name').fill(name);
    await page.getByTestId('np-source').selectOption('navion');
    const toggle = page.getByTestId('np-assisted');
    await expect(toggle).toBeChecked();
    await expect(page.getByTestId('new-project-dialog')).toContainText('NASA TN D-5857');
    if (!assisted) await toggle.uncheck();
    await page.getByTestId('np-create').click();
    await expect(page.getByTestId('tree-/geometry/wings/htail')).toBeVisible();
    const projects = await getJson<{ id: string; name: string }[]>(request, '/api/projects');
    const project = projects.find((p) => p.name === name)!;
    const graph = await getJson<{ definition: { nodes: { name: string; settings: Record<string, unknown> }[] } }>(
      request, `/api/projects/${project.id}/graph`,
    );
    const settings = graph.definition.nodes.find((node) => node.name === 'derivatives')!.settings;
    expect(settings.roll_yaw).toBe(true);
    if (assisted) expect(settings.aileron_yaw).toMatchObject({ source: expect.stringContaining('NASA TN D-5857') });
    else expect(settings.aileron_yaw).toBeNull();
  });
}
