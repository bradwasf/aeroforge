import { describe, expect, it } from 'vitest';
import { formatCombo, matches, parseCombo, type KeyLike } from '../../src/lib/keys';
import { fuzzy, rank } from '../../src/lib/fuzzy';

const ev = (key: string, m: Partial<KeyLike> = {}): KeyLike => ({
  key,
  metaKey: false,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  ...m,
});

describe('shortcuts', () => {
  it('maps Mod to Meta on mac and Ctrl elsewhere', () => {
    const c = parseCombo('Mod+K');
    expect(matches(ev('k', { metaKey: true }), c, true)).toBe(true);
    expect(matches(ev('k', { ctrlKey: true }), c, true)).toBe(false);
    expect(matches(ev('k', { ctrlKey: true }), c, false)).toBe(true);
    expect(matches(ev('k'), c, false)).toBe(false);
  });
  it('requires exact modifiers', () => {
    const c = parseCombo('Mod+Shift+P');
    expect(matches(ev('P', { metaKey: true, shiftKey: true }), c, true)).toBe(true);
    expect(matches(ev('p', { metaKey: true }), c, true)).toBe(false);
    expect(matches(ev('k', { metaKey: true, shiftKey: true }), parseCombo('Mod+K'), true)).toBe(false);
  });
  it('matches digits by code', () => {
    expect(matches(ev('!', { code: 'Digit1', altKey: true }), parseCombo('Alt+1'), true)).toBe(true);
  });
  it('formats for display', () => {
    expect(formatCombo('Mod+Shift+P', true)).toBe('⇧⌘P');
    expect(formatCombo('Mod+Enter', false)).toBe('Ctrl+↵');
  });
});

describe('fuzzy', () => {
  it('matches subsequences and rejects non-matches', () => {
    expect(fuzzy('rsa', 'Run selected analyses')).not.toBeNull();
    expect(fuzzy('xyz', 'Run all')).toBeNull();
  });
  it('ranks consecutive / word-start matches first', () => {
    const r = rank(['Toggle theme', 'Run all analyses', 'Revision compare'], 'run', (s) => s);
    expect(r[0]?.item).toBe('Run all analyses');
  });
  it('keeps order for empty query', () => {
    expect(rank(['b', 'a'], '', (s) => s).map((x) => x.item)).toEqual(['b', 'a']);
  });
});
