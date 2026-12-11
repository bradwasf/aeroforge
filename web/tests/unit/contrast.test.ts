/**
 * Text-colour contrast of the design tokens (verify/web D7). WCAG 2.2 SC 1.4.3 requires ≥ 4.5:1
 * for normal text; UI text is 10.5–14 px, so the large-text 3:1 exception never applies.
 * Relative luminance and contrast ratio: WCAG 2.2, "relative luminance" / "contrast ratio"
 * definitions (sRGB linearisation with the 0.04045 threshold). Tolerance: none (≥ 4.5 exactly).
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const css = readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../src/styles/tokens.css'), 'utf8');
function tokens(selector: string): Record<string, string> {
  const i = css.indexOf(selector);
  if (i < 0) throw new Error(`${selector} not found`);
  const body = css.slice(i, css.indexOf('}', i));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})\b/g)].map((m) => [m[1]!, m[2]!]));
}
const lum = (hex: string) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
};
const ratio = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};

const THEMES = { light: tokens(":root[data-theme='light']"), dark: tokens(":root[data-theme='dark'] {") };
const TEXT = (t: Record<string, string>) => Object.keys(t).filter((k) => /^(fg-\d|muted|ok|warn|err|st-|pv-)/.test(k));

describe('token contrast (WCAG 1.4.3)', () => {
  it('sanity: white on black is 21:1, and the WCAG example #767676 on white is just above 4.5', () => {
    expect(ratio('#000000', '#ffffff')).toBeCloseTo(21, 10);
    expect(ratio('#767676', '#ffffff')).toBeGreaterThan(4.5);
    expect(ratio('#777777', '#ffffff')).toBeLessThan(4.5);
  });
  for (const [name, t] of Object.entries(THEMES)) {
    it(`${name}: every text token ≥ 4.5:1 on bg-0, bg-1 and bg-2`, () => {
      const fails = TEXT(t).flatMap((fg) => ['bg-0', 'bg-1', 'bg-2'].filter((bg) => ratio(t[fg]!, t[bg]!) < 4.5).map((bg) => `${fg}/${bg}`));
      expect(TEXT(t).length).toBeGreaterThan(15);
      expect(fails).toEqual([]);
    });
    it(`${name}: faint, stale and unavailable text ≥ 4.5:1 on hover rows (bg-3)`, () => {
      for (const fg of ['fg-2', 'fg-3', 'st-stale', 'st-unavailable']) expect(ratio(t[fg]!, t['bg-3']!), fg).toBeGreaterThanOrEqual(4.5);
    });
  }
});
