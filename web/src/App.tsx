import { useEffect, useSyncExternalStore } from 'react';
import { authStore } from './api/auth';
import { useHealth, useProjects, useRevisions, useSettings } from './api/hooks';
import { startLive } from './api/live';
import { queryCache } from './api/query';
import { RevisionStatus, Tabs } from './components/bits';
import { CommandPalette } from './components/CommandPalette';
import { Settings } from './components/Settings';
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
import { Studies } from './panels/Studies';
import { app, clearConsole, openSettings, patch, selectProject, showBottom, showCenter, showRight, useApp, type BottomTab, type CenterTab, type NarrowPane, type RightTab } from './state/app';
import { canCommit, commitStaged, discardStaged, previewStaged } from './state/edit';
import { activeRun } from './state/events';
import { generateReport } from './state/reports';
import { cancelActive, runNodes } from './state/runs';
import { startUiSync } from './state/uiprefs';
import { Viewport } from './viewport/Viewport';

const CENTER: { id: CenterTab; label: string; hint?: string }[] = [
  { id: 'viewport', label: 'Viewport', hint: '⌥1' },
  { id: 'graph', label: 'Analysis graph', hint: '⌥2' },
  { id: 'plots', label: 'Plots', hint: '⌥3' },
  { id: 'compare', label: 'Compare', hint: '⌥4' },
  { id: 'requirements', label: 'Requirements', hint: '⌥5' },
  { id: 'report', label: 'Report', hint: '⌥6' },
  { id: 'studies', label: 'Studies' },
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
const PANES: { id: NarrowPane; label: string }[] = [
  { id: 'explorer', label: 'Explorer' },
  { id: 'workspace', label: 'Workspace' },
  { id: 'inspector', label: 'Inspector' },
  { id: 'output', label: 'Output' },
];

/**
 * Below this width the three-pane layout cannot fit (explorer 180 px + inspector 260 px minimum
 * leave no centre on a phone), so the regions become tabs that each fill the screen.
 */
export const NARROW_QUERY = '(max-width: 760px)';
function subscribeNarrow(cb: () => void): () => void {
  const m = window.matchMedia(NARROW_QUERY);
  m.addEventListener('change', cb);
  return () => m.removeEventListener('change', cb);
}
const useNarrow = () => useSyncExternalStore(subscribeNarrow, () => window.matchMedia(NARROW_QUERY).matches);

function GearIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true">
      <path
        fill="currentColor"
        fillRule="evenodd"
        d="M15.1 6.82L15.1 9.18L13.24 9.31L12.63 10.78L13.86 12.19L12.19 13.86L10.78 12.63L9.31 13.24L9.18 15.1L6.82 15.1L6.69 13.24L5.22 12.63L3.81 13.86L2.14 12.19L3.37 10.78L2.76 9.31L0.9 9.18L0.9 6.82L2.76 6.69L3.37 5.22L2.14 3.81L3.81 2.14L5.22 3.37L6.69 2.76L6.82 0.9L9.18 0.9L9.31 2.76L10.78 3.37L12.19 2.14L13.86 3.81L12.63 5.22L13.24 6.69Z M8 5.4A2.6 2.6 0 1 0 8 10.6A2.6 2.6 0 1 0 8 5.4Z"
      />
    </svg>
  );
}

function SearchIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="7" cy="7" r="4.75" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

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
                <RevisionStatus status={viewed.status} />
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
        <SearchIcon />
        <span>Search commands</span>
        <span style={{ marginLeft: 'auto' }}>
          <kbd>{formatCombo('Mod+K', IS_MAC)}</kbd>
        </span>
      </button>
      <button className="btn ghost" onClick={cycleTheme} title={`Theme: ${theme} (⇧⌘L)`} aria-label="Toggle theme">
        {theme === 'system' ? 'Auto' : theme === 'dark' ? 'Dark' : 'Light'}
      </button>
      <button className="btn ghost icon" onClick={() => openSettings()} title={`Settings (${formatCombo('Mod+,', IS_MAC)})`} aria-label="Settings" data-testid="open-settings">
        <GearIcon />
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
      <Tabs tabs={CENTER} value={tab} onChange={showCenter} label="Workspace" />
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
        {tab === 'studies' && <Studies />}
      </div>
    </div>
  );
}

