# Contributing to AeroForge

Thank you for helping. AeroForge is engineering software: a wrong number is worse than a
missing feature. These rules keep its results honest.

## Licence and sign-off (DCO)

AeroForge is licensed under **GPL-3.0-or-later** ([LICENSE](LICENSE)). Contributions are
**inbound = outbound**: you license your contribution under the same licence the project
distributes the files it changes under, and nothing more. There is **no contributor licence
agreement (CLA)**: you keep your copyright, and no one receives rights beyond the licence.

- code and documentation (`docs/`, the project's `*.md` files): GPL-3.0-or-later;
- benchmark case data (`validation/benchmarks/`): GPL-3.0-or-later for the compilation. The
  measured values must come from public primary sources whose licence evidence the case records
  (U.S. Government works so far);
- examples (`examples/`): CC0-1.0 ([examples/LICENSE](examples/LICENSE)), so users can copy them
  freely.

[`licenses/data-and-models.md`](licenses/data-and-models.md) records the licence of each kind of
non-code material.

Every commit contributed by someone other than the maintainer must carry a `Signed-off-by:` line
certifying the [Developer Certificate of Origin 1.1](https://developercertificate.org) (DCO): that
you wrote the change, or otherwise have the right to submit it under the licence above. A sign-off
is a personal legal statement, so only the person who certifies it may add it: nobody adds one
on someone else's behalf, and that includes tools and AI agents. The maintainer's own commits
need none: the maintainer owns what they write, and the commit records its authorship. Commits
already in the project's history are not signed off retroactively. Sign off with
`git commit -s`, which adds `Signed-off-by: Your Name <your.address>` from your git `user.name`
and `user.email` (any address you are willing to publish in the history, such as GitHub's
`noreply` address). To sign off commits you already made: `git rebase --signoff origin/main`,
then force-push your branch. The sign-off is checked by the maintainers when they review a pull
request, not by an automated check; a pull request with unsigned commits is not merged until
they are signed off.

Code ported from another project (translated, not linked) must keep that project's attribution:
add an attribution header to the file, list it in `licenses/ported-sources.toml` and run
`uv run python scripts/generate_notices.py`. The project's licence must be compatible with
GPL-3.0-or-later.

## Local quality gate (no hosted CI)

There is no hosted CI, by design: all checks run on your machine. Before opening a pull request,
run the full gate from the repository root and make sure it ends with `All checks passed.`:

```sh
scripts/check.sh                  # full authoritative gate (prints "All checks passed.")
scripts/check.sh --fast           # non-release fast subset (skips slow tests, audits, notices)
scripts/check.sh --changed [BASE] # non-release change-scoped checks relative to BASE (default: main)
```

It runs `cargo fmt`/`clippy`/`test` for the Rust workspace and the desktop shell, the Python
tests, `ruff`, the web UI's lint, tests and build (including type checking), licence and advisory
checks (cargo-deny, pip-audit) and the third-party notices check. Independent lanes run in parallel
under a bounded CPU budget (`scripts/check_gate.py`), with per-step logs and a timing summary under
`.tools/check/`. Only the full gate prints `All checks passed.`; `--fast` and `--changed` finish
with explicit `(non-release)` lines and are refused by `scripts/release/release_tools.py gate-log`.
Prerequisites are listed in the README ("Install from source"). Say in the pull request which
platform you ran it on.

### Parallel gate and pytest

The gate coordinates concurrent lanes (`scripts/check_gate.py`) and runs pytest in parallel with
[pytest-xdist](https://pytest-xdist.readthedocs.io/):

- `AEROFORGE_CHECK_JOBS` caps the gate's scheduler admission budget across concurrent lanes
  (default `min(16, max(4, ncpu - 2))`; note that test-owned solver subprocesses may still
  exercise their own explicit parallelism).
- `AEROFORGE_PYTEST_WORKERS` overrides the pytest worker count (default `min(12, max(1, 3*budget//4))`);
  `AEROFORGE_PYTEST_WORKERS=0` restores the single-process run.
- Each normal test file runs as one `xdist_group` (`--dist loadgroup --no-loadscope-reorder`), so a
  file's tests keep their order and share module-level state exactly as in a serial run; a small
  audited allowlist of stateless heavy parametrized files (`ITEM_SPLIT_FILES` in
  `scripts/_gate_pytest_plugin.py`) fans out per item so multi-minute wings/cases do not serialize
  on one worker. Work units are ordered longest-first from seed hints (`scripts/_gate_duration_hints.json`)
  and local durations in `.tools/check/durations.json`.
- Tests marked `serial` observe the whole checkout or every process on the machine (for example
  `git status` of the repository, or every reaper process). The parallel phase discovers their
  exact node IDs and files across all workers (requiring agreement) and runs only those files alone
  at the final barrier (`pytest -p no:xdist -m serial`), after all other lanes have stopped. Use the
  marker only for that reason, and say why in a comment on the test.
- Live-server tests take their ports from `tests/_worker_ports.py`: every pytest process (each
  worker, and the run of any other checkout that has this helper) claims its own *port block*, a
  disjoint copy of every fixed port range, held with a file lock while the process runs. New
  live tests use `worker_ports(start, stop)` instead of a bare `range`.
- On a shared host, set `AEROFORGE_CHECK_JOBS` (and optionally `AEROFORGE_PYTEST_WORKERS`) to the
  number of cores the gate may use, or `AEROFORGE_PYTEST_WORKERS=0` for a single-process run.

A test in the default run must pass both alone and alongside the other workers: use `tmp_path`
for files, `monkeypatch` for environment variables and process-global state, and `worker_ports`
for TCP ports; never a fixed path in the repository or the home folder.

## Every formula and dataset is cited

- Every formula, constant, coefficient and dataset used by the code or its tests must be cited
  in [SOURCES.md](SOURCES.md), in its registry format: the reference, what it is used for, and
  what you checked in it. Data also needs licence evidence.
- Reference values in tests come from an analytic derivation (shown in the test or the module
  document), a primary source you actually read, or an independent implementation run in the
  test. If you cannot verify a published number, do not use it.
- Never fabricate formulas, sources, benchmark data, results or performance numbers,
  and never hard-code an output as if it were computed.

## Tolerances are pre-registered

- State each tolerance, and why it is what it is, in the test **before** you run the check.
- Never loosen a tolerance, or skip a test, to make a failing check pass. Investigate: fix the
  code, or record the defect. A known defect is a strict `xfail` that names it, not a skip.

## Documentation and review

A change to a module updates its `docs/modules/<module>.md` (equations with sources,
assumptions, validity domain, limitations). Add tests and independent checks for new behaviour,
and do not claim more in documentation than the code does. Pull requests need an independent
review of the mathematics before merge.

## Conventions

- Units, frames and signs: [docs/conventions.md](docs/conventions.md) (binding).
- Rust: `cargo fmt`, `cargo clippy --all-targets -- -D warnings` clean, no `unsafe`; public items
  document units, frames and validity domain; no panics on user-reachable input.
- Python: 3.12+, `ruff` clean, type hints on public functions, NumPy-style docstrings with units.
- Commits: atomic, imperative subject with a component prefix (`atmos: add …`); the body
  explains why.

## Scope

AeroForge is for engineering analysis, design, simulation and education of air vehicles.
Contributions that add weapon guidance, targeting, interception, fire control, engagement or
weapons-effects functionality are not accepted. Only public, non-proprietary information may be
used. This is the project's contribution policy, not a condition of the licence.

## Conduct and security

Participation is governed by the [Code of Conduct](CODE_OF_CONDUCT.md). Report security
vulnerabilities privately as described in [SECURITY.md](SECURITY.md), never in a public issue.
