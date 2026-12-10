# Validation report: component manager (T23)

Branch `feat/component-manager`, 2026-12-10. Module status claimed: **implemented** (not
independently verified). Design: `docs/design/component-manager.md`; decisions D-036 to D-040.

Host: macOS 27.2.1 arm64 (Darwin 27.2.0), CPython 3.13.7, Homebrew GCC 16.2.0, Docker 29.10.1
(linux/arm64 containers). All numbers below were measured on this host on 2026-12-10.

## 1. Automated tests

`uv run pytest -q tests/test_components_*.py`: **172 passed, 0 skipped** (the rsign2 oracle was
present in `.tools/oracles/bin`). Full gate: see §7.

| Area | What is tested | Tests |
|---|---|---|
| Signatures | sign/verify round trip; one-byte tamper; wrong key = unsigned; legacy "Ed" refused; malformed files; interop with rsign2 both directions | `test_components_signing.py` (6) |
| Trust and index | keyset validation; release trust root refuses test keys and placeholders; packaged keyset absent; unsigned/tampered/wrong-key index; 2-of-3 threshold; rollback and equivocation; expiry (override only for bundles, recorded); rotation chain, rotation needs old *and* new signatures, must chain to the trusted keyset, trusted keyset never moves back | `test_components_signing.py` (11) |
| TUF | evaluated, not adopted (design §4.6, evidence E1) | — |
| Downloads | HTTPS only; downgrading redirect refused; resume after interruption; size cap; bad hash/signature → nothing installed; requests carry no identifiers; offline update check silent | `test_components_install.py` |
| Path traversal | `..`, absolute, drive, UNC, backslash, Windows reserved names, case collisions, duplicates, links, devices, size/count caps, manifest paths (Windows and POSIX escapes) | `test_components_archive.py`, bundle traversal and symlink tests |
| Crash recovery | child killed with `os._exit` mid-install (rolled back) and after the remove commit (completed); lock contention timeout; newer store layout untouched | `test_components_store.py` |
| Concurrency | 5 processes installing at once | `test_concurrent_installs` |
| Licence gating | verdict blocks install; acceptance required and recorded; upstream-only needs an explicit request and the upstream hash; revoked version refused | `test_components_install.py` |
| Platforms | mismatch gives guidance; simulated Windows/macOS/Linux store locations; platform matching incl. libc/macOS floors | `test_components_install.py`, `test_components_archive.py` |
| No residue | install/remove leave nothing outside the store; removal leaves no tree, record or txn | `test_install_leaves_no_residue_outside_store`, e2e |
| Isolation | `find_executable` never uses PATH; wheel set activation; runtime version clash refused; RECORD tamper detected | `test_components_install.py`, `test_components_python.py` |
| Offline bundles | offline install with sockets refused; tampered artifact; forged index; traversal; symlink; older bundle after newer index; expired bundle needs override; upstream-only never exported; bundle TOC untrusted | `test_components_bundle.py` (9) |
| Toolchain sources | not cached on install; exported once when shared; offline `fetch-source`; flag only on source artifacts; schema agrees | `test_components_toolchain.py` (4) |
| Schemas | generated documents validate; schema and code reject the same documents; cross-field rules in code; index, keyset, lock schemas | `test_components_schema.py` |
| Interfaces | CLI lifecycle and exit codes; umbrella-CLI hook; `python -m`; agents get the read tier only; HTTP router | `test_components_cli.py`, `test_components_service_api.py` |
| No keys in repo | no minisign secret keys or test trust roots committed | `test_components_no_keys.py` |
| Relocation and OS floors | synthetic Mach-O and ELF files: static binary clean; Homebrew `libmpi` reference and absolute `LC_RPATH` rejected; bundled dylib via `@rpath`/`@loader_path` resolves, missing one fails; absolute install name rejected; declared macOS/glibc floor below the measured one rejected; `$ORIGIN` run path resolves bundled `libmpi.so.40`; absolute run path and unbundled `libgfortran.so.5` rejected; wrong format for the platform; truncated file | `test_components_relocation.py` (9) |
| Variants | `su2-mpi` installs its `openmpi` dependency; serial and MPI variants side by side; `info` reports the variant; code and schema reject the same malformed variants; one `(family, name)` cannot be claimed by two ids | `test_components_relocation.py` (3) |
| Build scripts and catalogue | `filter_wheel` removes paths and keeps RECORD valid for `installer`; missing exclude fails; glibc floor; `sign_test` path guard; committed catalogue assembles, parses and matches the schema; GPL platforms have toolchain sources; recorded verdicts still follow from the policy; NeuralFoil exclusions | `test_components_build.py` (15) |

