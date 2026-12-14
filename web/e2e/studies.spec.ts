/**
 * Studies panel (issue #110) against the real API, no request mocked: define a Monte Carlo
 * experiment (a refused definition first), run it and read its statistics, recompute them at
 * another confidence and other quantiles, cancel a long run and see it reported as incomplete;
 * define and run an optimisation, read its status and KKT check exactly as the service returns
 * them, and propose the optimum as a draft (the head does not move).
 */
import { readFileSync } from 'node:fs';
import { formatNumber } from '../src/lib/format';
import { expect, test, type APIRequestContext, type Page } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;
const CHORD = '/geometry/wings/main_wing/sections/0/chord';
// the fixed_wing template's `aero` node (aero.sweep) reports the wing reference area, a scalar
// that follows the root chord; it is the output the editor's starter definitions use
const AREA = 'aero.reference_area';

async function getJson<T>(request: APIRequestContext, url: string): Promise<T> {
  const r = await request.get(url);
  expect(r.ok(), `${url} → ${r.status()}`).toBe(true);
  return (await r.json()) as T;
}

/** Open the editor of a new study of the shown kind, write `definition` and save it. */
async function define(page: Page, definition: unknown, ok = true) {
  await page.getByTestId('study-new').click();
  await page.getByTestId('study-definition').fill(JSON.stringify(definition, null, 2));
  await page.getByTestId('study-save').click();
  // saved: the editor gives way to the study's detail
  if (ok) await expect(page.getByTestId('study-editor')).toHaveCount(0);
}

interface Stats {
  confidence: number;
  cancelled_cases: number[];
  outputs: Record<string, { mean: number; n_ok: number; quantiles: { p: number; value: number }[] }>;
}

