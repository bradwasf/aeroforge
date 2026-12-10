/**
 * Subsequence fuzzy match for the command palette. Returns null when `query` is not a
 * subsequence of `text` (case-insensitive); otherwise a score (higher is better) and the matched
 * character indices. Consecutive matches and word-start matches score higher.
 */
export interface FuzzyHit {
  score: number;
  indices: number[];
}

export function fuzzy(query: string, text: string): FuzzyHit | null {
  const q = query.trim().toLowerCase();
  if (q === '') return { score: 0, indices: [] };
  const t = text.toLowerCase();
  const indices: number[] = [];
  let score = 0;
  let ti = 0;
  let prev = -2;
  for (const ch of q) {
    if (ch === ' ') continue;
    const at = t.indexOf(ch, ti);
    if (at < 0) return null;
    indices.push(at);
    const wordStart = at === 0 || /[\s\-_./:>]/.test(t[at - 1] ?? '');
    score += 1 + (at === prev + 1 ? 3 : 0) + (wordStart ? 2 : 0);
    prev = at;
    ti = at + 1;
  }
  score -= text.length * 0.01; // prefer shorter titles on ties
  return { score, indices };
}

export function rank<T>(items: readonly T[], query: string, text: (t: T) => string): { item: T; hit: FuzzyHit }[] {
  const out: { item: T; hit: FuzzyHit }[] = [];
  for (const item of items) {
    const hit = fuzzy(query, text(item));
    if (hit) out.push({ item, hit });
  }
  if (query.trim() !== '') out.sort((a, b) => b.hit.score - a.hit.score);
  return out;
}