function Right() {
  const tab = useApp((s) => s.right);
  return (
    <div className="panel">
      <Tabs tabs={RIGHT} value={tab} onChange={showRight} label="Inspector" />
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
    <div className="panel">
      <Tabs tabs={BOTTOM} value={tab} onChange={showBottom} label="Output" />
      <div className="panel-body" style={{ display: 'flex', flexDirection: 'column' }}>
        {tab === 'console' && <Console />}
        {tab === 'runs' && <Runs />}
      </div>
    </div>
  );
}

const needProject = () => (app.get().project ? true : 'no project');

function GlobalCommands() {
  const projects = useProjects();
  const settings = useSettings();
  useCommands(
    () => [
      { id: 'palette.open', title: 'Command palette', group: 'General', shortcut: 'Mod+K', global: true, run: () => patch({ paletteOpen: true }) },
      { id: 'palette.open2', title: 'Command palette (alt.)', group: 'General', shortcut: 'Mod+Shift+P', global: true, run: () => patch({ paletteOpen: true }) },
      { id: 'theme.toggle', title: 'Toggle light/dark theme', group: 'General', shortcut: 'Mod+Shift+L', global: true, run: cycleTheme },
      { id: 'theme.system', title: 'Follow system theme', group: 'General', run: () => themeStore.set('system') },
      { id: 'settings.open', title: 'Open settings', group: 'Settings', shortcut: 'Mod+,', global: true, run: () => openSettings() },
      { id: 'settings.advanced', title: 'Open advanced settings', group: 'Settings', run: () => openSettings(null, 'advanced') },
      // one per section, so the palette's search finds "AI agent limits", "Custom endpoint", …
      ...(settings.data?.sections ?? []).map((s) => ({ id: `settings.section.${s.id}`, title: s.title, group: 'Settings', run: () => openSettings(s.id, s.level) })),
      { id: 'settings.section.about', title: 'About this installation', group: 'Settings', run: () => openSettings('about') },
      {
        id: 'data.refresh',
        title: 'Refresh all data from the service',
        group: 'General',
        shortcut: 'Mod+Shift+R',
        global: true,
        run: () => {
          for (const k of ['projects', 'project', 'revisions', 'model', 'status', 'results', 'constraints', 'runs', 'reports', 'experiments', 'optimisations', 'mesh', 'health', 'assistant', 'settings'])
            void queryCache.invalidate(k);
        },
      },
      // View switching lives here, not in the target panels: a tab panel is only mounted while
      // shown, so a shortcut it registered itself could never show it (verify/web D12).
      { id: 'view.viewport', title: 'Show 3-D viewport', group: 'View', shortcut: 'Alt+1', run: () => showCenter('viewport') },
      { id: 'view.graph', title: 'Show analysis graph', group: 'View', shortcut: 'Alt+2', run: () => showCenter('graph') },
      { id: 'view.plots', title: 'Show plots', group: 'View', shortcut: 'Alt+3', run: () => showCenter('plots') },
      { id: 'view.compare', title: 'Compare revisions', group: 'View', shortcut: 'Alt+4', run: () => showCenter('compare') },
      { id: 'view.requirements', title: 'Show requirements & compliance', group: 'View', shortcut: 'Alt+5', run: () => showCenter('requirements') },
      { id: 'view.report', title: 'Show report export', group: 'View', shortcut: 'Alt+6', run: () => showCenter('report') },
      { id: 'view.studies', title: 'Show studies (experiments and optimisations)', group: 'View', run: () => showCenter('studies') },
      { id: 'view.parameters', title: 'Show parameters', group: 'View', shortcut: 'Alt+P', run: () => showRight('parameters') },
      { id: 'view.results', title: 'Show results inspector', group: 'View', shortcut: 'Alt+I', run: () => showRight('results') },
      { id: 'view.assistant', title: 'Show assistant', group: 'View', run: () => showRight('assistant') },
      { id: 'view.console', title: 'Show console', group: 'View', shortcut: 'Alt+0', run: () => showBottom('console') },
      { id: 'view.runs', title: 'Show runs', group: 'View', run: () => showBottom('runs') },
      { id: 'console.clear', title: 'Clear console', group: 'Console', shortcut: 'Mod+Shift+K', run: clearConsole },
      // Actions whose state lives in modules (state/edit.ts, state/runs.ts, state/reports.ts),
      // so they work whichever panel is shown; each shows the panel where its outcome appears.
      {
        id: 'edit.commit',
        title: 'Commit staged parameter edits',
        group: 'Edit',
        shortcut: 'Mod+Enter',
        global: true,
        enabled: canCommit,
        run: () => {
          // leaving the focused field stages its text first
          (document.activeElement as HTMLElement | null)?.blur();
          showRight('parameters');
          setTimeout(() => void commitStaged(), 0);
        },
      },
      { id: 'edit.preview', title: 'Preview impact of staged edits', group: 'Edit', enabled: canCommit, run: () => (showRight('parameters'), previewStaged()) },
      { id: 'edit.discard', title: 'Discard staged parameter edits', group: 'Edit', enabled: canCommit, run: discardStaged },
      { id: 'graph.runAll', title: 'Run all analyses', group: 'Analysis', shortcut: 'Mod+Shift+Enter', global: true, enabled: needProject, run: () => runNodes(null) },
      {
        id: 'graph.runSelected',
        title: 'Run selected analysis (and upstream)',
        group: 'Analysis',
        shortcut: 'Mod+R',
        global: true,
        enabled: () => (app.get().selection?.kind === 'node' ? true : 'select an analysis node first'),
        run: () => {
          const s = app.get().selection;
          if (s?.kind === 'node') return runNodes([s.name]);
        },
      },
      {
        id: 'graph.cancel',
        title: 'Cancel running analyses',
        group: 'Analysis',
        shortcut: 'Mod+.',
        global: true,
        enabled: () => (app.get().project && activeRun(app.get().live, app.get().project as string) ? true : 'nothing is running'),
        run: () => (showCenter('graph'), cancelActive()),
      },
      {
        id: 'report.generate',
        title: 'Generate report for viewed revision',
        group: 'Report',
        enabled: needProject,
        run: () => {
          const { project, revision } = app.get();
          showCenter('report');
          if (project) return generateReport(project, revision, null);
        },
      },
      ...(projects.data ?? []).map((p) => ({
        id: `project.open.${p.id}`,
        title: `Open ${p.name ?? p.id}`,
        group: 'Project',
        run: () => selectProject(p.id),
      })),
    ],
    [projects.data, settings.data?.sections],
  );
  return null;
}

