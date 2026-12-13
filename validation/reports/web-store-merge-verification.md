# PR #28 (feat/web) — project store reconciliation with main: independent verification

Verifier branch `verify/web-store`, based on feat/web `e02e7e7`. Scope: only how the merge
reconciled `python/aeroforge/project/{store,fsutil}.py` with main's #18 write-ahead store.
Stop rule (the project's internal merge-stall policy, not in the repository): block only for (a) silent wrong/lost data or a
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

New tests: `tests/verify_web_store_merge.py` (67 cases) with its fresh-process child
`tests/_verify_web_store_child.py`. Every writer and reader is a separate Python process.
Crashes are real `SIGKILL`s after the n-th store file op of a commit. A commit on a
consistent log is 8 ops: `revision_created` announce, append, head move; the revision file;
`head_moved` announce, append, `project.json` (the effect), head move. A torn append writes half
the line, fsyncs it, then dies.

| # | Verdict | Evidence |
|---|---|---|
| E1 | **holds** | C3 live races. One writer process and 3 reader processes each take a fresh `Project` per read. 60 commits with no crash gave 3 985 lock-free snapshots (72 declined), each a prefix of the final log and never older than the reader's previous state, locked or not. Six seeded runs SIGKILLed the writer mid-commit at op 90/114/139/141/183/237, with 4 476–5 325 lock-free snapshots each, plus one torn-append run. All 7 have 0 violations and 0 errors. |
| E2 | **holds** | C1 covers 10 crash states (kill after each op, plus torn at both appends). The lock-free read declined exactly the states with an appended-but-unmoved line or a torn tail (ops 2, 6, 7 and both torn cases). Where it answered (ops 1, 3, 4, 5, 8), it gave the committed state: never past the line that `log.head`'s first token names. C2 covers 22 straddle cases: the reader's `log.jsonl` read, or its `log.head` read, followed by a whole or crashed commit in another process before the rest of the read. It declined every case where the later reads saw a newer head, `project.json` or revision file. Otherwise it returned exactly the pre-commit state. |
| E3 | **holds** | In C1/C2/C3/C4, every returned snapshot is a prefix of the log after the final `open` + `recover_log()`. C4 also SIGKILLs the *recovering* process at each of its first 4 ops after 3 kinds of crash (a read during recovery): 12 cases, no rollback. |
| E4 | **holds** | After every C1/C2/C4 crash state, `Project.open` (lock-free `_recovery_pending`) followed by `recover_log()` returns `[]`, and `log.head` ends on the last line. The only extra token is the stale announcement of a line that was never appended, which main ignores by design. |
| E5 | **holds** | The 45 test files and 22 helpers of main's #18 store, crash, recovery and model suites (`tests/*project*`, `*store*`, `*crash*`, `*recover*`, `verify_model_*`, `*recheck2*`, graph) are byte-identical to `origin/main` (`git diff origin/main HEAD` is empty for all 67). They pass against this branch's store: **1315 passed, 1 skipped, 8 xfailed, EXIT=0** (the xfails are main's own markers). `git diff origin/main...HEAD -- tests/verify_*` touches no #18 store test. |
| E6 | **holds** | All marked edits were read against pre-merge feat/web (`4ee03fa^1` = `7d13717`) in 13 files. Each change follows from a #18 rule (announce-before-append, project id in every line, `log_recovered` replacing quarantine/`log_head_recovered`, `RECOVERY_HINT`, a missing `log.head` is damage, m3 refusal, no undo). Several are *stronger* than before: for example, the g2 oracle now also checks `log_integrity()` for the "none" and "damage" cases, and g3 narrows `OSError` to `LogIntegrityError` with the message. One loss of coverage (not of an assertion), F2 below. |
| E7 | **holds** | C6: RW12 (a NaN line is reported, files unchanged); RW14 (a symlinked log is never followed or written); RW15 (no cross-process lock: an open with a pending leftover writes nothing, and a write is refused `ProjectWriteError`); RW26 (an escape-laden hand-edited head is never echoed); RW27/RW41 (a truncated revision gives `RevisionUnreadableError`; a revision that hashes but does not validate never becomes head); RW38 (a directory fsync that fails after the rename is logged, and the commit is committed and recoverable). Lock order: only `agent_edit_graph` and `set_graph_definition` take the service's `_graph_lock`, both inside `p._lock()`. Under it only the same project's (re-entrant) lock is taken again, through `_open`. `mark_agent_applied` takes only the project lock. No path takes graph then project: **no deadlock**. |
| E8 | see §3 | |

### Reasoning on cases the tests cannot reach
- **Rename semantics (POSIX, tested):** a reader opens and reads each file whole, and `atomic_write` is `os.replace`, so each read sees the old or the new file. `_scan_log` reads `log.jsonl` *before* `log.head`. The store moves `log.head` to a line only after the line is appended and its effect is done. So a head that names a line the snapshot does not hold raises, and the read falls to the locked path. A head that announces a line the snapshot holds is a pending action, and also goes to the locked path. Recovery never removes a complete line that `log.head` adopted. It only rolls announced lines forward, or cuts an unparsable unterminated tail, which a lock-free read always declines. So no returned state can be rolled back.
- **Reseal in progress:** reseal announces `log_resealed` while keeping the old first token, and `_adoptable` never adopts `log_resealed`. A lock-free read in that window raises and goes to the locked path, which waits for the reseal.
- **Windows (not testable here; no runner):** see F1. A lock-free reader holding `log.head` or `log.jsonl` open can make a concurrent `os.replace` fail with a sharing violation. That is an availability cost, never wrong data.

## 3. Gate

Full gate run once at `e02e7e7` plus this branch's two new test files, using `bash scripts/check.sh` (under the host's shared CPU-job limit): pytest **9569 passed, 59 skipped, 55 xfailed, 8 warnings in 4333.76s**, then `All checks passed.` and `EXIT=0`. There were no failures; the #58 flake did not occur. The pytest count includes the 67 new cases.

## 4. Verdict

**MERGE-READY.** No blocking item: no wrong, lost or rolled-back read (a); no #18 regression (b); no deadlock (c); no weakened test hiding one of these (d); the gate is in §3 (e).

## 5. Follow-ups (non-blocking)

- **F1 (Windows, availability):** RW19's lock-free reads hold `log.head`/`log.jsonl` open without the lock. On Windows, `os.replace` over a file another process has open (CRT `open` grants no `FILE_SHARE_DELETE`) fails with `PermissionError`. A writer can then fail at its announce (typed `LogWriteError`, "nothing was changed"), or at its final head move. A failed head move is logged; the next read recovers it with a `log_recovered` record. No data is lost, but writes can sporadically answer 409 under read load. Main avoided this because its reads took the lock. Fix: retry `os.replace` briefly on `PermissionError` in `atomic_write` (Windows only), or open read handles with `FILE_SHARE_DELETE`. Test it on the Windows VM when the Windows tests are due.
- **F2 (coverage):** `verify_web_r5_store::test_f4_invalid_last_records_are_never_advanced_over` now passes only because its lines are unannounced. The content checks it was written for no longer run. C7 (info) shows that main adopts an *announced* non-canonical line: a duplicate key, spaces, a trailing space, a non-string `ts`/`event`, a lone surrogate, or CRLF. NaN is refused, thanks to the RW12 port. This is main's #18 `_adoptable` behaviour, unchanged by the merge. A crash cannot produce such a line; only someone who can write `log.head` can. Suggested fix: in recovery, adopt a pending line only if it is byte-equal to `canonical_json` of its parse, then turn C7 into an assertion.
- **F3 (behaviour change, documented):** a commit into a `revisions/` directory the store can write but not read (mode 0300) is now refused (typed, before any write) by main's m3 listing. Before the merge, web made it. This is availability only, and the PR body lists it.
- **F4 (main's design, unchanged):** torn tails are now cut, with their size and SHA-256 recorded, and no longer kept in `log.torn-*`, so the torn bytes are gone. This is #18's verified design and intended.