## 2. Catalogue builds (measured)

| Artifact | Bytes | Installed bytes | Facts |
|---|---|---|---|
| `xfoil-6.99.0-r1-macos-aarch64.tar.xz` | 393 112 | 1 141 253 | `otool -L`: libSystem only; Homebrew `LC_RPATH`s deleted, ad-hoc re-signed; relocation scan clean; macOS floor 26.0 (binary minos 11.0; Homebrew libgfortran.a/libquadmath.a minos 26.0); libquadmath static |
| `xfoil-6.99.0-r1-linux-aarch64.tar.xz` | 467 004 | 1 337 308 | `ldd`: libm, libc, loader; no run path; glibc floor 2.38 (scan: highest `GLIBC_2.38`); gcc:14 (GCC 14.4.0) |
| `xfoil-6.99.0-r1-source.tar.xz` | 4 507 632 | — | upstream xfoil6.99.tgz (SHA-256 verified), recipe from `origin/feat/avl-xfoil`, build scripts, BUILD.txt |
| `avl-3.52.0-r1-macos-aarch64.tar.xz` | 397 172 | 1 177 930 | as XFOIL |
| `avl-3.52.0-r1-linux-aarch64.tar.xz` | 470 632 | 1 341 113 | as XFOIL |
| `avl-3.52.0-r1-source.tar.xz` | 1 786 712 | — | as XFOIL |
| `gcc-16.2.0.tar.xz` (toolchain source, macOS) | 107 200 820 | — | GNU signature good (VALIDSIG 7F74F97C…A641); equals Homebrew bottle SBOM hash |
| `gcc-14.4.0.tar.xz` (toolchain source, Linux) | 91 586 872 | — | GNU signature good (VALIDSIG D3A93CAD…FA62) |
| `neuralfoil-0.3.3-r1-macos-aarch64-cp313.wheelset.tar` | 97 771 520 | 286 988 650 (cap; tree 286 987 460) | 18 wheels, 96 935 850 B; AeroSandbox wheel: 2 189 files / 7 191 903 B removed; verdict **needs-review** (casadi, matplotlib) |
| `aeroforge-benchmarks-0.1.0-r1.tar.xz` | 33 316 | 586 222 | 14 cases, 22 files, each with NTRS public-use evidence |

Build times: XFOIL 1.6–4.4 s, AVL 4.4–11.5 s (parallel make, 8 jobs); NeuralFoil set install
2.4–8.6 s (3.2 s in the final e2e run). Licence verdicts: XFOIL, AVL and benchmarks **pass**; NeuralFoil **needs-review**
(not installable; a test-policy build is used below).

## 3. End to end over HTTPS (`validation/scripts/components_e2e.py`)

Release made with `make_index.py --test`, signed by `sign_test.py` (throwaway key), served on
127.0.0.1 with a throwaway CA. Results: `validation/reports/components-e2e.json` (macOS) and
`components-e2e-linux.json` (`python:3.13-slim`, glibc 2.41).

| Step | macOS arm64 | Linux aarch64 |
|---|---|---|
| install xfoil / avl / benchmarks | ok (0.01–0.04 s each) | ok |
| install neuralfoil (test-policy build) | ok, 3.2 s, 6 383 files | skipped: no artifact for linux-aarch64 (guided path) |
| verify incl. smoke tests | ok (XFOIL 6.99, AVL 3.52) | ok |
| XFOIL NACA 2412, Re 10⁶, α 4° | CL = 0.7606 | CL = 0.7606 |
| AVL rectangular wing AR 10, α 4° | CLtot = 0.33720 | CLtot = 0.33720 |
| NeuralFoil NACA 2412, Re 10⁶, α 5° (clean runtime venv, imported from the store) | CL = 0.8086 | — |
| export-bundle (host platform + GPL sources) | 212 162 560 B | 98 918 400 B |
| import-bundle with sockets refused | ok, all verified | ok, all verified |
| remove everything; residue | none | none |

Platform gate (`validation/scripts/components_platform_gate.py`, `python:3.13-slim-bookworm`,
glibc 2.36): `install xfoil` → `PlatformError` (exit 3) with the guided-installation steps; no
artifact request was made.

Release checks (`check_release.py`): the test release verifies with `--test` (signatures,
hashes, and the relocation/OS-floor scan of every `tar.xz` payload); without `--test`
the throwaway trust root is refused (exit 1); one changed byte in `index.json` → "invalid
signature" (exit 1); one appended byte in an artifact → "size or SHA-256 differs" (exit 1).