/** Phone-width layout: one region at a time, chosen by a tab bar. All regions stay mounted. */
function NarrowMain() {
  const pane = useApp((s) => s.pane);
  const show = (p: NarrowPane) => ({ display: pane === p ? 'flex' : 'none' });
  return (
    <main className="narrow-main" data-layout="narrow">
      <Tabs tabs={PANES} value={pane} onChange={(p) => patch({ pane: p })} label="Region" />
      <div className="narrow-pane" style={show('explorer')}>
        <Explorer />
      </div>
      <div className="narrow-pane" style={show('workspace')}>
        <Center />
      </div>
      <div className="narrow-pane" style={show('inspector')}>
        <Right />
      </div>
      <div className="narrow-pane" style={show('output')}>
        <Bottom />
      </div>
    </main>
  );
}

/**
 * Shown instead of the IDE when the API refuses this tab's credential (or it has none). The
 * workspace is unmounted, so no panel or socket keeps retrying (docs/modules/web.md).
 */
export function SignIn({ reason }: { reason: string | null }) {
  return (
    <main className="signin" data-testid="auth-required" role="alertdialog" aria-labelledby="signin-title" aria-describedby="signin-body">
      <div className="signin-card">
        <h1 id="signin-title">Sign in to the local AeroForge API</h1>
        {reason && <p className="dim">{reason}</p>}
        <p id="signin-body">
          Open the link printed by <code>aeroforge-server</code>, or run <code>aeroforge ui</code> in a terminal. Each link works once, for a few minutes.
        </p>
      </div>
    </main>
  );
}

export function App() {
  const auth = useStore(authStore, (s) => s);
  if (auth.state === 'required') return <SignIn reason={auth.reason} />;
  return <Workspace />;
}

function Workspace() {
  const palette = useApp((s) => s.paletteOpen);
  const narrow = useNarrow();
  useEffect(() => installShortcutHandler(), []);
  useEffect(() => startLive(), []);
  useEffect(() => startUiSync(), []);
  return (
    <div className="app">
      <GlobalCommands />
      <TopBar />
      {narrow ? (
        <NarrowMain />
      ) : (
        <main style={{ minHeight: 0 }} data-layout="wide">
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
      )}
      <StatusBar />
      <Settings />
      {palette && <CommandPalette onClose={() => app.set((s) => ({ ...s, paletteOpen: false }))} />}
    </div>
  );
}
