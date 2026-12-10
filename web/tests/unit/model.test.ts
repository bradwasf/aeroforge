import { describe, expect, it } from 'vitest';
import { componentTree, escapePtr, leafLabel, leaves, resolvePtr, splitPtr } from '../../src/lib/model';
import { layoutDag } from '../../src/lib/dag';

const model = {
  meta: { name: 'x', vehicle_class: 'fixed_wing' },
  geometry: {
    wings: {
      main_wing: { role: 'main_wing', sections: [{ leading_edge: [2, 0, 0.5], chord: 1.6 }] },
      'h/tail': { role: 'horizontal_tail', sections: [] },
    },
    bodies: {},
  },
  requirements: { R1: { kind: 'range', title: 'Range' } },
};
const units = {
  '/geometry/wings/main_wing/sections/0/leading_edge/0': 'm',
  '/geometry/wings/main_wing/sections/0/leading_edge/1': 'm',
  '/geometry/wings/main_wing/sections/0/leading_edge/2': 'm',
  '/geometry/wings/main_wing/sections/0/chord': 'm',
};

describe('JSON pointers', () => {
  it('escape/split round-trip', () => {
    expect(splitPtr(`/a/${escapePtr('h/tail')}/~0x`)).toEqual(['a', 'h/tail', '~x']);
    expect(resolvePtr(model, '/geometry/wings/h~1tail/role')).toBe('horizontal_tail');
    expect(resolvePtr(model, '/geometry/wings/main_wing/sections/0/chord')).toBe(1.6);
    expect(resolvePtr(model, '/nope/x')).toBeUndefined();
    expect(() => splitPtr('a')).toThrow();
  });
});

describe('componentTree', () => {
  it('groups non-empty collections with escaped ids', () => {
    const t = componentTree(model);
    expect(t.map((g) => g.label)).toEqual(['Metadata', 'Lifting surfaces', 'Requirements']);
    const wings = t[1]!;
    expect(wings.children.map((c) => [c.label, c.path, c.kind, c.geometric])).toEqual([
      ['h/tail', '/geometry/wings/h~1tail', 'horizontal_tail', true],
      ['main_wing', '/geometry/wings/main_wing', 'main_wing', true],
    ]);
  });
});

describe('leaves', () => {
  it('lists scalar leaves with SI units', () => {
    const l = leaves(model, units, '/geometry/wings/main_wing');
    expect(l.map((x) => [x.rel, x.unit, x.kind])).toEqual([
      ['role', null, 'string'],
      ['sections/0/leading_edge/0', 'm', 'number'],
      ['sections/0/leading_edge/1', 'm', 'number'],
      ['sections/0/leading_edge/2', 'm', 'number'],
      ['sections/0/chord', 'm', 'number'],
    ]);
    expect(leafLabel('sections/0/leading_edge/2')).toBe('sections.0.leading_edge.z');
    expect(leafLabel('sections/0/chord')).toBe('sections.0.chord');
  });
});

describe('layoutDag', () => {
  it('layers by longest path and orders by barycentre', () => {
    const { pos, layers } = layoutDag(['geom', 'mass', 'aero', 'perf'], [
      { from: 'geom', to: 'aero' },
      { from: 'geom', to: 'mass' },
      { from: 'aero', to: 'perf' },
      { from: 'mass', to: 'perf' },
      { from: 'geom', to: 'perf' },
    ]);
    expect(layers).toEqual([['geom'], ['aero', 'mass'], ['perf']]);
    expect(pos.perf).toEqual({ layer: 2, index: 0 });
  });
  it('rejects cycles', () => {
    expect(() => layoutDag(['a', 'b'], [{ from: 'a', to: 'b' }, { from: 'b', to: 'a' }])).toThrow(/cycle/);
  });
});
