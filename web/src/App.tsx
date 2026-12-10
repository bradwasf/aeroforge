import { useEffect } from 'react';
import { useHealth, useProjects, useRevisions } from './api/hooks';
import { startLive } from './api/live';
import { queryCache } from './api/query';
import { Tabs } from './components/bits';
import { CommandPalette } from './components/CommandPalette';
import { Split } from './components/Split';
import { installShortcutHandler, useCommands } from './lib/commands';
import { formatCombo, IS_MAC } from './lib/keys';
import { cycleTheme, themeStore } from './lib/theme';
import { useStore } from './lib/store';
import { Assistant } from './panels/Assistant';
import { Compare } from './panels/Compare';
import { Console } from './panels/Console';
import { Explorer } from './panels/Explorer';
import { GraphView } from './panels/GraphView';
import { Parameters } from './panels/Parameters';
import { Plots } from './panels/Plots';
import { Report } from './panels/Report';
import { Requirements } from './panels/Requirements';
import { Results } from './panels/Results';
import { Runs } from './panels/Runs';
import { app, patch, selectProject, useApp, type BottomTab, type CenterTab, type RightTab } from './state/app';
import { activeRun } from './state/events';
import { Viewport } from './viewport/Viewport';

const CENTER: { id: CenterTab; label: string; hint: string }[] = [
  { id: 'viewport', label: 'Viewport', hint: '⌥1' },
  { id: 'graph', label: 'Analysis graph', hint: '⌥2' },
  { id: 'plots', label: 'Plots', hint: '⌥3' },
  { id: 'compare', label: 'Compare', hint: '⌥4' },
  { id: 'requirements', label: 'Requirements', hint: '⌥5' },
  { id: 'report', label: 'Report', hint: '⌥6' },
];
const RIGHT: { id: RightTab; label: string }[] = [
  { id: 'parameters', label: 'Parameters' },
  { id: 'results', label: 'Results' },
  { id: 'assistant', label: 'Assistant' },
];
const BOTTOM: { id: BottomTab; label: string }[] = [
  { id: 'console', label: 'Console' },
  { id: 'runs', label: 'Runs' },
];

function Logo() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M1 9l14-6-5 11-2-4z" fill="currentColor" />
    </svg>
  );
}

function TopBar() {
  const project = useApp((s) => s.project);
  const revision = useApp((s) => s.revision);
  const projects = useProjects();
  const revs = useRevisions(project);
  const theme = useStore(themeStore, (t) => t);
  const name = projects.data?.find((p) => p.id === project)?.name ?? project;
  const viewed = revs.data?.find((r) => (revision ? r.id === revision : r.is_head));
  return (
    <header className="topbar">
      <div className="brand">
        <Logo />
        AeroForge
      </div>
      <nav className="crumbs" aria-label="Location">
        {project ? (
          <>
            <span>{name}</span>
            <span className="sep">/</span>
            <span className="mono" title={viewed?.id}>
              {viewed ? viewed.id.slice(0, 7) : '…'}
            </span>
            {viewed && (
              <>
                {viewed.is_head && <span className="tag solid" style={{ color: 'var(--accent)' }}>HEAD</span>}
                <span className={`tag ${viewed.status === 'approved' ? 'pv-human_approved' : 'faint'}`}>{viewed.status}</span>
                <span className="dim" style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {viewed.message}
                </span>
              </>
            )}
            {revision && (
              <button className="btn ghost" onClick={() => patch({ revision: null })} title="Return to the head revision">
                ← head
              </button>
            )}
          </>
        ) : (
          <span className="dim">no project</span>
        )}
      </nav>
      <div className="spacer" />
      <button className="palette-hint" onClick={() => patch({ paletteOpen: true })} data-testid="open-palette">
        <span>Search commands</span>
        <span style={{ marginLeft: 'auto' }}>
          <kbd>{formatCombo('Mod+K', IS_MAC)}</kbd>
        </span>
      </button>
      <button className="btn ghost" onClick={cycleTheme} title={`Theme: ${theme} (⇧⌘L)`} aria-label="Toggle theme">
        {theme === 'system' ? 'Auto' : theme === 'dark' ? 'Dark' : 'Light'}
      </button>
    </header>
  );
}

function StatusBar() {
  const conn = useApp((s) => s.connection);
  const project = useApp((s) => s.project);
  const run = useApp((s) => (project ? activeRun(s.live, project) : null));
  const health = useHealth();
  const connClass = conn === 'open' ? 'ok-text' : conn === 'connecting' ? 'warn-text' : 'err-text';
  return (
    <footer className="statusbar" data-testid="statusbar">
      <span className={`pill ${connClass}`} data-testid="connection" data-state={conn}>
        <span className="dot" /> events {conn}
      </span>
      {health.data && (
        <span>
          service {health.data.version} · {health.data.node_types} node types · {health.data.solvers} solvers
          {health.data.plugin_problems.length > 0 && <span className="warn-text"> · {health.data.plugin_problems.length} plugin problem(s)</span>}
        </span>
      )}
      {health.error && <span className="err-text">API: {health.error.message}</span>}
      {run && (
        <span className="st-running">
          running {run.done}/{run.total}
        </span>
      )}
      <span className="spacer" />
      <span>SI internally · display units per quantity</span>
    </footer>
  );
}

