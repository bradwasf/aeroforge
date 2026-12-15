/**
 * Plots of array outputs from fresh results (e.g. a polar: CL vs alpha). Choose a node, an X
 * and one or more Y series of equal length; axes are labelled with the quantity and display
 * unit. Rendering uses uPlot (MIT; small, fast canvas plotting with scientific axes).
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import uPlot from 'uplot';
import { useResults } from '../api/hooks';
import type { Quantity } from '../api/types';
import { ErrorBanner, Loading, Provenance, Unavailable, useDisplayUnit } from '../components/bits';
import { prettyUnit } from '../lib/format';
import { themeStore } from '../lib/theme';
import { useStore } from '../lib/store';
import { fromSi } from '../lib/units';
import { useApp } from '../state/app';

type ArrayQ = Quantity & { value: number[] };

/** A colour token's current value (tokens.css), read when the chart is (re)built for a theme. */
function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
const SERIES = ['--series-1', '--series-2', '--series-3', '--series-4', '--series-5', '--series-6'];

function conv(v: number[], disp: string): number[] {
  try {
    return v.map((x) => fromSi(x, disp));
  } catch {
    return v;
  }
}

function Chart({ x, ys, node }: { x: ArrayQ; ys: ArrayQ[]; node: string }) {
  const host = useRef<HTMLDivElement>(null);
  const theme = useStore(themeStore, (t) => t);
  const xd = useDisplayUnit(x.unit);
  const yd = useDisplayUnit(ys[0]?.unit ?? '1');
  useEffect(() => {
    const el = host.current;
    if (!el || ys.length === 0) return;
    // the theme store applies [data-theme] to <html> before React re-renders, so the tokens
    // read here are the new theme's (the effect re-runs on `theme`)
    const axisStroke = token('--fg-2');
    const grid = { stroke: token('--line'), width: 1 };
    const seriesColors = SERIES.map(token);
    // sort by x so lines are drawn monotonically (values unchanged)
    const order = x.value.map((_, i) => i).sort((a, b) => (x.value[a] as number) - (x.value[b] as number));
    const xs = conv(order.map((i) => x.value[i] as number), xd);
    const data: uPlot.AlignedData = [xs, ...ys.map((y) => conv(order.map((i) => y.value[i] as number), yd))];
    const opts: uPlot.Options = {
      width: Math.max(300, el.clientWidth - 16),
      height: Math.max(220, el.clientHeight - 16),
      title: `${node}`,
      scales: { x: { time: false } },
      axes: [
        { label: `${x.path.replace(/^\//, '')} [${prettyUnit(xd) || '1'}]`, stroke: axisStroke, grid, ticks: grid, font: '11px ui-monospace, monospace', labelFont: '500 12px ui-sans-serif, system-ui' },
        { label: `${ys.map((y) => y.path.replace(/^\//, '')).join(', ')} [${prettyUnit(yd) || '1'}]`, stroke: axisStroke, grid, ticks: grid, font: '11px ui-monospace, monospace', labelFont: '500 12px ui-sans-serif, system-ui', size: 60 },
      ],
      series: [
        { label: x.path },
        ...ys.map((y, i) => ({ label: `${y.path} [${prettyUnit(yd) || '1'}]`, stroke: seriesColors[i % seriesColors.length], width: 2, points: { show: true, size: 4 } })),
      ],
      legend: { show: true },
    };
    const plot = new uPlot(opts, data, el);
    const ro = new ResizeObserver(() => plot.setSize({ width: Math.max(300, el.clientWidth - 16), height: Math.max(220, el.clientHeight - 60) }));
    ro.observe(el);
    return () => {
      ro.disconnect();
      plot.destroy();
    };
  }, [x, ys, node, theme, xd, yd]);
  return <div ref={host} className="plot-host" style={{ flex: 1, minHeight: 0 }} data-testid="plot" />;
}

export function Plots() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const sel = useApp((s) => (s.selection?.kind === 'node' ? s.selection.name : null));
  const q = useResults(project, revision);

  const candidates = useMemo(() => {
    const out: { node: string; arrays: ArrayQ[] }[] = [];
    for (const r of q.data?.results ?? []) {
      const arrays = r.quantities.filter((x): x is ArrayQ => Array.isArray(x.value) && x.value.length > 1);
      if (arrays.length >= 2) out.push({ node: r.node, arrays });
    }
    return out;
  }, [q.data]);

  const [node, setNode] = useState<string | null>(null);
  const [xPath, setX] = useState<string | null>(null);
  const [yPaths, setY] = useState<string[]>([]);
  const cur = candidates.find((c) => c.node === (node ?? sel)) ?? candidates[0];
  const x = cur?.arrays.find((a) => a.path === xPath) ?? cur?.arrays[0];
  const sameLen = cur?.arrays.filter((a) => a !== x && a.value.length === x?.value.length) ?? [];
  const ys = yPaths.length ? sameLen.filter((a) => yPaths.includes(a.path)) : sameLen.slice(0, 1);
  const sameUnit = ys.filter((y) => y.unit === ys[0]?.unit);

  if (!project) return <div className="empty">Select a project.</div>;
  if (q.status === 'loading' && !q.data) return <Loading what="results" />;
  if (q.error && !q.data) return <ErrorBanner error={q.error} />;
  if (candidates.length === 0)
    return (
      <Unavailable title="Nothing to plot for this revision">
        Plots draw array outputs (e.g. polars, sweeps) from analysis results that are fresh for the viewed revision. None of the current results has two or more
        array outputs — run the analyses, or add a sweep/polar analysis node to the graph.
      </Unavailable>
    );

  return (
    <div className="panel" data-testid="plots">
      <div className="toolbar">
        <label className="hstack">
          node
          <select className="select" value={cur?.node} onChange={(e) => (setNode(e.target.value), setX(null), setY([]))}>
            {candidates.map((c) => (
              <option key={c.node}>{c.node}</option>
            ))}
          </select>
        </label>
        <label className="hstack">
          x
          <select className="select mono" value={x?.path} onChange={(e) => (setX(e.target.value), setY([]))}>
            {cur?.arrays.map((a) => (
              <option key={a.path} value={a.path}>
                {a.path} [{a.unit}]
              </option>
            ))}
          </select>
        </label>
        <label className="hstack">
          y
          <select
            className="select mono"
            multiple
            size={1}
            value={ys.map((y) => y.path)}
            onChange={(e) => setY([...e.target.selectedOptions].map((o) => o.value))}
            style={{ height: 22 }}
          >
            {sameLen.map((a) => (
              <option key={a.path} value={a.path}>
                {a.path} [{a.unit}]
              </option>
            ))}
          </select>
        </label>
        {x && <Provenance value={x.provenance} long />}
        {sameUnit.length < ys.length && <span className="warn-text">only series in {ys[0]?.unit} are drawn on one axis</span>}
      </div>
      {x && sameUnit.length > 0 ? (
        <Chart x={x} ys={sameUnit} node={cur?.node ?? ''} />
      ) : (
        <div className="empty">Choose a Y series with the same length as X.</div>
      )}
    </div>
  );
}
