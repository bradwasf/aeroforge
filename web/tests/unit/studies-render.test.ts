/**
 * Studies panel rendering (issue #110 review), server-side rendered with react-dom/server (no
 * DOM needed): a quantile level is a probability, never converted with the output's display
 * unit; the best feasible objective is shown with its unit like the optimum's; KKT keys and
 * values appear exactly as the service returned them.
 */
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it } from 'vitest';
import { OptimisationResult, OutputStats } from '../../src/panels/Studies';
import { app } from '../../src/state/app';

const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/\s+/g, ' ');

beforeEach(() => {
  // the user shows areas in cm² (a display unit other than SI)
  app.set((s) => ({ ...s, displayUnits: { 'm^2': 'cm^2' } }));
});

describe('Monte Carlo statistics', () => {
  it('quantile levels are shown as levels, values in the display unit', () => {
    const s = {
      unit: 'm^2', n_total: 20, n_ok: 20, n_failed: 0, mean: 15.4, std: 0.12, min: 15.1, max: 15.6,
      quantiles: [
        { p: 0.05, value: 15.2, interval: { lower: null, upper: 15.3, unbounded: 'lower', coverage: 0.96, reason: 'one-sided' } },
        { p: 0.5, value: 15.4, interval: { lower: 15.3, upper: 15.5, coverage: 0.95, reason: '' } },
      ],
    };
    const html = renderToStaticMarkup(createElement(OutputStats, { name: 'aero.reference_area', s }));
    const row = (p: string) => text(/<tr data-testid="stats-quantile-[^"]+">.*?<\/tr>/g.exec(html.slice(html.indexOf(`stats-quantile-${p}"`) - 30))?.[0] ?? '');
    expect(row('0.05')).toMatch(/^ ?0\.05 152000 /); // p as a level; value 15.2 m² = 152000 cm²
    expect(row('0.5')).toMatch(/^ ?0\.5 154000 /);
    expect(html).not.toContain('>500<'); // 0.05 "m²" converted to cm²
    expect(html).not.toContain('>5000<');
  });
});

describe('optimisation result', () => {
  const res = {
    status: 'converged',
    termination: { driver: 'SLSQP', success: true },
    evaluations: { total: 6 },
    optimum: {
      feasible: true,
      objective: { name: 'aero.reference_area', value: 12.108, unit: 'm^2', sense: 'minimize' },
      variables: [{ name: '/geometry/wings/main_wing/sections/0/chord', value: 1, unit: 'm', lower: 1, upper: 2, at_bound: 'lower' }],
      constraints: [],
    },
    best_feasible: { index: 3, objective: 12.108, x: [1], constraints: [] },
    kkt: { status: 'satisfied', relative_residual: 1.234567890123e-7, feasible: true, active_bounds: { '/geometry/wings/main_wing/sections/0/chord': 'lower' } },
  };
  const render = () => renderToStaticMarkup(createElement(OptimisationResult, { project: 'p', id: 'o1', res }));

  it('the best feasible objective uses the display unit, like the optimum', () => {
    const best = text(/data-testid="opt-best-feasible".*?<\/dl>/s.exec(render())?.[0] ?? '');
    expect(best).toContain('121080 cm²'); // 12.108 m², not the bare SI number
  });

  it('KKT keys and values exactly as returned', () => {
    const kkt = /data-testid="opt-kkt".*?<\/dl>/s.exec(render())?.[0] ?? '';
    expect(kkt).toContain('>relative_residual<');
    expect(kkt).toContain('>1.234567890123e-7<');
    expect(kkt).toContain('>true<');
    expect(text(kkt)).toContain('{"/geometry/wings/main_wing/sections/0/chord":"lower"}');
    expect(kkt).toContain('data-status="satisfied"');
  });
});
