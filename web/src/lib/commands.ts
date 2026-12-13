/**
 * Command registry: every user action reachable from the palette, and optionally a global
 * shortcut. Components register commands while mounted (useCommands) so the palette only lists
 * actions that make sense for the current state; `enabled` returning a string disables the
 * command and shows the reason.
 */
import { useEffect } from 'react';
import { createStore } from './store';
import { IS_MAC, isTextTarget, matches, parseCombo, type KeyLike } from './keys';

export interface Command {
  id: string;
  title: string;
  group: string;
  shortcut?: string;
  /** Allow the shortcut to fire while typing in an input (only for Mod-combos). */
  global?: boolean;
  /** true / undefined → enabled; string → disabled with this reason. */
  enabled?: () => true | string;
  run: () => void | Promise<void>;
}

export const commandStore = createStore<ReadonlyMap<string, Command>>(new Map());

export function registerCommands(cmds: Command[]): () => void {
  commandStore.set((m) => {
    const next = new Map(m);
    for (const c of cmds) next.set(c.id, c);
    return next;
  });
  return () =>
    commandStore.set((m) => {
      const next = new Map(m);
      for (const c of cmds) if (next.get(c.id) === c) next.delete(c.id);
      return next;
    });
}

/** Register commands for the lifetime of a component. `deps` re-register on change. */
export function useCommands(factory: () => Command[], deps: unknown[]): void {
  // Commands should read live state through stores (`store.get()`) inside `run`/`enabled`;
  // `deps` only needs to list values that change *which* commands exist.
  useEffect(() => registerCommands(factory()), deps); // eslint-disable-line react-hooks/exhaustive-deps
}

export function runCommand(id: string): boolean {
  const c = commandStore.get().get(id);
  if (!c) return false;
  if (c.enabled && c.enabled() !== true) return false;
  void Promise.resolve(c.run()).catch((e: unknown) => console.error(`command ${id} failed`, e));
  return true;
}

/** The registered command whose shortcut `e` is, if any (whatever the focus). */
export function commandForShortcut(e: KeyLike): Command | null {
  for (const c of commandStore.get().values()) {
    if (c.shortcut && matches(e, parseCombo(c.shortcut), IS_MAC)) return c;
  }
  return null;
}

/** Global keydown dispatcher; install once at the app root. */
export function installShortcutHandler(): () => void {
  const handler = (e: KeyboardEvent) => {
    if (e.defaultPrevented) return;
    const typing = isTextTarget(e.target);
    for (const c of commandStore.get().values()) {
      if (!c.shortcut) continue;
      const combo = parseCombo(c.shortcut);
      if (typing && !(c.global && (combo.mod || combo.ctrl || combo.alt))) continue;
      if (!matches(e, combo, IS_MAC)) continue;
      e.preventDefault();
      runCommand(c.id);
      return;
    }
  };
  window.addEventListener('keydown', handler);
  return () => window.removeEventListener('keydown', handler);
}
