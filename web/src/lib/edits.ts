import type { Leaf } from './model';

/** Append the display unit to a bare number when the display unit is not SI. */
export function withDisplayUnit(text: string, display: string, si: string): string {
  const t = text.trim();
  if (display === si || display === '1') return t;
  return /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(t) ? `${t} ${display}` : t;
}

/** Convert a staged text to an Edit value: numbers as unit text (service parses), others typed. */
export function editValue(leaf: Leaf, text: string): unknown {
  if (leaf.kind === 'number') {
    const t = text.trim();
    return /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(t) ? Number(t) : t;
  }
  if (leaf.kind === 'boolean') return text.trim() === 'true';
  return text;
}