## 4. Service/MCP wiring (throwaway local merge, not pushed)

`origin/feat/service` merged into a detached throwaway worktree. Merge conflicts in
`pyproject.toml` (dependencies), `uv.lock` and `THIRD_PARTY_NOTICES.md`. **The textual merge also
produces two `[project.scripts]` tables (invalid TOML)**, which must be combined by hand. Wiring
added there (≈ 60 lines): `build_router` mounted under `/api` behind the token guard, and three
read tools (`components_list`, `components_info`, `components_verify`) added to the agent tool
catalog. Results:

- 3 wiring tests passed: an agent sees exactly the three read tools at every tier (MCP in-memory
  client and gateway), `components_install` is not an agent tool; HTTP `GET /api/components` is
  401 without the token and 200 with it; human `POST /api/components/install` reaches the
  manager (404: no source configured).
- The plain merge (no wiring) fails one feat/service test:
  `verify_service_agents.py::test_library_has_no_network_client_outside_the_assistant` flags
  `aeroforge/components/fetch.py` (`urllib.request`). The component downloader is the intended
  network client (user-initiated installs and opt-out update checks, no identifiers; D-040). The
  check needs an explicit exemption for that file when the branches merge.
- With the wiring, feat/service's exact tool-list and OpenAPI-snapshot tests need updating (5
  tests), as expected.
- Two defects in this branch found by the merge and fixed: `sign_test.allowed` required `.tools/`
  to exist; the catalogue test failed when a later policy *acceptance* made a recorded verdict
  stricter than necessary (now it fails only when a recorded verdict is more permissive).

## 5. Findings during this work

0. The first macOS XFOIL/AVL payloads carried three absolute `LC_RPATH`s into
   `/opt/homebrew/Cellar/gcc/16.2.0/…` (added by the gfortran driver; `otool -L` does not show
   them, `binscan.py` did). Nothing was loaded through them, but the payload pointed into the
   build machine. `build_solver.py` now deletes absolute rpaths and re-signs ad hoc, and gates
   every build on the scan. All four solver payloads were rebuilt (sizes above), the test
   release re-made and both end-to-end runs repeated, with the same CL/CLtot values.
1. `import aerosandbox` reads `isa_data/isa_table.csv`. The first end-to-end run passed only
   because the development venv has AeroSandbox installed; in a clean runtime the import failed.
   The smoke tests now run in a clean venv, and the layer table (facts) is kept (D-039).
2. Xplot11's `config.make.gfortranDP` passes `-m64`; aarch64 Linux gcc rejects it.
   `scripts/components/nom64` drops it for the Docker builds (to fix in the recipe on
   `feat/avl-xfoil`).
3. The macOS binaries inherit macOS ≥ 26.0 from Homebrew's GCC runtime archives; the Linux
   binaries need glibc ≥ 2.38 because the `gcc:14` image has glibc 2.41.
4. Test files must import `components_helpers` directly: `tests.components_helpers` only resolved
   under `python -m pytest`, not under the gate's plain `pytest`.

## 6. Not tested here

- SU2, Open MPI and Construct2D: planned as components (design §3.1, §11.1) from T22-05's builds
  on `feat/airfoil-cfd`; not built, packaged or scanned here. The scanner and variant tests use
  synthetic binaries shaped like their failure modes (Homebrew `libmpi`, `libgomp`, `$ORIGIN`).
- Windows: no Windows machine was used. Windows behaviour is covered only by simulated paths and
  name rules; there are no Windows artifacts.
- macOS x86_64, Linux x86_64: no artifacts built.
- Production keys, hosting and T21 pre-seeding: open items (design §13).
- JSBSim: not built or verified; not in the catalogue.

## 7. Gate

`bash scripts/check.sh` on the final commit: recorded in the final hand-off message (this report
is committed before the gate run).

## Reproduce

```sh
uv sync --all-extras --all-groups
uv run python scripts/components/build_solver.py --solver xfoil            # and --docker gcc:14; and avl
uv run python scripts/components/build_wheelset.py --component neuralfoil --allow-blocked
uv run python scripts/components/build_wheelset.py --component neuralfoil \
    --test-policy-ref origin/feat/service --test-accept casadi,matplotlib
uv run python scripts/components/build_dataset.py
R=.tools/components-build/rel-test
uv run python scripts/components/make_index.py --out $R --version 1 --test --source aeroforge-local-test
uv run python scripts/components/sign_test.py $R
uv run python scripts/components/check_release.py --test --keyset $R/test-trust-root.json $R
uv run python validation/scripts/components_e2e.py $R --out validation/reports/components-e2e.json
```
