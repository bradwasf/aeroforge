/**
 * Theme preference (light / dark / system), resolved to [data-theme] on <html>. The service keeps
 * it (Settings → Appearance, synced by state/uiprefs.ts); `localStorage` caches it for the first
 * paint.
 */
import { createStore } from './store';

export type ThemePref = 'light' | 'dark' | 'system';

function initial(): ThemePref {
  try {
    const v = localStorage.getItem('aeroforge.theme');
    if (v === 'light' || v === 'dark' || v === 'system') return v;
  } catch {
    /* ignore */
  }
  return 'system';
}

export const themeStore = createStore<ThemePref>(initial());

const media = typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)') : null;

export function resolvedTheme(p: ThemePref = themeStore.get()): 'light' | 'dark' {
  if (p === 'system') return media?.matches ? 'dark' : 'light';
  return p;
}

function apply() {
  document.documentElement.dataset.theme = resolvedTheme();
}

export function installTheme(): void {
  apply();
  themeStore.subscribe(() => {
    try {
      localStorage.setItem('aeroforge.theme', themeStore.get());
    } catch {
      /* ignore */
    }
    apply();
  });
  media?.addEventListener('change', apply);
}

export function cycleTheme(): void {
  themeStore.set((t) => (t === 'system' ? (resolvedTheme('system') === 'dark' ? 'light' : 'dark') : t === 'dark' ? 'light' : 'dark'));
}
