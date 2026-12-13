/**
 * UI preferences (theme and display units) kept by the service, in the `ui` section of the
 * settings, so every window and every origin (the dev server, the served UI, the desktop app)
 * shows the same ones.
 *
 * `localStorage` stays a cache for the first paint: `themeStore` and `app.displayUnits` load
 * from it at start-up and keep writing it. When the settings arrive, the service's values win;
 * the first time an origin syncs while the service still has the defaults, this origin's own
 * preferences are copied up once instead (`decideUiSync`); the origin counts as synced only
 * once that copy-up was accepted, so a failed one is tried again. Units the menus do not offer
 * are left out (`normalizeUnits`). A local change (theme button,
 * shortcut, a unit picker anywhere, Settings → Appearance) is sent to the service shortly after;
 * a `settings.updated` event from another window refetches the settings and applies them here.
 */
import { api } from '../api/client';
import { queryCache } from '../api/query';
import { createStore } from '../lib/store';
import { decideUiSync, normalizeUnits, same, uiChanges, uiPrefsOf, type SettingsDoc, type UiPrefs } from '../lib/settings';
import { themeStore } from '../lib/theme';
import { app, log } from './app';

const SYNCED_KEY = 'aeroforge.ui.synced';
const PUSH_DELAY_MS = 300;

/** The last sync problem (shown in Settings → Appearance), or null. */
export const uiSyncStore = createStore<{ error: string | null }>({ error: null });

function local(): UiPrefs {
  return { theme: themeStore.get(), units: normalizeUnits(app.get().displayUnits) };
}

function firstRun(): boolean {
  try {
    return localStorage.getItem(SYNCED_KEY) !== '1';
  } catch {
    return false;
  }
}
function markSynced(): void {
  try {
    localStorage.setItem(SYNCED_KEY, '1');
  } catch {
    /* ignore */
  }
}

export interface UiSyncDeps {
  getSettings: () => Promise<SettingsDoc>;
  putSettings: typeof api.putSettings;
}

/** Start syncing; returns the stop function. One sync at a time (App mounts it once). */
export function startUiSync(deps: UiSyncDeps = { getSettings: api.getSettings, putSettings: api.putSettings }): () => void {
  /** the service's preferences as last seen (null until the settings arrive, or while invalid) */
  let server: UiPrefs | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let stopped = false;

  const apply = (p: UiPrefs) => {
    if (themeStore.get() !== p.theme) themeStore.set(p.theme);
    if (!same(normalizeUnits(app.get().displayUnits), normalizeUnits(p.units))) app.set((s) => ({ ...s, displayUnits: { ...p.units } }));
  };

  const push = async () => {
    timer = null;
    if (stopped || !server) return;
    const changes = uiChanges(server, local());
    if (!Object.keys(changes).length) return;
    try {
      const doc = await deps.putSettings({ changes });
      markSynced(); // only now: a failed copy-up is tried again with the next settings
      uiSyncStore.set({ error: null });
      queryCache.set('settings', doc);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      uiSyncStore.set({ error: msg });
      log('warn', 'settings', `display preferences not saved: ${msg}`);
    }
  };
  const schedule = () => {
    if (stopped) return;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void push(), PUSH_DELAY_MS);
  };

  const onDoc = () => {
    const st = queryCache.get<SettingsDoc>('settings');
    if (st.status !== 'success' || !st.data) return;
    const prefs = uiPrefsOf(st.data);
    if (!prefs) {
      server = null; // an invalid `ui` section: keep the cache; Settings offers the repair
      return;
    }
    const d = decideUiSync(firstRun(), prefs, local());
    server = prefs;
    if (d.action === 'push') {
      schedule(); // the one-time copy-up of this origin's preferences; marked synced once sent
      return;
    }
    markSynced();
    if (timer) return; // a local change is waiting to be sent: it wins
    apply(d.prefs);
  };

  const onLocal = () => {
    if (!server) return;
    if (Object.keys(uiChanges(server, local())).length) schedule();
  };

  let units = app.get().displayUnits;
  const unsubs = [
    queryCache.subscribe('settings', onDoc),
    themeStore.subscribe(onLocal),
    app.subscribe(() => {
      const u = app.get().displayUnits;
      if (u === units) return;
      units = u;
      onLocal();
    }),
  ];
  onDoc(); // already loaded by another subscriber
  void queryCache.fetch('settings', deps.getSettings);
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    for (const u of unsubs) u();
  };
}