test('studies: experiment statistics, cancelled run, optimum with KKT, draft proposal', async ({ page, request }) => {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  const created = await request.post('/api/projects', {
    data: { name: 'E2E studies', model: JSON.parse(readFileSync(MODEL, 'utf8')), template: 'auto', message: 'initial model' },
  });
  expect(created.status()).toBe(201);
  const pid = ((await created.json()) as { id: string }).id;

  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId(`project-${pid}`).click();
  await page.getByTestId('tab-studies').click();
  await expect(page.getByTestId('studies')).toBeVisible();

  // --- a definition the service refuses: its message is shown, nothing is stored
  await define(page, { name: 'bad', mode: 'random', samples: 10, parameters: [{ path: CHORD, distribution: { kind: 'normal', std: '0.02 m' } }], outputs: ['aero'] }, false);
  await expect(page.getByTestId('study-editor').getByRole('alert')).toBeVisible();
  expect(await getJson<unknown[]>(request, `/api/projects/${pid}/experiments`)).toEqual([]);
  await page.getByTestId('study-editor').getByRole('button', { name: 'Cancel' }).click();

  // --- Monte Carlo experiment: define, run, statistics as computed by the service
  const mc = {
    name: 'E2E chord MC', mode: 'random', seed: 3, samples: 20,
    parameters: [{ path: CHORD, distribution: { kind: 'normal', std: '0.02 m' } }],
    outputs: [AREA], statistics: { confidence: 0.9, quantiles: [0.1, 0.5, 0.9] },
  };
  await define(page, mc);
  const exps = await getJson<{ id: string; name: string }[]>(request, `/api/projects/${pid}/experiments`);
  const eid = exps.find((e) => e.name === mc.name)!.id;
  const exp = page.getByTestId(`experiment-${eid}`);
  await expect(exp).toBeVisible();
  await expect(exp).toContainText('Not run yet.');
  await exp.getByTestId('study-run-start').click();
  await expect(exp.getByTestId('study-job')).toHaveAttribute('data-state', 'completed', { timeout: 120_000 });
  await expect(exp.getByTestId('experiment-statistics')).toBeVisible();
  const stored = (await getJson<{ results: { statistics: Stats } }>(request, `/api/projects/${pid}/experiments/${eid}`)).results.statistics;
  const area = stored.outputs[AREA]!;
  expect(area.n_ok).toBe(20);
  const out = exp.getByTestId(`stats-${AREA}`);
  await expect(out.getByTestId('stats-mean')).toHaveText(formatNumber(area.mean));
  await expect(exp.getByTestId('stats-shown-confidence')).toHaveText('0.9');
  await expect(out.getByTestId('stats-quantile-0.5')).toContainText(formatNumber(area.quantiles[1]!.value));
  await expect(exp.getByTestId('stats-cancelled')).toHaveText('none');
  await expect(exp.getByTestId('experiment-complete')).toHaveText('yes');

  // recompute at another confidence and other quantiles (GET …/statistics)
  await exp.getByTestId('stats-confidence').fill('0.8');
  await exp.getByTestId('stats-quantiles').fill('0.25, 0.75');
  await exp.getByTestId('stats-recompute').click();
  await expect(exp.getByTestId('stats-shown-confidence')).toHaveText('0.8');
  const re = await getJson<Stats>(request, `/api/projects/${pid}/experiments/${eid}/statistics?confidence=0.8&quantiles=0.25&quantiles=0.75`);
  await expect(out.getByTestId('stats-quantile-0.25')).toContainText(formatNumber(re.outputs[AREA]!.quantiles[0]!.value));
  await expect(out.getByTestId('stats-quantile-0.75')).toBeVisible();
  await expect(out.getByTestId('stats-quantile-0.5')).toHaveCount(0);

  // --- a long run cancelled from the panel: reported incomplete, statistics over the prefix
  const long = { ...mc, name: 'E2E long MC', samples: 10_000 };
  await define(page, long);
  const lid = (await getJson<{ id: string; name: string }[]>(request, `/api/projects/${pid}/experiments`)).find((e) => e.name === long.name)!.id;
  const lexp = page.getByTestId(`experiment-${lid}`);
  await lexp.getByTestId('study-run-start').click();
  await expect(lexp.getByTestId('study-progress')).toBeVisible({ timeout: 60_000 });
  await lexp.getByTestId('study-run-cancel').click();
  await expect(lexp.getByTestId('study-job')).toHaveAttribute('data-state', 'cancelled', { timeout: 120_000 });
  await expect(lexp.getByTestId('experiment-complete')).toContainText('no');
  await expect(lexp.getByTestId('stats-note')).toContainText('run incomplete');
  const cancelled = (await getJson<{ results: { statistics: Stats } }>(request, `/api/projects/${pid}/experiments/${lid}`)).results.statistics.cancelled_cases;
  await expect(lexp.getByTestId('stats-cancelled')).toHaveText(cancelled.length ? `${cancelled.join(', ')} (not samples: neither successes nor failures)` : 'none');

  // --- optimisation: minimum wing area over the root chord (a bound-active optimum)
  await page.getByTestId('studies-kind-optimisation').click();
  const study = {
    name: 'E2E min area', objective: { output: AREA, sense: 'minimize' },
    design_variables: [{ path: CHORD, lower: '1.0 m', upper: '2.0 m' }], driver: { method: 'SLSQP', maxiter: 50 },
  };
  await define(page, study);
  const oid = (await getJson<{ id: string; name: string }[]>(request, `/api/projects/${pid}/optimisations`)).find((o) => o.name === study.name)!.id;
  const opt = page.getByTestId(`optimisation-${oid}`);
  await opt.getByTestId('study-run-start').click();
  await expect(opt.getByTestId('study-job')).toHaveAttribute('data-state', 'completed', { timeout: 120_000 });
  const res = (await getJson<{ results: { status: string; kkt: Record<string, unknown>; optimum: { variables: { at_bound: string | null }[] } } }>(
    request, `/api/projects/${pid}/optimisations/${oid}`,
  )).results;
  // status and KKT verdict exactly as returned (whatever the service's status vocabulary is)
  await expect(opt.getByTestId('opt-status')).toHaveText(res.status);
  await expect(opt.getByTestId('kkt-status')).toHaveText(String(res.kkt.status));
  for (const k of Object.keys(res.kkt)) await expect(opt.getByTestId(`kkt-${k}`)).toHaveCount(1);
  await expect(opt.getByTestId('opt-variables')).toContainText(res.optimum.variables[0]!.at_bound ?? '—');
  await expect(page.getByTestId(`study-${oid}`)).toContainText(res.status);

  // --- propose the optimum: a draft revision; the head does not move
  const before = await getJson<{ id: string; is_head: boolean; status: string }[]>(request, `/api/projects/${pid}/revisions`);
  await opt.getByTestId('opt-propose-message').fill('E2E optimum for review');
  await opt.getByTestId('opt-propose-button').click();
  await expect(opt.getByTestId('opt-proposed')).toContainText('draft');
  const after = await getJson<{ id: string; is_head: boolean; status: string; message: string }[]>(request, `/api/projects/${pid}/revisions`);
  expect(after.length).toBe(before.length + 1);
  expect(after.find((r) => r.is_head)?.id).toBe(before.find((r) => r.is_head)?.id);
  expect(after.find((r) => r.message === 'E2E optimum for review')?.status).toBe('draft');
});
