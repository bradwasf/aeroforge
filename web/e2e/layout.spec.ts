/**
 * Layout regressions found in IDE screenshots at 876f21e (1600×1000, test-fixture model):
 *  L1  Parameters: every `param-*` field, and its unit select, shares a row with its label: the
 *      boxes overlap vertically and their centres are within a third of a row of each other. In
 *      the narrow inspector the field and its unit used to wrap onto two lines, and the label,
 *      centred in the taller row, sat a line below the field.
 *  L2  Console: the source column is one line (a fixed width, ellipsis, the full text in a
 *      title), timestamps stay in one column, and each line's message starts on the line's
 *      first row.
 */
import { expect, test, type Page } from './fixtures';

const MODEL = process.env.AEROFORGE_E2E_MODEL;

async function openFixtureProject(page: Page, name: string) {
  if (!MODEL) throw new Error('AEROFORGE_E2E_MODEL not set — run through `npm run e2e`');
  await page.goto('/');
  await expect(page.getByTestId('connection')).toHaveAttribute('data-state', 'open');
  await page.getByTestId('new-project').click();
  const dlg = page.getByTestId('new-project-dialog');
  await dlg.getByTestId('np-file').setInputFiles(MODEL);
  // the dev and served projects share one service home: keep the names distinct
  await dlg.getByTestId('np-name').fill(`${name} ${test.info().project.name}`);
  await dlg.getByTestId('np-create').click();
  await expect(dlg).toHaveCount(0);
}

interface Row {
  id: string;
  label: string;
  field: [number, number];
  unit: [number, number] | null;
  unitClipped: boolean;
  labelBox: [number, number];
}

const overlaps = (a: [number, number], b: [number, number]) => a[0] < b[1] && b[0] < a[1];
const centre = (a: [number, number]) => (a[0] + a[1]) / 2;

test('L1: every parameter field shares a row with its label', async ({ page }) => {
  await openFixtureProject(page, 'layout params');
  for (const path of ['/geometry/wings/main_wing', '/geometry/wings/htail', '/geometry/fuselages/fuselage']) {
    const node = page.getByTestId(`tree-${path}`);
    if ((await node.count()) === 0) continue;
    await node.click();
    const fields = page.locator('[data-testid="parameters"] [data-testid^="param-"]');
    await expect(fields.first()).toBeVisible();
    const rows: Row[] = await fields.evaluateAll((els) =>
      els.map((el) => {
        const dd = el.closest('dd');
        const dt = dd?.previousElementSibling as HTMLElement | null;
        const f = el.getBoundingClientRect();
        const l = dt?.querySelector('span')?.getBoundingClientRect() ?? dt?.getBoundingClientRect();
        const sel = dd?.querySelector('select');
        const u = sel?.getBoundingClientRect();
        // the unit select is neither squeezed below its natural width (its text clipped) nor
        // cut off by a clipping ancestor
        let unitClipped = false;
        if (sel && u) {
          const flex = sel.style.flex;
          sel.style.flex = 'none';
          sel.style.minWidth = 'max-content';
          const natural = sel.getBoundingClientRect().width;
          sel.style.flex = flex;
          sel.style.minWidth = '';
          if (u.width < natural - 0.5) unitClipped = true;
          for (let a = sel.parentElement; a; a = a.parentElement) {
            const cs = getComputedStyle(a);
            if (cs.overflowX === 'visible') continue;
            const r = a.getBoundingClientRect();
            if (u.right > r.right + 0.5 || u.left < r.left - 0.5) unitClipped = true;
          }
        }
        return {
          id: el.getAttribute('data-testid') ?? '',
          label: dt?.tagName === 'DT' ? (dt.textContent ?? '') : `<no dt: ${dt?.tagName}>`,
          field: [f.top, f.bottom] as [number, number],
          unit: u ? ([u.top, u.bottom] as [number, number]) : null,
          unitClipped,
          labelBox: l ? ([l.top, l.bottom] as [number, number]) : ([NaN, NaN] as [number, number]),
        };
      }),
    );
    expect(rows.length).toBeGreaterThan(3);
    const row = (r: Row) => r.field[1] - r.field[0];
    const off = rows.filter(
      (r) =>
        !overlaps(r.field, r.labelBox) ||
        Math.abs(centre(r.field) - centre(r.labelBox)) > row(r) / 3 ||
        (r.unit !== null && Math.abs(centre(r.unit) - centre(r.field)) > row(r) / 3) ||
        r.unitClipped,
    );
    expect(off, `fields not on their label's row under ${path}`).toEqual([]);
    // and the label column is one column: every label starts at the same x
    const xs = await page
      .locator('[data-testid="parameters"] dl.props > dt')
      .evaluateAll((els) => [...new Set(els.map((e) => Math.round(e.getBoundingClientRect().left)))]);
    expect(xs).toHaveLength(1);
  }
});

test('L2: console source column is one line and timestamps align', async ({ page }) => {
  await openFixtureProject(page, 'demo-aircraft-test-fixture with a long name');
  await page.getByTestId('tab-console').click();
  const lines = page.locator('[data-testid="console"] .line');
  await expect(lines.first()).toBeVisible();
  const geo = await lines.evaluateAll((els) =>
    els.map((line) => {
      const t = line.querySelector('.t') as HTMLElement;
      const k = line.querySelector('.k') as HTMLElement;
      const m = line.querySelector('.m') as HTMLElement | null;
      // count the source text's line boxes, not the element's height: a long message wraps
      // and the flex row stretches every column to its height
      const range = document.createRange();
      range.selectNodeContents(k);
      const kLines = new Set(Array.from(range.getClientRects(), (r) => Math.round(r.top))).size;
      return {
        source: k.textContent ?? '',
        title: k.getAttribute('title'),
        tLeft: Math.round(t.getBoundingClientRect().left),
        kLeft: Math.round(k.getBoundingClientRect().left),
        kLines,
        kTop: k.getBoundingClientRect().top,
        mTop: m ? m.getBoundingClientRect().top : NaN,
      };
    }),
  );
  expect(geo.length).toBeGreaterThan(0);
  expect(new Set(geo.map((g) => g.tLeft)).size).toBe(1); // timestamps in one column
  expect(new Set(geo.map((g) => g.kLeft)).size).toBe(1); // sources in one column
  for (const g of geo) {
    expect(g.kLines, `source "${g.source}" wraps`).toBe(1);
    expect(g.title).toBe(g.source); // the full source is in the tooltip
    expect(Math.abs(g.mTop - g.kTop)).toBeLessThan(2); // the message starts on the same row
  }
  expect(geo.some((g) => g.source.length > 20)).toBe(true); // a long source was exercised
});