function Center() {
  const tab = useApp((s) => s.center);
  return (
    <div className="panel">
      <Tabs tabs={CENTER} value={tab} onChange={(t) => patch({ center: t })} label="Workspace" />
      <div className="panel-body" style={{ display: 'flex', flexDirection: 'column' }}>
        {/* The viewport stays mounted (WebGL context is expensive); hidden when another tab is active. */}
        <div style={{ display: tab === 'viewport' ? 'flex' : 'none', flex: 1, minHeight: 0 }}>
          <Viewport />
        </div>
        {tab === 'graph' && <GraphView />}
        {tab === 'plots' && <Plots />}
        {tab === 'compare' && <Compare />}
        {tab === 'requirements' && <Requirements />}
        {tab === 'report' && <Report />}
      </div>
    </div>
  );
}

function Right() {
  const tab = useApp((s) => s.right);
  return (
    <div className="panel" style={{ borderLeft: '1px solid var(--line)' }}>
      <Tabs tabs={RIGHT} value={tab} onChange={(t) => patch({ right: t })} label="Inspector" />
      <div className="panel-body" style={{ display: 'flex', flexDirection: 'column' }}>
        {tab === 'parameters' && <Parameters />}
        {tab === 'results' && <Results />}
        {tab === 'assistant' && <Assistant />}
      </div>
    </div>
  );
}

function Bottom() {
  const tab = useApp((s) => s.bottom);
  return (
    <div className="panel" style={{ borderTop: '1px solid var(--line)' }}>
      <Tabs tabs={BOTTOM} value={tab} onChange={(t) => patch({ bottom: t })} label="Output" />
      <div className="panel-body" style={{ display: 'flex', flexDirection: 'column' }}>
        {tab === 'console' && <Console />}
        {tab === 'runs' && <Runs />}
      </div>
    </div>
  );
}

function GlobalCommands() {
  const projects = useProjects();
  useCommands(
    () => [
      { id: 'palette.open', title: 'Command palette', group: 'General', shortcut: 'Mod+K', global: true, run: () => patch({ paletteOpen: true }) },
      { id: 'palette.open2', title: 'Command palette (alt.)', group: 'General', shortcut: 'Mod+Shift+P', global: true, run: () => patch({ paletteOpen: true }) },
      { id: 'theme.toggle', title: 'Toggle light/dark theme', group: 'General', shortcut: 'Mod+Shift+L', global: true, run: cycleTheme },
      { id: 'theme.system', title: 'Follow system theme', group: 'General', run: () => themeStore.set('system') },
      {
        id: 'data.refresh',
        title: 'Refresh all data from the service',
        group: 'General',
        shortcut: 'Mod+Shift+R',
        global: true,
        run: () => {
          for (const k of ['projects', 'project', 'revisions', 'model', 'status', 'results', 'constraints', 'runs', 'reports', 'mesh', 'health', 'assistant'])
            void queryCache.invalidate(k);
        },
      },
      { id: 'view.runs', title: 'Show runs', group: 'View', run: () => patch({ bottom: 'runs' }) },
      { id: 'view.assistant', title: 'Show assistant', group: 'View', run: () => patch({ right: 'assistant' }) },
      ...(projects.data ?? []).map((p) => ({
        id: `project.open.${p.id}`,
        title: `Open ${p.name ?? p.id}`,
        group: 'Project',
        run: () => selectProject(p.id),
      })),
    ],
    [projects.data],
  );
  return null;
}

export function App() {
  const palette = useApp((s) => s.paletteOpen);
  useEffect(() => installShortcutHandler(), []);
  useEffect(() => startLive(), []);
  return (
    <div className="app">
      <GlobalCommands />
      <TopBar />
      <main style={{ minHeight: 0 }}>
        <Split id="left" dir="row" fixed="start" initial={260} min={180} max={560} label="Resize explorer">
          <Explorer />
          <Split id="right" dir="row" fixed="end" initial={380} min={260} max={760} label="Resize inspector">
            <Split id="bottom" dir="col" fixed="end" initial={180} min={60} max={600} label="Resize console">
              <Center />
              <Bottom />
            </Split>
            <Right />
          </Split>
        </Split>
      </main>
      <StatusBar />
      {palette && <CommandPalette onClose={() => app.set((s) => ({ ...s, paletteOpen: false }))} />}
    </div>
  );
}
