# PR #28 (feat/web) — project store reconciliation with main: independent verification

Verifier branch `verify/web-store`, based on feat/web `e02e7e7`. Scope: only how the merge
reconciled `python/aeroforge/project/{store,fsutil}.py` with main's #18 write-ahead store.
Stop rule (owner's merge-stall policy): block only for (a) silent wrong/lost data or a
rolled-back read on a realistic sequence, (b) a #18 invariant regression, (c) a deadlock,
(d) a weakened test hiding one of these, (e) a broken gate.

## 1. Expectations (written before testing)

| # | Expectation | Pass | Fail |
|---|---|---|---|
| E1 | A lock-free read (`_consistent_snapshot`, via `verify_log`/`events`/`approval`) returns only a committed state: every adopted line's effect is done, `log.head` is a single token equal to the last line's hash. | Every non-`None` snapshot, taken while a writer runs in another process, is a prefix of the writer's final log and its last line was committed (its `log.head` move had happened) | Any snapshot whose entries are not a prefix of the final log, or that ends in a line whose head move had not happened |
| E2 | A torn/partial tail, an announced-but-unappended line, an appended-but-unmoved head, a staged `log.creating`, or a head/log pair read across a commit all make the lock-free path return `None` (locked recovery decides). | Deterministic states built by the store itself (kill -9 / `os._exit` at each step) all give `None`; the locked path then rolls forward per #18 | Any of them returns a non-`None` snapshot |
| E3 | No rollback: a state a lock-free reader returned is never removed later by recovery (recovery only rolls forward announced lines, cuts only unparsable torn tails). | Per-reader sequence of returned lengths is monotonic and always a prefix of the final post-recovery log, also across a SIGKILLed writer | A returned line later cut, or a reader length decreasing |
| E4 | `Project.open`'s lock-free `_recovery_pending` never skips a needed recovery. | After every crash state, `open` + `recover_log()` returns `[]` (nothing left) | A leftover survives `open` |
| E5 | Main's #18 store/crash/recovery/model tests are unmodified on the branch and pass against the branch's store. | `git diff origin/main HEAD` empty for those files; all pass | Any edit (without marker/reason) or failure |
| E6 | The ~25 `# Main merge (#18 semantics):` test edits keep or strengthen every assertion, changing only what main's semantics require. | Each diff vs pre-merge feat/web (`4ee03fa^1`) maps to a #18 rule | An assertion dropped/weakened that main's semantics do not require |
| E7 | RW12/14/15/26/27/38/41 hold on main's store; AgentApplied write path never takes the graph lock before the project lock. | One targeted check each passes; no graph→project lock path in the code | A ported behaviour missing; a graph→project order (deadlock) |
| E8 | The gate passes. | `scripts/check.sh` EXIT=0 (or only the known #58 flake, passing on re-run) | Any other failure |

## 2. Results

(filled in after testing)
