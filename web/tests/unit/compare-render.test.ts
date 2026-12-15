/** A reported absolute change must survive when its percentage is unresolved. */
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { OutputDelta } from '../../src/api/types';
import { DeltaRow } from '../../src/panels/Compare';

function render(values: Partial<OutputDelta>) {
  const o: OutputDelta = {
    path: '/residual', unit: '1', provenance_a: 'solver_output', provenance_b: 'solver_output',
    a: 1e-12, b: 3e-12, delta: 2e-12, rel_delta: null, ...values,
  };
  return renderToStaticMarkup(createElement(DeltaRow, { node: 'trim', o }));
}

describe('revision comparison', () => {
  it('keeps both raw values, the signed delta and the reporting threshold', () => {
    const html = render({ rel_delta_reason: 'within_resolution', rel_delta_floor: 1e-10 });
    expect(html).toContain('Unresolved');
    for (const value of [1e-12, 3e-12, 2e-12, 1e-10]) {
      expect(html).toContain(`data-value-si="${value}"`);
    }
    expect(html).not.toContain('%');
  });

  it('uses the server’s decision even for tiny values and identifies undefined ratios', () => {
    expect(render({ rel_delta: 2 })).toContain('+200.00 %');
    expect(render({ a: 0, rel_delta_reason: 'zero_baseline' })).toContain('Undefined (A = 0)');
    expect(render({ rel_delta_reason: 'overflow' })).toContain('Ratio overflow');
  });
});
