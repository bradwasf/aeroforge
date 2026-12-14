/** Global UI state (selection, panes, preferences, live events, console). */
import { createStore, useStore } from '../lib/store';
import { emptyLive, reduceEvent, type LiveState, type ServerEvent } from './events';

export type CenterTab = 'viewport' | 'graph' | 'plots' | 'compare' | 'requirements' | 'report' | 'studies';
export type RightTab = 'parameters' | 'results' | 'assistant';
export type BottomTab = 'console' | 'runs';
/** Which region fills the screen in the narrow (phone) layout; ignored in the wide layout. */
export type NarrowPane = 'explorer' | 'workspace' | 'inspector' | 'output';

export type Selection = { kind: 'component'; path: string } | { kind: 'node'; name: string } | null;

/** The open Settings sheet: which tab and section (null: the first of the tab). */
export interface SettingsView {
  level: 'basic' | 'advanced';
  section: string | null;
}

export interface ConsoleLine {
  seq: number;
  ts: string;
  level: 'info' | 'warn' | 'error';
  source: string;
  text: string;
}

export interface AppState {
  project: string | null;
  /** Revision id being viewed; null = follow the project head. */
  revision: string | null;
  selection: Selection;
  center: CenterTab;
  right: RightTab;
  bottom: BottomTab;
  pane: NarrowPane;
  paletteOpen: boolean;
  /** The Settings sheet, when open. */
  settings: SettingsView | null;
  /** SI unit → preferred display unit (kept by the service in Settings; cached here). */
  displayUnits: Record<string, string>;
  compare: { a: string | null; b: string | null };
  connection: 'connecting' | 'open' | 'closed' | 'unavailable';
  live: LiveState;
  console: ConsoleLine[];
}

const PREFS_KEY = 'aeroforge.prefs';

function loadPrefs(): Partial<AppState> {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return {};
    const p = JSON.parse(raw) as Partial<AppState>;
    return { displayUnits: p.displayUnits ?? {}, project: p.project ?? null, center: p.center, right: p.right };
  } catch {
    return {};
  }
}

export const app = createStore<AppState>({
  project: null,
  revision: null,
  selection: null,
  center: 'viewport',
  right: 'parameters',
  bottom: 'console',
  pane: 'workspace',
  paletteOpen: false,
  settings: null,
  displayUnits: {},
  compare: { a: null, b: null },
  connection: 'connecting',
  live: emptyLive,
  console: [],
  ...Object.fromEntries(Object.entries(loadPrefs()).filter(([, v]) => v !== undefined)),
});

app.subscribe(() => {
  const s = app.get();
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ displayUnits: s.displayUnits, project: s.project, center: s.center, right: s.right }));
  } catch {
    /* ignore */
  }
});

export const useApp = <T,>(sel: (s: AppState) => T): T => useStore(app, sel);

export const patch = (p: Partial<AppState>) => app.set((s) => ({ ...s, ...p }));

const MAX_CONSOLE = 2000;

export function log(level: ConsoleLine['level'], source: string, text: string): void {
  app.set((s) => {
    const line: ConsoleLine = { seq: (s.console.at(-1)?.seq ?? 0) + 1, ts: new Date().toISOString(), level, source, text };
    const c = s.console.length >= MAX_CONSOLE ? s.console.slice(-MAX_CONSOLE + 1) : s.console;
    return { ...s, console: [...c, line] };
  });
}

export function applyServerEvent(e: ServerEvent): void {
  app.set((s) => ({ ...s, live: reduceEvent(s.live, e) }));
}

export function selectProject(id: string | null): void {
  patch({ project: id, revision: null, selection: null, compare: { a: null, b: null } });
}

/** Show a workspace tab (and the workspace itself in the narrow layout). */
export const showCenter = (center: CenterTab) => patch({ center, pane: 'workspace' });
/** Show an inspector tab (and the inspector itself in the narrow layout). */
export const showRight = (right: RightTab) => patch({ right, pane: 'inspector' });
/** Show an output tab (and the output pane itself in the narrow layout). */
export const showBottom = (bottom: BottomTab) => patch({ bottom, pane: 'output' });

export const clearConsole = () => app.set((s) => ({ ...s, console: [] }));

/**
 * Open Settings at a section (its tab follows from the section; Settings.tsx resolves it
 * once the registry is loaded) or at the first section of a tab.
 */
export const openSettings = (section: string | null = null, level: SettingsView['level'] = 'basic') =>
  patch({ settings: { level, section }, paletteOpen: false });
export const closeSettings = () => patch({ settings: null });
