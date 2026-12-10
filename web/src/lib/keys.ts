/**
 * Keyboard shortcut parsing and matching. Combos are written `Mod+Shift+K`, where `Mod` is ⌘ on
 * macOS and Ctrl elsewhere. Keys are matched on `KeyboardEvent.key` (case-insensitive), with a
 * `KeyboardEvent.code` fallback:
 *  - digits match `Digit<n>` in every combo, so `Alt+1` works with Shift/Option layouts;
 *  - letters match `Key<X>` in combos that include Alt. On macOS, Option+letter changes `key`
 *    (Option+P → "π", Option+I → dead key) while `code` stays `KeyP`/`KeyI`, so `Alt+P`/`Alt+I`
 *    could never match on `key` alone. Without Alt, `key` is used so that single-letter
 *    shortcuts follow the user's keyboard layout (AZERTY, Dvorak) rather than physical position.
 */
export interface KeyLike {
  key: string;
  code?: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
}

export interface Combo {
  mod: boolean;
  shift: boolean;
  alt: boolean;
  ctrl: boolean;
  key: string;
}

export function parseCombo(text: string): Combo {
  const parts = text.split('+').map((p) => p.trim());
  const key = (parts.pop() ?? '').toLowerCase();
  const has = (n: string) => parts.some((p) => p.toLowerCase() === n);
  if (!key) throw new Error(`empty key in combo "${text}"`);
  return { mod: has('mod'), shift: has('shift'), alt: has('alt'), ctrl: has('ctrl'), key };
}

export function matches(e: KeyLike, combo: Combo, isMac: boolean): boolean {
  const modPressed = isMac ? e.metaKey : e.ctrlKey;
  const ctrlWanted = combo.ctrl || (!isMac && combo.mod);
  const metaWanted = isMac && combo.mod;
  if (e.metaKey !== metaWanted) return false;
  if (e.ctrlKey !== ctrlWanted) return false;
  if (combo.mod && !modPressed) return false;
  if (e.altKey !== combo.alt) return false;
  if (e.shiftKey !== combo.shift) return false;
  const k = e.key.toLowerCase();
  if (k === combo.key) return true;
  if (/^[0-9]$/.test(combo.key) && e.code === `Digit${combo.key}`) return true;
  if (combo.alt && /^[a-z]$/.test(combo.key) && e.code === `Key${combo.key.toUpperCase()}`) return true;
  return false;
}

export function formatCombo(text: string, isMac: boolean): string {
  const c = parseCombo(text);
  const out: string[] = [];
  if (c.ctrl) out.push(isMac ? '⌃' : 'Ctrl');
  if (c.alt) out.push(isMac ? '⌥' : 'Alt');
  if (c.shift) out.push(isMac ? '⇧' : 'Shift');
  if (c.mod) out.push(isMac ? '⌘' : 'Ctrl');
  const names: Record<string, string> = { enter: '↵', escape: 'Esc', arrowup: '↑', arrowdown: '↓', ' ': 'Space', backspace: '⌫' };
  out.push(names[c.key] ?? (c.key.length === 1 ? c.key.toUpperCase() : c.key));
  return out.join(isMac ? '' : '+');
}

export const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/** True if the event target is a text-entry element (single-key shortcuts must not fire there). */
export function isTextTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  if (t.isContentEditable) return true;
  const tag = t.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const type = (t as HTMLInputElement).type;
    return !['checkbox', 'radio', 'button', 'submit', 'range'].includes(type);
  }
  return false;
}
