# Contributing to AeroForge

Thank you for helping. AeroForge is engineering software: a wrong number is worse than a
missing feature. These rules keep its results honest.

## Licence and sign-off (DCO)

AeroForge is licensed under **GPL-3.0-or-later** ([LICENSE](LICENSE)). Contributions are accepted
under the licence of the part of the repository they change:

- code and documentation (`docs/`, the project's `*.md` files): GPL-3.0-or-later;
- benchmark case data (`validation/benchmarks/`): GPL-3.0-or-later for the compilation. The
  measured values must come from public primary sources whose licence evidence the case records
  (U.S. Government works so far);
- examples (`examples/`): CC0-1.0 ([examples/LICENSE](examples/LICENSE)), so users can copy them
  freely.

By submitting a contribution you license it under the licence that applies to the files it
changes. [`licenses/data-and-models.md`](licenses/data-and-models.md) records the licence of each
kind of non-code material.

Every commit must carry a `Signed-off-by:` line certifying the
[Developer Certificate of Origin 1.1](https://developercertificate.org/): that you wrote the
change, or otherwise have the right to submit it under the project's licence. `git commit -s`
adds the line from your git `user.name` and `user.email`. Pull requests with unsigned commits
cannot be merged.

Code ported from another project (translated, not linked) must keep that project's attribution:
add an attribution header to the file, list it in `licenses/ported-sources.toml` and run
`uv run python scripts/generate_notices.py`. The project's licence must be compatible with
GPL-3.0-or-later.

## Local quality gate (no hosted CI)

There is no hosted CI, by design: all checks run on your machine. Before opening a pull request,
run the full gate from the repository root and make sure it ends with `All checks passed.`:

```sh
scripts/check.sh          # full gate
scripts/check.sh --fast   # quicker subset while iterating (skips slow tests, licence/SBOM steps, web build)
```

It runs `cargo fmt`/`clippy`/`test` for the Rust workspace and the desktop shell, the Python
tests, `ruff`, the web UI's type check, lint and tests, licence and advisory checks (cargo-deny,
pip-audit) and the third-party notices check. Prerequisites are listed in the README
("Install from source"). Say in the pull request which platform you ran it on.

### Parallel pytest

The gate's pytest step runs in parallel with [pytest-xdist](https://pytest-xdist.readthedocs.io/):

- `AEROFORGE_PYTEST_WORKERS` sets the number of workers (default `4`); `AEROFORGE_PYTEST_WORKERS=0`
  restores the single-process run.
- Each worker runs whole test files (`--dist loadfile`), so a file's tests keep their order and
  share module-level state exactly as in a serial run.
- Tests marked `serial` observe the whole checkout or every process on the machine (for example
  `git status` of the repository, or every reaper process). They run alone, after the parallel
  phase (`pytest -p no:xdist -m serial`). Use the marker only for that reason, and say why in a
  comment on the test.
- Live-server tests take their ports from `tests/_worker_ports.py`: every pytest process (each
  worker, and the run of any other checkout that has this helper) claims its own *port block*, a
  disjoint copy of every fixed port range, held with a file lock while the process runs. New
  live tests use `worker_ports(start, stop)` instead of a bare `range`.
- The gate uses one core per worker. On a shared host, set `AEROFORGE_PYTEST_WORKERS` to the
  number of cores the gate may use, or `AEROFORGE_PYTEST_WORKERS=0` for a single-process run.

A test in the default run must pass both alone and alongside the other workers: use `tmp_path`
for files, `monkeypatch` for environment variables and process-global state, and `worker_ports`
for TCP ports; never a fixed path in the repository or the home folder.

## Every formula and dataset is cited

- Every formula, constant, coefficient and dataset used by the code or its tests must be cited
  in [SOURCES.md](SOURCES.md), in its registry format: the reference, what it is used for, and
  what you verified in it. Data also needs licence evidence.
- Reference values in tests come from an analytic derivation (shown in the test or the module
  document), a primary source you actually read, or an independent implementation run in the
  test. If you cannot verify a published number, do not use it.
- Never fabricate formulas, sources, benchmark data, validation results or performance numbers,
  and never hard-code an output as if it were computed.

## Tolerances are pre-registered

- State each tolerance, and why it is what it is, in the test **before** you run the check.
- Never loosen a tolerance, or skip a test, to make a failing check pass. Investigate: fix the
  code, or record the defect. A known defect is a strict `xfail` that names it, not a skip.

## Status claims

Modules carry one of four status classes, and a claim must never exceed the evidence:

- **experimental**: code exists, with limited or no verification;
- **implemented**: unit tests pass; behaviour checked on basic cases;
- **numerically verified**: analytic solutions, convergence, invariants and edge cases checked
  with stated tolerances, and reviewed by someone other than the implementer;
- **benchmark validated**: additionally agrees with published data or an independent
  established implementation within stated tolerances.

A change to a module updates its `docs/modules/<module>.md` (equations with sources,
assumptions, validity domain, limitations) and its `validation/reports/<module>.md` (each check,
its reference, tolerance and the measured result, copied from the actual test output). Pull
requests need an independent review of the mathematics before merge.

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
