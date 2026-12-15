/** React wrapper of the three.js viewport: mesh from the service, selection sync, camera tools. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import { useQuery } from '../api/query';
import { ErrorBanner, Unavailable } from '../components/bits';
import { useCommands } from '../lib/commands';
import { resolvedTheme, themeStore } from '../lib/theme';
import { useStore } from '../lib/store';
import { app, patch, useApp } from '../state/app';
import { MeshMetadataError, normalizeMesh } from './mesh';
import { ViewportScene, type SceneColors } from './scene';

function colors(): SceneColors {
  const cs = getComputedStyle(document.documentElement);
  const v = (n: string) => cs.getPropertyValue(n).trim() || '#888';
  return {
    bg: v('--vp-bg'),
    grid: v('--vp-grid'),
    surface: resolvedTheme() === 'dark' ? '#9aa3b2' : '#b8bfca',
    control: resolvedTheme() === 'dark' ? '#c89a5a' : '#d9a35f',
    selected: v('--accent'),
    edge: resolvedTheme() === 'dark' ? '#1a1d22' : '#59606b',
  };
}

export function Viewport() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const selected = useApp((s) => (s.selection?.kind === 'component' ? s.selection.path : null));
  const theme = useStore(themeStore, (t) => t);
  const host = useRef<HTMLDivElement>(null);
  const scene = useRef<ViewportScene | null>(null);
  const [proj, setProj] = useState<'perspective' | 'orthographic'>('perspective');
  const [webglError, setWebglError] = useState<string | null>(null);
  const [tris, setTris] = useState(0);
  // The mesh route is provided by the geometry module; discover it from the live OpenAPI doc.
  const route = useQuery('route:mesh', () => api.findRoute((p) => p.startsWith('/api/projects/{project}') && /mesh/.test(p) && !p.includes('{revision}')));
  const meshRoute = route.data ?? null;
  const mesh = useQuery(project && meshRoute ? `mesh:${project}:${revision ?? 'head'}` : null, () =>
    api.getDiscovered(meshRoute as string, project as string, revision),
  );
  const parsed = useMemo(() => {
    if (!mesh.data) return { comps: null, warnings: [] as string[], error: null as string | null, noMetadata: null as string | null };
    try {
      const m = normalizeMesh(mesh.data);
      return { comps: m.components, warnings: m.warnings, error: null, noMetadata: null };
    } catch (e) {
      // A mesh without frame/units metadata is an honest "unavailable" state, not a parse error.
      if (e instanceof MeshMetadataError) return { comps: null, warnings: [], error: null, noMetadata: e.message };
      return { comps: null, warnings: [], error: e instanceof Error ? e.message : String(e), noMetadata: null };
    }
  }, [mesh.data]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    try {
      const s = new ViewportScene(el, colors());
      s.onPick = (id) => {
        if (id) patch({ selection: { kind: 'component', path: id }, right: 'parameters' });
        else if (app.get().selection?.kind === 'component') patch({ selection: null });
      };
      scene.current = s;
      return () => {
        s.dispose();
        scene.current = null;
      };
    } catch (e) {
      // WebGL context creation failed (external system); surface it once
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setWebglError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const lastProject = useRef<string | null>(null);
  useEffect(() => {
    const s = scene.current;
    if (!s) return;
    const refit = lastProject.current !== project;
    lastProject.current = project;
    setTris(s.setMeshes(parsed.comps ?? [], refit));
  }, [parsed.comps, project]);

  useEffect(() => scene.current?.setSelected(selected), [selected, parsed.comps]);
  useEffect(() => scene.current?.setColors(colors()), [theme]);

  const inViewport = () => (app.get().center === 'viewport' ? true : 'viewport not visible');
  useCommands(
    () => [
      { id: 'viewport.fit', title: 'Fit to view', group: 'Viewport', shortcut: 'F', enabled: inViewport, run: () => scene.current?.fit() },
      {
        id: 'viewport.projection',
        title: 'Toggle orthographic / perspective',
        group: 'Viewport',
        shortcut: 'O',
        enabled: inViewport,
        run: () => {
          const next = scene.current?.projection === 'perspective' ? 'orthographic' : 'perspective';
          scene.current?.setProjection(next);
          setProj(next);
        },
      },
      { id: 'viewport.iso', title: 'Isometric view', group: 'Viewport', shortcut: 'I', enabled: inViewport, run: () => scene.current?.view('iso') },
      { id: 'viewport.front', title: 'Front view (looking aft)', group: 'Viewport', shortcut: 'Shift+F', enabled: inViewport, run: () => scene.current?.view('front') },
      { id: 'viewport.top', title: 'Top view', group: 'Viewport', shortcut: 'T', enabled: inViewport, run: () => scene.current?.view('top') },
      { id: 'viewport.side', title: 'Side view (from starboard)', group: 'Viewport', shortcut: 'S', enabled: inViewport, run: () => scene.current?.view('side') },
      {
        id: 'viewport.deselect',
        title: 'Clear selection',
        group: 'Viewport',
        shortcut: 'Escape',
        enabled: () => (app.get().selection ? true : 'nothing selected'),
        run: () => patch({ selection: null }),
      },
    ],
    [],
  );

  const missing = project && route.status === 'success' && meshRoute === null;
  return (
    <div className="viewport" data-testid="viewport">
      <div ref={host} style={{ position: 'absolute', inset: 0 }} />
      {webglError && (
        <div style={{ position: 'absolute', inset: 0, overflow: 'auto' }}>
          <Unavailable title="3-D viewport unavailable" capability="WebGL in this browser">
            {webglError}
          </Unavailable>
        </div>
      )}
      {!project && <div className="hud tl dim" style={{ padding: 12 }}>Select or create a project.</div>}
      {missing && (
        <div style={{ position: 'absolute', inset: 0, overflow: 'auto', background: 'var(--vp-bg)' }}>
          <Unavailable title="No geometry mesh from the service" capability="geometry mesh route in the service API (geometry module viewport payload)">
            The viewport draws the lofted surfaces computed by the service’s geometry analysis. This service build does not provide them yet, so nothing is drawn
            here rather than an approximation. Components can still be selected and edited from the explorer.
          </Unavailable>
        </div>
      )}
      {parsed.noMetadata && (
        <div style={{ position: 'absolute', inset: 0, overflow: 'auto', background: 'var(--vp-bg)' }} data-testid="mesh-no-metadata">
          <Unavailable title="Mesh unavailable: mesh lacks frame/units metadata" capability="frame and units declaration in the mesh payload">
            The service sent a mesh without declaring its coordinate frame, its structural→three.js matrix or its length unit ({parsed.noMetadata}). Drawing it
            would mean guessing the axes and scale, so nothing is drawn.
          </Unavailable>
        </div>
      )}
      {(route.error || mesh.error || parsed.error) && (
        <div style={{ position: 'absolute', left: 0, right: 0, top: 0 }}>
          <ErrorBanner error={route.error ?? mesh.error ?? new Error(`mesh payload rejected: ${parsed.error}`)} />
        </div>
      )}
      <div className="hud tr">
        <button className={`btn${proj === 'perspective' ? ' on' : ''}`} onClick={() => (scene.current?.setProjection('perspective'), setProj('perspective'))} title="Perspective (O)">
          Persp
        </button>
        <button className={`btn${proj === 'orthographic' ? ' on' : ''}`} onClick={() => (scene.current?.setProjection('orthographic'), setProj('orthographic'))} title="Orthographic (O)">
          Ortho
        </button>
        <span className="hud-sep" aria-hidden="true" />
        <button className="btn" onClick={() => scene.current?.view('iso')} title="Isometric (I)">
          Iso
        </button>
        <button className="btn" onClick={() => scene.current?.view('top')} title="Top (T)">
          Top
        </button>
        <button className="btn" onClick={() => scene.current?.view('side')} title="Side (S)">
          Side
        </button>
        <button className="btn" onClick={() => scene.current?.view('front')} title="Front (⇧F)">
          Front
        </button>
        <span className="hud-sep" aria-hidden="true" />
        <button className="btn" onClick={() => scene.current?.fit()} title="Fit to view (F)" data-testid="fit">
          Fit
        </button>
      </div>
      <div className="hud bl mono">
        {parsed.warnings.length > 0 && <div className="banner warn">geometry warnings: {parsed.warnings.join('; ')}</div>}
        <span>structural frame: x aft · y starboard · z up · m</span>
        {parsed.comps && (
          <span>
            {parsed.comps.length} components · {tris} triangles
          </span>
        )}
        {selected && <span>selected: {selected}</span>}
      </div>
    </div>
  );
}
