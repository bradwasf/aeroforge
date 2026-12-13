/**
 * Run budget refusal (pre-run memory budget, 409 `over_budget`): parsing of the refusal, and the rule
 * that only the graph view's explicit human confirmation can send `override_budget`.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { ApiError } from '../../src/api/client';
import { budgetRefusal } from '../../src/state/runs';

const srcDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../src');
const files = (d: string): string[] => readdirSync(d).flatMap((f) => (statSync(path.join(d, f)).isDirectory() ? files(path.join(d, f)) : [path.join(d, f)]));
const app = files(srcDir).filter((f) => /\.tsx?$/.test(f) && !/\.test\.ts$/.test(f) && !f.endsWith('schema.gen.ts'));
const rel = (f: string) => path.relative(srcDir, f);

describe('budget refusal', () => {
  const totals = { budget_status: 'exceeds', nodes_to_run: 3, max_workers: 2, nodes_without_estimate: [] };
  const body = { error: { code: 'over_budget', message: 'the estimated peak memory exceeds the memory budget', details: { estimate: { revision: 'r', nodes: [], totals } } } };
  it('recognises 409 over_budget and keeps the service estimate', () => {
    const r = budgetRefusal(new ApiError(409, body.error.message, body), 'p', null, ['a']);
    expect(r).toEqual({ project: 'p', revision: null, targets: ['a'], message: body.error.message, totals });
  });
  it('other errors are not refusals', () => {
    expect(budgetRefusal(new ApiError(409, 'conflict', { error: { code: 'conflict', message: 'x' } }), 'p', null, null)).toBeNull();
    expect(budgetRefusal(new ApiError(503, 'x', body), 'p', null, null)).toBeNull();
    expect(budgetRefusal(new Error('x'), 'p', null, null)).toBeNull();
  });
  it('override_budget is sent only by overrideBudgetAndRun, called only from the graph view', () => {
    expect(app.filter((f) => /override_budget:\s*(true|overrideBudget)/.test(readFileSync(f, 'utf8'))).map(rel)).toEqual(['state/runs.ts']);
    expect(app.filter((f) => /overrideBudgetAndRun\(/.test(readFileSync(f, 'utf8'))).map(rel).sort()).toEqual(['panels/GraphView.tsx', 'state/runs.ts']);
    const assistant = readFileSync(path.join(srcDir, 'panels/Assistant.tsx'), 'utf8');
    expect(assistant).not.toMatch(/state\/runs|overrideBudget|override_budget/);
  });
});
