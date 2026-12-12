# Contributing

1. Read `docs/conventions.md` (units, frames, signs).
2. Branch from `main`; keep commits atomic with imperative subjects (`atmos: …`).
3. Every numerical change needs tests whose reference values come from an analytic result,
   a cited primary source, or an independent implementation — with the tolerance justified.
4. Run `cargo fmt`, `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace`,
   `uv run ruff check`, `uv run pytest` before opening a PR; before a merge, run the full local
   gate `scripts/check.sh` (see "Local gate" below).
5. PRs need an independent review of the mathematics before merge.

## Local gate

`scripts/check.sh` is the merge gate (there is no hosted CI); `scripts/check.sh --fast` skips the
slow tests, the licence/SBOM steps and the web build.

The pytest step runs in parallel with [pytest-xdist](https://pytest-xdist.readthedocs.io/):

- `AEROFORGE_PYTEST_WORKERS` sets the number of workers (default `4`). `AEROFORGE_PYTEST_WORKERS=0`
  restores the old single-process run.
- Each worker runs whole test files (`--dist loadfile`), so a file's tests keep their order and
  share module-level state exactly as in a serial run.
- Tests marked `serial` observe the whole checkout or every process on the machine, for example
  `git status` of the repository or all reaper processes. They run alone, after the parallel
  phase (`pytest -p no:xdist -m serial`). Use the marker only for that reason, and say why in a
  comment on the test.
- Live-server tests take their ports from `tests/_worker_ports.py`. Every pytest process (each
  worker, and the pytest run of any other checkout with this helper) claims its own *port block*, a
  disjoint copy of every fixed port range, held with a file lock for as long as the process
  runs. New live tests must use `worker_ports(start, stop)` instead of a bare `range`.
- The gate uses one core per worker. On a shared host that limits CPU-heavy jobs with the local
  slot semaphore (`.local-tools/cpu-slot.sh`, not part of the repository), give the gate as many
  slots as workers: `CPU_SLOT_COUNT=4 bash .local-tools/cpu-slot.sh scripts/check.sh`, and
  `CPU_SLOT_COUNT=1` with `AEROFORGE_PYTEST_WORKERS=0`.

A test in the default run must pass both alone and alongside the other workers. Use `tmp_path`
for files, `monkeypatch` for environment variables and process-global state, and
`worker_ports` for TCP ports. Never use a fixed path in the repository or in the home folder.
