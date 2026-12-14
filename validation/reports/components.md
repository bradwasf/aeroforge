# Validation report: component manager (T23)

Branch `feat/component-manager`, 2026-12-10. Module status claimed: **implemented**. Verified
once independently (`validation/reports/components-verification.md`, verdict "merge after
fixes"); this report includes the fix round (§7) and the measured-dependency platform-floor change (§9),
which await re-verification. Design: `docs/design/component-manager.md`.

Host: macOS 27.2.1 arm64 (Darwin 27.2.0), CPython 3.13.7, Homebrew GCC 16.2.0, Docker 29.10.1
(linux/arm64 containers). All numbers below were measured on this host on 2026-12-10.

## Decisions this report relies on

- **Component manager architecture (`docs/design/component-manager.md`):**
  - *Component model:* `(id, SemVer, packaging revision)` across five kinds (`solver-binary`, `python-wheels`, `dataset`, `model-weights`, `external`) with signed manifests, corresponding source for GPL-family binaries (including statically linked GCC runtime), dependency-closure validation before download, `build.static_libraries`, and `NOTICES.json`.
  - *Trust and signing:* minisign format (`ED` only, Ed25519 over BLAKE2b-512) via pyca/cryptography, interoperable with minisign/rsign2; distinct-key threshold keysets; monotonic expiring index checked against rollback and equivocation.
  - *Store and isolation:* per-user content-addressed store under an inter-process lock with journalled crash-recoverable transactions; absolute-path tool lookup; `binscan`-checked relocatable payloads obeying `packaging/components/platform-policy.json`.
  - *Licence gating:* redistribution requires `pass`/`accepted` audit verdicts; unlicensed data stripped (except `isa_table.csv` standard-atmosphere constants); per-component licence acceptance on displayed terms; `compiled_source` and linker-map static-archive checks.
  - *Interfaces:* Python API, CLI (`aeroforge components`), and service/MCP where agents only list/inspect/verify; mutating actions require a human interactive confirmation bound to the exact request and install plan (same-user OS processes remain inside the trust boundary).
- **Component catalogue redistribution verdicts:** `casadi` (LGPL-3.0-only, reverted to `needs-review` due to bundled EPL libraries and missing source offer), `matplotlib` (accepted for pip install under the optional `control` extra, reverted to `needs-review` for redistribution due to DejaVu/Adobe AFM texts), benchmark data (GPL-3.0-or-later outbound), `isa_table.csv` (shipped unmodified as standard-atmosphere constants), Xplot11 (LGPL-2.0-or-later headers, distributed under LGPL-2.1-or-later).
- **Platform minimums from measured dependency floors (§9):** Supported OS minimums equal the maximum floor measured across all shipped binaries, runtimes, and wheels (`packaging/components/platform-policy.json`: macOS 26.0, glibc 2.38).
- **XFOIL and AVL published-licence rule (§10.1):** Licensing verdicts for XFOIL, AVL, and routines shipped inside them (EISPACK in AVL; routines citing *Numerical Recipes* such as XFOIL `sort.f` HSORT) follow XFOIL's and AVL's published licences (GPL-2.0-or-later) rather than source-file comments; upstream-named third-party components (LAPACK 3.10 in AVL) and statically linked toolchain runtimes keep their own notices.
- **GitHub Releases distribution (§11):** Official component downloads and manifests are hosted on GitHub Releases of `bradwasf/aeroforge` (`https://github.com/bradwasf/aeroforge/releases/download/<tag>/<asset>`) with offline minisign signing (`docs/release/`).

## 1. Automated tests

`uv run pytest -q tests/test_components_*.py tests/verify_components_*.py`: **296 passed, 0
skipped, 0 xfailed** (199 implementer tests, 97 verifier tests with every strict xfail marker
removed; the rsign2 oracle was present in `.tools/oracles/bin`). Full gate: see §10.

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
| Fix round (§7) | dependency closure planned and checked before any download; refused dependency refuses the dependant (licence, platform); per-component acceptance with display; bundle import by id installs the closure and refuses dependants of blocked dependencies; scratch transactions survive concurrent recovery; static-link declaration check; `ccwrap` logging; release-ineligible fragments skipped; policy file guard; PE imports; policy maxima; GLIBCXX verdef; program-header ELF; NOTICES.json; 4 000-case fuzz | `test_components_closure.py` (6), `test_components_binscan_formats.py` (10), `test_components_build.py` (+5), `test_components_service_api.py` (+2) |
| Relocation and OS floors | synthetic Mach-O and ELF files: static binary clean; Homebrew `libmpi` reference and absolute `LC_RPATH` rejected; bundled dylib via `@rpath`/`@loader_path` resolves, missing one fails; absolute install name rejected; declared macOS/glibc floor below the measured one rejected; `$ORIGIN` run path resolves bundled `libmpi.so.40`; absolute run path and unbundled `libgfortran.so.5` rejected; wrong format for the platform; truncated file | `test_components_relocation.py` (9) |
| Variants | with test payloads (fake `su2-mpi` and `openmpi` solvers built by the tests; the real SU2 and Open MPI components are design only, §6): `su2-mpi` installs its `openmpi` dependency; serial and MPI variants side by side; `info` reports the variant; code and schema reject the same malformed variants; one `(family, name)` cannot be claimed by two ids | `test_components_relocation.py` (3) |
| Build scripts and catalogue | `filter_wheel` removes paths and keeps RECORD valid for `installer`; missing exclude fails; glibc floor; `sign_test` path guard; committed catalogue assembles, parses and matches the schema; GPL platforms have toolchain sources; recorded verdicts still follow from the policy; NeuralFoil exclusions | `test_components_build.py` (15) |

## 2. Catalogue builds (measured)

| Artifact | Bytes | Installed bytes | Facts |
|---|---|---|---|
| `xfoil-6.99.0-r1-macos-aarch64.tar.xz` | 403 424 | 1 207 571 | `otool -L`: libSystem only; Homebrew `LC_RPATH`s deleted, ad-hoc re-signed; relocation scan clean; macOS floor 26.0 (binary minos 26.0 = deployment target; Homebrew libgfortran.a/libquadmath.a minos 26.0) = policy (§9), **`release_eligible: true`**; static: Xplot11, libgfortran, libgcc (with `libemutls_w.a`), libquadmath (linker map, round 3); `NOTICES.json`, `licences/gcc/` |
| `xfoil-6.99.0-r1-linux-aarch64.tar.xz` | 478 328 | 1 403 940 | `ldd`: libm, libc, loader; no run path; glibc floor 2.38 (`__isoc23_strtol` from `libgfortran.a`) = policy, **`release_eligible: true`**; gcc:14 (GCC 14.4.0); static: Xplot11, libgfortran, libgcc (with `libgcc_eh.a`) |
| `xfoil-6.99.0-r1-source.tar.xz` | 4 526 752 | — | upstream xfoil6.99.tgz (SHA-256 verified), recipe from `origin/feat/avl-xfoil`, build scripts (incl. `ccwrap`, `linkcheck.py`), BUILD.txt |
| `avl-3.52.0-r1-macos-aarch64.tar.xz` | 408 796 | 1 231 559 | as XFOIL; static also EISPACK (`libeispack.a`, under AVL's published licence, §10.1); compiled-in LAPACK 3.10 routines with the LAPACK `LICENSE` in `licences/lapack/` (round 2, R2-L1) |
| `avl-3.52.0-r1-linux-aarch64.tar.xz` | 482 932 | 1 411 472 | as the macOS AVL payload |
| `avl-3.52.0-r1-source.tar.xz` | 1 803 948 | — | as XFOIL |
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
| install neuralfoil (test-policy build) | ok, 2.8 s, 6 383 files | skipped: no artifact for linux-aarch64 (guided path) |
| verify incl. smoke tests | ok (XFOIL 6.99, AVL 3.52) | ok |
| XFOIL NACA 2412, Re 10⁶, α 4° (converged: 6 iterations, rms 1.56e-6) | CL = 0.7146 | CL = 0.7146 |
| AVL rectangular wing AR 10, α 4° | CLtot = 0.33720 | CLtot = 0.33720 |
| NeuralFoil NACA 2412, Re 10⁶, α 5° (clean runtime venv, imported from the store) | CL = 0.8086 | — |
| export-bundle (host platform + GPL sources) | 212 193 280 B | 98 959 360 B |
| import-bundle with sockets refused | ok, all verified | ok, all verified |
| remove everything; residue | none | none |

*Correction (VC-14).* Earlier versions of this table gave XFOIL CL = 0.7606. That is XFOIL's
first Newton iteration (rms 0.19): `components_e2e.py` took the first `CL =` line. It now takes
the line after the last iteration and fails unless the iteration converged (no "Convergence
failed", final rms < 1e-4); the step records the iteration count and final rms. The converged
value 0.7146 matches the verifier's measurement. Every other figure was checked for the same
mistake: AVL prints `CLtot` once per executed case (one case, `cltot_lines = 1` recorded), and
NeuralFoil is a single network evaluation; neither was affected.

The test release is made with `make_index.py --test` (for the test-policy NeuralFoil build) and
checked with `check_release.py --test` (for the throwaway trust root) against the **committed**
platform policy (§9). Before the measured-floor policy, the payloads were above the then-policy and needed a local
test policy file; that file is gone.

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
  network client (user-initiated installs and opt-out update checks, no identifiers). The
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
   The smoke tests now run in a clean venv, and the standard-atmosphere layer table (facts) is kept.
2. Xplot11's `config.make.gfortranDP` passes `-m64`; aarch64 Linux gcc rejects it.
   `scripts/components/ccwrap` (with `AEROFORGE_DROP_M64=1`; formerly `nom64`) drops it for the
   Docker builds (to fix in the recipe on `feat/avl-xfoil`).
3. The macOS binaries inherit macOS ≥ 26.0 from Homebrew's GCC runtime archives; the Linux
   binaries need glibc ≥ 2.38 because the `gcc:14` image has glibc 2.41.
4. Test files must import `components_helpers` directly: `tests.components_helpers` only resolved
   under `python -m pytest`, not under the gate's plain `pytest`.

## 6. Not tested here

- SU2, Open MPI and Construct2D: planned as components (design §3.1, §11.1) from T22-05's builds
  on `feat/airfoil-cfd`; not built, packaged or scanned here. The scanner and variant tests use
  synthetic binaries shaped like their failure modes (Homebrew `libmpi`, `libgomp`, `$ORIGIN`).
- Windows: no Windows machine was used. Windows behaviour is covered only by simulated paths and
  name rules; there are no Windows artifacts. (Update 2026-12-13: the component store's
  Windows paths for files in use, #160 and #161, have since passed on Windows x64 and arm64 in
  [run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476): the component-store-sharing gate and the component tests of
  `tests/test_windows_only.py`. There are still no Windows artifacts.)
- macOS x86_64, Linux x86_64: no artifacts built.
- Production keys, hosting and T21 pre-seeding: open items (design §13).
- JSBSim: not built or verified; not in the catalogue.

## 7. Fix round after independent verification

Verification: `validation/reports/components-verification.md` (merged from
`origin/verify/component-manager` at 6fc0383). Every strict xfail in `tests/verify_components_*.py`
now passes and only its marker was removed. One verifier test,
`verify_components_licence.py::test_dependency_terms_are_accepted_by_the_dependants_flag`
(renamed in round 2 to `test_dependency_terms_need_their_own_acceptance`), pinned
the defect itself (it asserted that the dependant's flag accepted the dependency's terms); it was
rewritten to pin the fixed behaviour (both terms listed, a mapping covering only `su2-mpi` is
refused, display order `OPENMPI TERMS`, `SU2 TERMS`).

| Defect | Fix | Test(s) |
|---|---|---|
| VC-01 one key counted twice toward a threshold | `Keyset.parse` refuses a public key listed twice; `verify_threshold` counts distinct public keys | `verify_components_trust.py::test_one_private_key_cannot_meet_a_two_key_threshold` |
| VC-02 rotation in one source breaks others | trust stays global and monotonic; a stored index signed by an older keyset stays usable only if its signatures meet the *current* keyset's threshold, otherwise that source is reported stale (`stale_sources`, `list`) and skipped instead of failing every source | `verify_components_trust.py::test_rotation_in_one_source_does_not_break_other_sources` |
| VC-03 FAT_MAGIC_64 not recognised | thin, `FAT_MAGIC` and `FAT_MAGIC_64` parsed; every slice scanned | `verify_components_binscan.py::test_fat64_dylib_with_absolute_reference_is_reported` |
| VC-04 CPU type never checked | Mach-O `cputype` / ELF `e_machine` / PE `Machine` checked against the declared platform | `…::test_binary_for_another_cpu_is_reported` (Mach-O, ELF), `test_components_binscan_formats.py` (PE) |
| VC-05 OS-library test is a string prefix | lexical normalisation; any `.`/`..`/`//` segment is refused; escapes from the payload refused | `…::test_dotdot_path_under_usr_lib_is_reported` |
| VC-06 section headers only; PT_INTERP unchecked | ELF read through program headers (`PT_LOAD`, `PT_DYNAMIC`, `PT_INTERP`; `DT_STRTAB`, `DT_VERNEED`, `DT_VERDEF` by address), section headers as fallback; interpreter must be the system loader | `…::test_elf_without_section_headers_is_still_checked`, `…::test_elf_nonstandard_interpreter_is_reported` |
| VC-07 run path escaping the payload | `@loader_path`/`@executable_path`/`$ORIGIN` paths resolved lexically; leaving the payload refused | `…::test_run_path_escaping_the_payload_is_reported` (Mach-O, ELF) |
| VC-08 hangs and uncaught exceptions | bounded reader: offsets, counts and loops checked against the file size and fixed limits; only `ValueError` escapes; `scan` reports "unreadable native file" | `…::test_malformed_verneed_does_not_hang`, `…::test_huge_section_offset_is_a_reported_error_not_a_crash`, `test_components_binscan_formats.py::test_fuzz_4000_mutations_no_crash_no_hang` |
| VC-09 dependencies installed before the dependant is checked | `plan_install` resolves the closure and runs every check (licence, redistribution, revocation, expiry, platform, runtime, total disk) on all members before any download | `verify_components_licence.py::test_refused_dependant_installs_no_dependency`, `…::test_platform_refusal_downloads_nothing_even_with_dependencies`, `test_components_closure.py` (3) |
| VC-10 bundle import ignores dependencies | two-phase import: decide per component (dependency installed or installable from the bundle), then install the closure in order; `--id` installs the closure | `verify_components_licence.py::test_bundle_import_refuses_component_without_its_dependency`, `test_components_closure.py` (2) |
| VC-11 acceptance recorded for terms never shown | `accept_licence=True` requires a `display` callback (CLI prints each component's terms), or a `{id: terms_sha256}` mapping from a caller that displayed them; recorded per component with `displayed` | `verify_components_licence.py::test_cli_shows_the_terms_it_records_as_accepted`, `…::test_dependency_terms_are_accepted_by_the_dependants_flag` (rewritten), `test_components_install.py`, `test_components_closure.py` |
| VC-12 smoke-test dirs outside any transaction | `Store.scratch()` creates them inside a journalled txn holding a `.live` lock; `recover()` skips live ones and deletes abandoned ones | `verify_components_store.py::test_recovery_by_another_process_does_not_break_a_running_verify`, `test_components_closure.py::test_scratch_transaction_survives_recovery_while_live` |
| VC-13 NFC/NFD collisions | collision key `unicodedata.normalize("NFC", name).casefold()` | `verify_components_store.py::test_unicode_normalisation_collision_is_refused` |
| VC-14 XFOIL figure was iteration 1 | `components_e2e.py` parses the converged line and requires convergence; figures corrected (0.7146) here, in the design (E5) and in both e2e JSONs (re-run) | e2e runs (§3) |
| VC-15 pax header read whole before verification | raw tar headers pre-scanned; pax/GNU long-name/long-link metadata over 1 MiB refused before `tarfile` allocates | `verify_components_pax.py` re-run: 400 MiB header refused at **33 MiB** peak RSS (was 2 042 MiB) |
| VC-16 install record read outside the lock | `remove()` reads the records under the store lock | `verify_components_store.py::test_remove_rechecks_the_record_under_the_lock` |
| T22-05 D5 floor above the app's minimum | `packaging/components/platform-policy.json`, enforced by `build_solver.py` (`--allow-floor-above-policy` marks local builds `release_eligible: false`), `make_index.py` (skips them unless `--test`) and `check_release.py` (refuses). First set to macOS 15.0 / glibc 2.35 (T21's settings), which refused all four payloads; **now the measured maximum, macOS 26.0 / glibc 2.38 (§9)** | `test_components_binscan_formats.py` (policy, committed values, PE subsystem floor), `test_components_build.py` (make_index skip, policy guard, platform-floor equality guard) |
| D7 GLIBCXX/CXXABI not measured | all `GLIBCXX_*`, `CXXABI_*`, `GCC_*` needs recorded; a bundled `libstdc++` must define each one (verdef) | `test_components_binscan_formats.py` |
| D8 statically linked code not noticed | definitions declare `build.static_libraries`; `ccwrap` logs every compiler call; the build fails on any undeclared static flag or archive on a link line; payloads carry `NOTICES.json` and the GCC licence texts (extracted from the GNU-verified tarball, SHA-256 pinned); the release check verifies the manifest and that every listed licence file exists | `test_components_build.py` (link check, ccwrap, definitions), `test_components_binscan_formats.py` (notices); **the check failed the first AVL build** on undeclared `libeispack.a`, now declared |
| D9 Windows payloads unscanned | minimal PE/COFF import scan (import and delay-import tables): system DLLs or files next to the binary only, no absolute paths; unparseable PE = problem | `test_components_binscan_formats.py` (PE tests) |
| Open MPI relocation | design §11.1: compile prefix, run-path rewrite (enforced by binscan), `OPAL_PREFIX` in the child environment (the documented mechanism), `su2-mpi` bundles the MPI client libraries (no cross-component library reference; R2-D1), relocated-tree `mpirun` acceptance test | design only (not built here) |
| F-1 "human-only" overstated | threat model documented (same-user processes are inside the boundary; human-only is enforced against the assistant/MCP tiers); human routes need a one-time confirmation token from an interactive surface (`ConfirmationBroker`, desktop dialog or `tty_prompt`), bound to the request digest, single use, 300 s | `test_components_service_api.py` (token one-time, bound, expiry, decline, no broker → 403; terms accepted only when shown) |

**binscan fuzz** (`tests/test_components_binscan_formats.py`; seeded mutations and truncations
of Mach-O thin/FAT/FAT64, ELF with and without section headers, and PE): 4 000 cases (seed
20261210) → 1 969 parsed, 40 not native, 1 991 refused with `ValueError`, **0 crashes, 0 hangs**
(0.3 s); 20 000 (seed 7) and 20 000 (seed 11) → 0 crashes, 0 hangs (1.8–1.9 s each). The
verifier's Mach-O fuzz (2 000) also passes.

**readelf agreement** (`validation/scripts/binscan_readelf_compare.py`, `gcc:14`, `--network
none`): 358 ELF files (`/usr/bin`, libc, libm, libstdc++, libgfortran, `cc1`, `f951`): NEEDED,
RUNPATH/RPATH, SONAME, PT_INTERP, version needs and version definitions identical to `readelf -d
-l -V -W`, 0 disagreements (354 files have NEEDED and version needs, 353 an interpreter). The
verifier's `otool` oracle test passes.

**Release check with the policy as first committed (15.0 / 2.35)**: refused all four solver
payloads ("declared macOS floor 26.0 is above the policy maximum 15.0", "declared/measured glibc
floor 2.38 is above the policy maximum 2.35"), and `make_index.py` without `--test` left all four
out. Superseded by the measured-floor policy (§9): with the measured policy all four pass.

**Licence (catalogue verdicts as amended)**: casadi and matplotlib are `needs-review` again; NeuralFoil stays
blocked (production fragment verdict needs-review; the test-policy build is used only in the
local e2e run).

## 8. Component-manager specification amendments

- **Component model**, add: "Installing a component installs its dependency closure.
  The closure is resolved and every member is checked (revocation, licence verdict,
  redistribution, expiry, platform and OS floor, Python runtime, total disk) before anything is
  downloaded; a refused dependency refuses the dependant. Bundle import applies the same rule.
  Native payloads declare statically linked libraries (`build.static_libraries`) and carry
  `NOTICES.json`."
- **Signatures and trust**, add: "A threshold counts distinct public keys; a keyset listing one key
  twice is invalid. Trust stays global and monotonic; after a rotation, an index signed by an
  older keyset remains usable only if its signatures meet the current keyset's threshold,
  otherwise that source is reported stale."
- **Store and isolation**, add: "Payloads must pass binscan (normalised paths, CPU type,
  system loader, run paths inside the payload, PE imports) and declare an OS floor no higher than
  `packaging/components/platform-policy.json`, which holds the measured maximum across shipped dependencies
  (currently macOS 26.0, glibc 2.38; a test keeps it equal to the highest floor any catalogued
  build needs). Smoke tests run in scratch transactions. No component loads a library from
  another component's tree. The planned `openmpi` component (design §11.1, not yet built) is to
  be relocated with `OPAL_PREFIX` set in the child process environment only, and `su2-mpi` is to
  bundle the Open MPI client libraries it links."
- **Licence gating**, add: "Licence acceptance is per component and only for terms that were
  displayed (by the manager through a display callback, or by the caller with the terms'
  SHA-256). Accepting a dependant never accepts its dependencies. Static libraries are listed
  with their licence texts in `NOTICES.json`; the build fails on an undeclared one." (Catalogue verdicts as
  amended: casadi and matplotlib needs-review; NeuralFoil blocked.)
- **Interfaces**, add: "Threat model: processes of the same OS user are inside the trust
  boundary. 'Human-only' service actions are enforced against the assistant and MCP tiers, and
  additionally require a one-time confirmation obtained on an interactive surface (desktop
  dialog or terminal prompt), bound to the exact request and, for an install or an update, to
  the plan it displayed (versions, revisions, artifact hashes, terms hashes); a changed plan is
  refused.
  This raises the bar; it is not a boundary against same-user code." (round 2: plan binding,
  R2-F1.)
- **EISPACK in AVL (superseded by the XFOIL/AVL published-licence rule)**, replace with: "EISPACK routines inside AVL:
  part of the AVL distribution and distributed under AVL's published licence
  (GPL-2.0-or-later), following XFOIL's and AVL's published licences rather than individual source-file
  comments. Not a residual risk. The same applies to the routines whose comments cite Numerical
  Recipes (XFOIL `sort.f` HSORT; AVL `matrix.f` LUDCMP/BAKSUB, the latter not compiled into the
  AVL binary). Accompanying notice rules: third-party components that the upstream distribution
  names keep an accurate extra notice (LAPACK 3.10 in AVL: BSD-3-Clause, `licences/lapack/LICENSE`); the toolchain
  runtimes linked by AeroForge's builds keep their own notices."
- **Licence gating**, also add (round 2): "Third-party source compiled into a program is
  declared (`compiled_source`: pinned upstream member, SHA-256, symbols defined in the binary)
  and noticed; `NOTICES.json` must cover every licence of the component's expression. `-l`
  options are resolved as the linker resolves them, and an archive reached that way is a static
  library." Round 3 adds: "Every archive the linker's own map lists, and every input whose
  content is an archive whatever its name, is a static library; coverage compares SPDX licence
  ids exactly, and the program's own licence is named (`program_licence`)."

## 9. Platform floors (measured dependency minimums)

Supported OS minimums equal the maximum floor measured across all shipped binaries, runtimes, and wheels, and
`packaging/components/platform-policy.json` is the single source of truth.

Measured with `validation/scripts/measure_platform_floors.py` (binscan readers; nothing
executed) on the release artifacts; full output in
`validation/reports/components-platform-floors.json`.

| Component / artifact | Floor | How measured |
|---|---|---|
| xfoil 6.99.0 r1 macos-aarch64 | **macOS 26.0** | Mach-O minos; set by the statically linked Homebrew GCC 16.2.0 runtime: `otool -l` gives minos 26.0 for all 903 `libgfortran.a` and 114 `libquadmath.a` objects (`facts.runtime_minos`); binary built with deployment target 26.0 |
| avl 3.52.0 r1 macos-aarch64 | **macOS 26.0** | as XFOIL |
| xfoil 6.99.0 r1 linux-aarch64 | **glibc 2.38** | ELF version needs; `objdump -T`: `__isoc23_strtol@GLIBC_2.38` from `gcc:14`'s static `libgfortran.a` (built against glibc 2.41); next highest `_dl_find_object@GLIBC_2.35` |
| avl 3.52.0 r1 linux-aarch64 | **glibc 2.38** | as XFOIL, plus `fmod@GLIBC_2.38` |
| neuralfoil 0.3.3 r1 macos-aarch64 (18 wheels; blocked by licence, measured anyway) | macOS 11.0 | wheel platform tags (highest `macosx_11_0`) and Mach-O minos of the native files in the wheels |
| aeroforge-benchmarks 0.1.0 r1 | none | no native files |
| Windows | — | no Windows artifact; binscan now measures the PE subsystem version, so a Windows floor will be measured when one is built |

**Policy set to `max_floor = {macos: 26.0, glibc: 2.38}`** (no Windows key). The policy file
records this measured-floor rationale and this table.

Not yet components, measured for reference (`--context`, excluded from the maximum): T22-05's
builds on `feat/airfoil-cfd`. macOS: **minos 26.0** for SU2 (serial, MPI, OpenMP), Open MPI and
Construct2D, re-measured in round 3 (`otool -l`, highest `LC_BUILD_VERSION` minos over every
Mach-O file of each tree in `airfoil-cfd/.tools/opt`: 5, 5, 5, 39 and 1 files). *Correction:*
this section said "SU2 serial/MPI and Open MPI minos 27.2, SU2 OpenMP and Construct2D 27.0";
that described T22-05's earlier builds without a deployment target, and the trees have since
been rebuilt (verifier round 3, B3.4). `components-platform-floors.json`'s `--context` entries
still record the earlier trees. Their dependencies (macOS system libraries; Homebrew GCC 16.2.0
`libgomp`/`libstdc++`, minos 26.0) allow 26.0, which is what they now have. Linux: all glibc 2.38; SU2 also needs `GLIBCXX_3.4.32` and
`CXXABI_1.3.9` (OpenMP: `GOMP_4.5`), so its component must bundle `libstdc++`/`libgomp` (D7).

Consequences, all measured on this branch:
- The four solver payloads were rebuilt **without** `--allow-floor-above-policy` (deployment
  target 26.0 by default from the policy; the linker no longer warns about newer objects):
  `release_eligible: true`.
- `make_index.py` without `--test` now includes XFOIL and AVL (NeuralFoil stays out: licence).
- `check_release.py --test --keyset … rel-test` with the **committed** policy: every artifact ok,
  exit 0 (`--test` only for the throwaway trust root).
- e2e repeated: macOS and Linux ok (XFOIL CL 0.7146, AVL CLtot 0.33720, offline import, removal
  without residue); platform gate in `python:3.13-slim-bookworm` (glibc 2.36) still refused
  before any download.
- Equality guard: `test_components_build.py::test_policy_equals_the_measured_catalogue_floor`
  reads every committed build fragment (declared floors, measured floors, static runtime minos)
  and fails if any exceeds the policy **or** if the policy is above the highest one. Checked
  both ways by editing the policy to macOS 25.0 (fails: 12 floors above) and 27.0 (fails: policy
  above 26.0). `test_committed_floor_measurement_agrees_with_the_policy` ties the measurement
  JSON to the policy.
- Cross-branch: when #36 (`feat/desktop`) merges, a test must assert that the desktop app's
  `minimumSystemVersion`, `MIN_MACOS` and Linux baseline equal this policy.

Found by the gate in this round (a defect in the VC-09 rework, not in the floor change): the
verifier's 6-process `test_concurrent_installs_and_removes` failed once. `install()` read the
requested component's record after releasing the store lock, so a concurrent `remove` could
delete it first (`FileNotFoundError`). Now the record is read under the lock; if it vanished, the
install is planned and run again (at most 3 times, then `ConflictError`). The concurrency test
failed 2 of 30 runs on ec0a095's code and 0 of 30 with the fix;
`test_components_closure.py::test_install_survives_a_concurrent_remove_after_planning` pins it
deterministically (fails on the old code, passes now). A second gate run, at load average ≈ 170,
failed `test_components_store.py::test_concurrent_installs` because of a test-harness race:
`_child()` rewrote the shared `child.py` before each of the 5 children started, so one child
read a truncated file and ran an empty script (exit 0, no output). The script is now written
once, atomically.

## 10. Fix round 2 (round-2 verification)

Verification: Part A2/B2 of `validation/reports/components-verification.md` and
`tests/verify_components_r2_*.py`, merged from `origin/verify/components-r2` at 8ef5304. All 23
strict xfails pass and only their markers were removed (R2-S5 was already fixed by the platform-floor
round). Three verifier tests asserted the defect itself and were updated to the fixed behaviour,
keeping their oracles: `test_binscan_docstring_still_claims_these_are_undetectable` is now
`…_no_longer_claims_…` (the "not detectable" list must name neither command);
`test_dyld_environment_really_loads_a_library_from_outside_the_payload` still proves that dyld
loads the library named by `LC_DYLD_ENVIRONMENT` (exit 99) and now requires binscan's exact
problem; `test_executable_path_library_only_payload_fails_to_load_from_a_host` still proves the
`ctypes` load fails and now requires binscan to report `@executable_path`.

| Defect | Fix | Test(s) |
|---|---|---|
| R2-L1 LAPACK 3.10 (BSD-3-Clause) in AVL without notice | `avl.json` declares the compiled-in routines (`compiled_source`: upstream member `src/matrix-lapacksubs.f`, SHA-256 `3137b3e8…`, symbols `dgetrf_`, `dgetrs_`, all checked by `build_solver.py`), its copyright and the LAPACK v3.10.0 `LICENSE` (pinned SHA-256 `66246b7d…`) in `licences/lapack/LICENSE`; `NOTICE.txt` lists every entry's copyright and licence files; binscan's notices check fails when a licence of the expression has no entry with licence files | `verify_components_r2_licence.py::test_every_licence_in_the_avl_expression_has_a_notice_entry_and_text`, `test_components_licence_r2.py::test_every_licence_in_the_expression_needs_a_notice_entry`, `…::test_every_licence_in_each_solver_expression_is_declared_with_shipped_text`, `…::test_compiled_source_must_be_pinned_compiled_and_present` |
| R2-L2 `-L. -lfoo` → `libfoo.a` and `-l:libfoo.a` undeclared | `check_static_links` resolves `-l` as ld64 / GNU ld do (`-L` order, first directory wins, shared before archive in it, `-Bstatic`, `-Wl,` and long forms), refuses GNU `-l:name.a`, and refuses an unresolvable `-l` unless it is a libc/libSystem library; `ccwrap` records the working directory; container paths mapped (`/w`) | `…r2_licence.py::test_static_archive_found_through_dash_l_is_refused_unless_declared` (real link), `…::test_gnu_colon_archive_form_is_refused_unless_declared`, `test_components_licence_r2.py` (14) |
| R2-B2 `LC_DYLD_ENVIRONMENT` ignored | parsed (all slices); only `DYLD_*_PATH` with every entry inside the payload via `@loader_path`/`@executable_path` passes | `verify_components_r2_binscan.py::test_dyld_environment_command_is_reported` (3), the dyld oracle, `test_components_binscan_r2.py::test_dyld_environment_rules` (7), `…_inside_the_payload_is_accepted` (3) |
| R2-B3 `DT_AUXILIARY`/`DT_FILTER` ignored | filtees are needed entries | `…r2_binscan.py::test_elf_filtee_is_checked_like_a_needed_entry` (4), `test_components_binscan_r2.py::test_bundled_filtee_through_origin_is_accepted` (2) |
| R2-B2/B3 docstrings | binscan's docstring and design §6 list both as checked | `…r2_binscan.py::test_binscan_docstring_no_longer_claims_these_are_undetectable` |
| R2-B1 `_verneed` product unbounded | total entries capped at 65 536 (`ValueError` beyond) | `…r2_binscan.py::test_verneed_product_is_bounded`, `test_components_binscan_r2.py::test_verneed_total_entry_cap_is_exact` |
| R2-B4 `@executable_path` without an executable | reported for load commands and run paths | `…r2_binscan.py::test_executable_path_without_an_executable_is_reported`, the `ctypes` oracle, `test_components_binscan_r2.py` (2) |
| R2-P1 PE `System32\..\..` passes by prefix | import paths must be canonical (drive letter, no `.`/`..`/empty segment, no `/`) before the System32 rule | `…r2_binscan.py::test_pe_system32_path_with_dotdot_is_reported` (2), `test_components_binscan_r2.py::test_pe_path_imports_are_canonical_system32_only` (8) |
| R2-S1 pax `size=` hides an oversized header from the precheck | the raw-header precheck is removed; `_BoundedTarInfo` hooks `tarfile`'s own `_proc_member`, so the size checked is the one `tarfile` reads: pax/GNU long-name header ≤ 1 MiB, ≤ 8 in a row, sparse members refused | `verify_components_r2_store.py::test_pax_size_override_cannot_hide_an_oversized_header_from_the_precheck`, `…::test_oversized_pax_header_is_refused_before_tarfile_reads_it`, `test_components_r2_fixes.py` (4: xz, exact limit, chain, sparse) |
| R2-S2 raw `NotADirectoryError` | a member below an earlier file member (folded) is an `UnsafeArchiveError` | `…r2_store.py::test_file_then_member_below_it_is_an_unsafe_archive_error` (2) |
| R2-S3 `lock_component` outside the lock | record chosen under the store lock | `…r2_store.py::test_lock_component_rechecks_the_record_under_the_lock` |
| R2-S4 `verify` false `failed` / raw `OSError` | per-record check catches `OSError` as `failed`; a non-`ok` result is confirmed under the lock and dropped if the record was removed or replaced | `…r2_store.py::test_verify_does_not_report_a_concurrently_removed_component_as_failed`, `…::test_verify_does_not_raise_a_raw_oserror_when_a_tree_disappears` |
| R2-S5 `install` raw `OSError` | fixed in the platform-floor round (record read under the lock, bounded retry); marker removed | `…r2_store.py::test_install_does_not_raise_a_raw_oserror_after_a_concurrent_remove` |
| R2-T1 unbounded transition fetches | at most 32 rotations; each `keyset-<v>.json` verified (`verify_transition`) before the next is fetched | `verify_components_r2_trust.py::test_refresh_does_not_fetch_an_unbounded_transition_chain`, `test_components_r2_fixes.py` (valid chain: 4 requests; first bad link: `keyset-4` never fetched; span 34: no request) |
| R2-F1 confirmation bound to the request only | the grant also holds `plan_digest` (id, version, revision, artifact name and SHA-256, terms SHA-256 of each step); the router passes it to `install(expect_plan=…)`, which resolves the version once and refuses another plan with 409; the plan is not a caller argument | `verify_components_r2_service.py::test_install_executes_the_plan_the_prompt_displayed`, `test_components_r2_fixes.py` (same version republished with another artifact → 409, then confirm again → 200; `expect_plan` mismatch; body cannot set it) |
| R2-D1 Open MPI design vs binscan | design §3/§11.1: `su2-mpi` bundles the Open MPI client libraries (from the `openmpi` build of the same release, exact dependency range); no component loads a library from another component's tree; `openmpi` provides the launcher. Store-and-isolation text (§8) and §1 wording corrected | `test_components_r2_fixes.py::test_open_mpi_design_uses_no_cross_component_library_reference` |
| Weak guard VC-08a | each `_verneed` guard decides its own case (count, aux count, `vn_next = 0` and `vna_next = 0` ends) | `verify_components_binscan.py::test_each_verneed_loop_guard_decides_a_case` (4) |
| Weak guard VC-10 | asserts `su2-mpi` is not installed either | `verify_components_licence.py::test_bundle_import_skips_dependant_of_blocked_dependency` |
| Weak guard VC-13 | asserts the normalisation message, not the O_EXCL fallback | `verify_components_store.py::test_unicode_normalisation_collision_is_refused` |
| Misleading test name | renamed `test_dependency_terms_need_their_own_acceptance` | — |
| Observation: wheel sets not scanned | `check_release.py` installs each wheel set with the client's installer and runs binscan: CPU/floor problems always fail (`PLATFORM_PROBLEM`, never excepted); relocation findings in verbatim upstream wheels fail unless `build.binscan_exceptions` declares them with a reason. NeuralFoil (test-policy build): 307 native files, 45 upstream findings, all covered by 3 declared exceptions (delocate `/DLC/` install names; an inert CI run path in Pillow's `libjpeg`; casadi's optional commercial-solver plugins), no CPU or floor problem | `test_components_binscan_r2.py` (9) |

Mutation check (each fix reverted in the working tree, its guards run, file restored):
`validation/scripts/components_r2_fix_mutations.py` →
`validation/reports/components-r2-fix-mutations.json`: **22 of 22 real guards** (every R2 fix
above, plus each `_verneed` guard separately). The first run reported R2-B3 as weak; the
mutation had reverted only the second of the two lines (the filtee then fell into the run-path
branch and was still reported); reverting both lines makes the guard fail, so the mutation was
corrected, not the test. The verifier's own set, re-run on this commit
(`validation/reports/components-r2-fix-round1-guards.json`): **22 of 22 real**, including the
three formerly weak guards (VC-08a, VC-10 probe, VC-13). Its VC-15 mutation now targets the
`_BoundedTarInfo` size check (the precheck it used to delete is gone); its reference to the
renamed test was updated.

Rebuilt after the fixes (all four solver payloads, macOS and `gcc:14` with `--network none`):
`release_eligible: true`; `check_release.py --test` with the committed policy: every artifact
ok, including the wheel set; e2e macOS and Linux ok (XFOIL CL 0.7146, 6 iterations, rms
1.56e-6; AVL CLtot 0.33720; NeuralFoil CL 0.8086 on macOS; offline import; removal without
residue).

### 10.1 EISPACK and the Numerical Recipes-cited routines: published-licence policy

Licensing verdicts for XFOIL and AVL, including everything their authors ship inside them, follow
their published licence files and official distribution statements rather than comments in individual
source files.
Applied here:
- **EISPACK (AVL)** (`AVL3.52rel09032025/eispack/eispack.f`, linked as `libeispack.a`; AVL uses
  `RG` and what it calls): no longer `NOASSERTION` or a residual risk. `avl.json`,
  `NOTICES.json` and `NOTICE.txt` list it as part of the AVL distribution under AVL's
  GPL-2.0-or-later with `COPYING` as its licence text; `licenses/policy.toml` and the design record
  this policy. The verifier's `test_eispack_entry_makes_no_licence_claim_and_is_left_to_the_owner`
  pinned the earlier open state and is now `test_eispack_entry_follows_the_published_licence_rule`.
- **Routines whose comments cite Numerical Recipes** (XFOIL `src/sort.f` `HSORT`; AVL
  `src/matrix.f` `LUDCMP`/`BAKSUB`, which the AVL build does not compile: its Makefile selects
  `matrix-lapackdp.o`): part of the XFOIL/AVL distributions under their published licences; not
  open items and no release blocker.
- **Kept:** the LAPACK BSD-3-Clause notice in AVL (R2-L1; accurate extra attribution
  for third-party components the upstream distribution names) and the toolchain runtimes'
  own notices (libgfortran, libgcc, libquadmath, libstdc++).

## 11. Fix round 3 and GitHub Releases distribution

Verification: Part A3/B3 of `validation/reports/components-verification.md` and
`tests/verify_components_r3_*.py`, merged from `origin/verify/components-r3` at 823eb19 (21
strict xfails). **20 now pass and only their markers were removed.** One stays a strict xfail
with its reason stated: the R3-L2 `order` case (`BSD-3-Clause AND GPL-2.0-or-later`, entry for
GPL only, no `program_licence`). Its expected message cannot be produced together with the
verifier's non-xfail case `GPL-2.0-or-later AND BSD-3-Clause` (same shape, opposite expectation)
by any rule that does not know which licence is the program's own; the fix therefore names it
(`program_licence`, written by every build), and a manifest without it, like that case, is
refused with "program_licence … is not named". With `program_licence` named the same case is
reported exactly (`test_components_licence_r2.py::test_coverage_compares_parsed_licence_ids`).
The observation pin `test_update_confirmation_displays_no_plan` asserted that update shows no
plan; binding update to its plan (asked for this round) breaks it by design, so it is now a
strict xfail with that reason, body unchanged. (Commit 921dd67's message says "19 fixed
reproducers"; the count is 20 fixed and 1 kept.)

| Defect | Fix | Tests (guards) |
|---|---|---|
| R3-L1 (Medium) static-link check misses 8 ld64 and 9 GNU ld spellings | Detection no longer depends on spelling. `ccwrap` adds a linker map to every link (`-Wl,-map,F` ld64, `-Wl,-Map=F` GNU) and logs it; `linkcheck.py` reads each map's loaded-archive list and requires every archive there to be declared; builds require a readable map for every link (`require_maps=True`). The argument-list layer is kept as a second, independent check and now covers every variant of `verify_components_r3_link_variants.sh`: driver and linker `@file`, `-filelist`, `LIBRARY_PATH` (logged by `ccwrap`), all `-L` before any `-l`, `--library`/`-Xlinker`, ld64 `-force_load`/`-*-l` forms, GNU linker scripts (`INPUT`/`GROUP`/`AS_NEEDED`; other commands refused), archives judged by content (`!<arch>`, `!<thin>`, universal slices). Unreadable inputs fail closed | verifier: `test_static_archive_variants_…` (5), `test_ld64_static_archive_variants_…` (3), `test_gnu_static_archive_variants_…` (4); own: `test_components_r3_fixes.py` map parsing (ld64 and GNU fixtures), a real gfortran link through `ccwrap` (macOS), `test_argument_forms_without_a_map` (12: every form, both linkers, no map), fail-closed and content tests |
| R3-B1 (Medium) `DT_AUDIT`/`DT_DEPAUDIT` not read | Both tags are read like `DT_NEEDED`; each colon-separated module is checked on its own; docstring's "not detectable" list corrected | verifier `test_elf_audit_module_is_checked_like_a_needed_entry` (2); own `test_audit_lists_are_split_and_each_module_is_checked` |
| R3-S1 (Low) global pax headers accumulate (105 KB xz → 701 MiB) | The extractor reads `g` headers itself: framing checked, member fields and `GNU.sparse.*` refused, content discarded; each member's `pax_headers` pruned to the fields `tarfile` applies, and the globals pruned before each header | verifier `test_global_pax_headers_do_not_accumulate`; own global-header tests (field refusal, framing, `git archive` comment accepted and kept nowhere) |
| R3-S2 (Low) `verify` reports `failed` after a remove and reinstall within one second | Every install record carries `install_id` (128 random bits); the re-check compares it and verifies a reinstalled component again (at most 3 times) | verifier `test_verify_does_not_report_failed_after_a_concurrent_remove_and_reinstall`; own `test_every_install_has_its_own_identity` |
| R3-L2 (Low) coverage by substring and by position | SPDX expressions parsed (`AND` over `OR`, `WITH` kept in the id); ids compared exactly; every `AND` operand needs an entry, one `OR` alternative is enough; entries carry ids in `spdx` when their text is prose; the program's licence is named (`build.program_licence` → `NOTICES.json` `program_licence`) and must be part of the expression | verifier `test_coverage_rule_matches_licence_ids_exactly` (2 of 3; `order` kept, above); own `test_coverage_compares_parsed_licence_ids`, `test_spdx_field_carries_the_ids_and_program_licence_is_required` |
| R3-W1 (Low) CasADi plugin exception covers bundled IPOPT/OSQP | Exception 3 pairs each optional plugin with its one vendor library (mosek, xpress, ma27/HSL, ccopt/madnlp, conopt, knitro, snopt); the MATLAB bridge is exception 4; IPOPT/OSQP findings are no longer excepted. Reason corrected: dyld searches run paths along the load chain, so the reference *can* resolve to a library outside the payload (the host's run paths) | verifier `test_casadi_plugin_exception_does_not_cover_bundled_solvers` (2) and `test_reviewed_exceptions_cover_their_stated_cases` |
| Obs.: stale `policy_sha256`/definition hashes | NeuralFoil (both) and benchmarks fragments regenerated; every fragment rebuilt (below) | `test_components_build.py` (fragment hashes) |
| Obs.: update not plan-bound | `plan_update`; the update prompt shows the plan and its digest; `update(expect_plan=…)` does not refresh and refuses a different plan with 409 (as R2-F1) | own `test_update_is_bound_to_the_confirmed_plan` (service), `test_update_with_an_expected_plan` (manager) |
| Obs.: D7 message not in `PLATFORM_PROBLEM` | Added (`: needs … from bundled …, which does not define it`) | verifier `test_platform_problems_are_never_excepted`; own `test_the_d7_abi_floor_message_is_never_excepted` |
| Obs.: report §9 SU2 minos | Corrected to 26.0, re-measured (§9) | — |
| Published-licence wording | Accompanying notice clauses labelled clearly (§8) | — |
| GitHub Releases distribution | `aeroforge.components.distribution` (repository, tags, release-asset URLs); `make_index.py` writes release-asset URLs and `release-plan.json`; `check_release.py` (non-test) requires the `aeroforge-official` source, the release-asset URL of each artifact and `<name>.minisig` beside it; `sources add-official`; release assembly in design §10.1. Signature and hash checks unchanged; the client reads only the public keyset from configuration. No release, tag or workflow run was created | own `test_release_asset_urls_and_tags`, `test_make_index_writes_release_asset_urls_and_a_release_plan`, `test_check_release_refuses_other_hosting`, `test_cli_adds_the_official_source` |

**Finding from the linker maps.** The maps show archives the argument list never names: the
GCC runtime's `libemutls_w.a` (macOS, Homebrew GCC 16.2.0) and `libgcc_eh.a` (Linux, gcc:14),
both pulled in by `-static-libgcc`. Both are part of libgcc (GPL-3.0-or-later WITH
GCC-exception-3.1, already noticed); the libgcc entries of `xfoil.json`/`avl.json` now declare
them (`lib(gcc|gcc_eh|emutls_w)\.a`). Archives per map: macOS `libPlt_gDP.a`, (AVL
`libeispack.a`), `libemutls_w.a`, `libgcc.a`, `libgfortran.a`, `libquadmath.a`; Linux
`libPlt_gDP.a`, (AVL `libeispack.a`), `libgcc.a`, `libgcc_eh.a`, `libgfortran.a`.

**Mutation check** (`validation/scripts/components_r3_fix_mutations.py` →
`validation/reports/components-r3-fix-mutations.json`): 23 mutations, each reverting one fix
(map layer, map requirement, content test, driver and linker `@file`, `-filelist`,
`LIBRARY_PATH`, `--library`, GNU scripts, both audit tags, the audit split, pax pruning, `g`
handling, `install_id`, exact ids, `program_licence` named, program-only skip, the W1 pattern,
update binding in service and manager, the D7 message, release-asset URLs in `make_index` and
`check_release`): **23 of 23 real guards**. The first run found two weak guards in my own
tests (a driver response file that the linker-level expansion also read, and an audit test that
the unsplit list also satisfied); both tests were tightened. The round-2 script was retargeted
at the code round 3 moved (`linkcheck.py`, the SPDX coverage loop, the audit tags) and re-run:
**21 of 21 real**; for `R2-L2 (-l:)` the verifier's colon test passes on its own `-L.` with no
working directory (fails closed elsewhere), so `test_gnu_colon_form` was added as its guard.

**Rebuild.** All four solver payloads (macOS host; Linux in `gcc:14`, `--network none`), the
NeuralFoil wheel sets (needs-review and test-policy) and the benchmarks dataset were rebuilt
with the round-3 scripts and `require_maps=True`. **The four solver binaries are bit-identical**
to round 2 (`facts.binary_sha256` unchanged); payload and source sizes changed only through
`NOTICES.json` (`program_licence`, `spdx`) and the added `linkcheck.py` (§2). The recipe ref
moved (`origin/feat/avl-xfoil` 9029bcb → 2d09d08) without changes to the recipe files.
NeuralFoil: wheel set 97 771 520 B, smoke CL 0.8086. `check_release.py --test` on a fresh
release directory with the committed policy: every artifact ok (NeuralFoil test-policy set: 307
native files, 45 upstream findings accepted by 4 declared exceptions).

**End to end** (`components_e2e.py`): macOS ok (XFOIL CL 0.7146, 6 iterations, rms 1.564e-06;
AVL CLtot 0.33720; NeuralFoil CL 0.8086); Linux ok in `python:3.13-slim` with `--network none`
(XFOIL CL 0.7146, AVL CLtot 0.33720), its four wheels (cffi, cryptography, installer, pycparser)
downloaded on the host beforehand and checked against `uv.lock`'s hashes. The e2e report now
records the release directory relative to the repository (no host paths).

## 12. Gate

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
uv run python scripts/components/make_index.py --out $R --version 1 --test --source aeroforge-local-test   # relative URLs
# official GitHub Releases layout: release-asset URLs and release-plan.json; nothing is uploaded
uv run python scripts/components/make_index.py --out .tools/components-build/rel --version 1
uv run python scripts/components/sign_test.py $R
uv run python scripts/components/check_release.py --test --keyset $R/test-trust-root.json $R   # committed policy
uv run python validation/scripts/measure_platform_floors.py \
    --out validation/reports/components-platform-floors.json \
    xfoil-macos=.tools/components-build/release/xfoil-6.99.0-r1-macos-aarch64.tar.xz ...  # every release artifact; --context L=P for not-yet-component trees
uv run python validation/scripts/components_e2e.py $R --out validation/reports/components-e2e.json
# Linux e2e offline: download the four wheels the harness needs on the host (hashes from uv.lock),
# then run python:3.13-slim with --network none, the repo and $R mounted read-only, pip --no-index
uv run python validation/scripts/components_r3_fix_mutations.py --out validation/reports/components-r3-fix-mutations.json
docker run --rm --network none --platform linux/arm64 -v "$PWD":/src:ro gcc:14 \
    python3 /src/validation/scripts/binscan_readelf_compare.py /usr/bin   # plus the libraries in §7
```

## 13. Round-4 verification (independent; `verify/components-r4` from `7923654`)

Verifier: independent review agent. Own `.venv` built here with `uv sync --all-extras
--all-groups`; no `.venv`, `target/` or build directory copied from another worktree; the
implementer's worktree was not read. Every CPU-heavy command runs under
the host's shared CPU-job limit. **Part A4** was written and committed before any test, build or
experiment, after reading only the diff `823eb19..7923654`, this report, the round-3
verification (`components-verification.md` Part A3/B3), design §10.1, the PR description, and
the offline-signing, catalogue-redistribution, published-licence, and GitHub Releases specifications. **Part B4** records measurements; Part A4 is not edited afterwards.

### Part A4: expectations and pass/fail criteria (written before running anything)

**Criteria.**
- A round-3 fix **holds** if (a) the round-3 reproducer passes, (b) my own variants pass, and
  (c) reverting the fix makes a guard fail (independent mutation check, at least 6 guards).
- A variant that defeats a fix is a **defect** with a strict `xfail` reproducer in
  `tests/verify_components_r4_*.py`, checked with `--runxfail` to fail for its stated reason.
  Where a real linker or loader decides the question, the reproducer uses it (ld64 and
  Homebrew GCC on the host; GNU ld and ld.so in `gcc:14 --network none`).
- Severity as in rounds 2 and 3: **Medium** = a trust, licence or portability claim is defeated
  by a realistic input or build; **Low** = crafted/adversarial input, robustness, documentation.

**A4.1 R3-L1 (linker maps).**
- `-force_load`, `-all_load` (ld64) and `--whole-archive` (GNU) of an undeclared archive: the
  map lists the members, so the build is refused. Nested response files (driver `@a` holding
  `@b`; `-Wl,@`): refused. An archive named `vendor.o`: the map line `vendor.o(m.o)` is an
  archive, refused. Expect **pass**.
- LTO: a bitcode archive (`clang -flto` on ld64; `gcc -flto` + `gcc-ar` on GNU ld). Expect the
  map to list the archive member and the link to be refused (least certain for ld64 LTO).
- `-Wl,-map,/dev/null` (or `-Map=`) earlier on the line: whichever one the linker honours, the
  result is either ccwrap's map (checked) or no map at ccwrap's path (refused); a GCC spec file
  that appends `-Map=/dev/null` after ccwrap's option: no map, refused. Expect **pass
  (fail-closed)**.
- Other linkers: lld, gold and mold are not installed on this host (gold is also absent from
  `gcc:14`'s binutils, to be confirmed). Expect a map in another format to be "not
  understood" and refused; to be shown with a real lld if one can be run project-locally
  (e.g. `uv run --with ziglang`), else with lld's documented map layout.
- Unreadable map (mode 000, a directory, binary garbage): refused. Truncated map: GNU ld writes
  the archive list before the "Memory Configuration" marker the parser requires, so a cut there
  is refused. **Expected defect (Low):** ld64's `# Object files:` header comes first, so a map
  cut inside the object list is accepted with the archives after the cut unseen; map
  completeness is not checked. Related: the map path `$AEROFORGE_ARGLOG.$$.map` is keyed by PID,
  so a later link with a reused PID overwrites an earlier link's map.
- **Expected defect (Low):** the map parsers require the archive member name (ld64 and GNU) and
  the GNU archive path to contain no parenthesis (`\(([^()]+)\)$`, `[^(]*?`). A member named
  `x(1).o` drops its archive from the parsed list. Together with an archive the argument layer
  cannot see (a GCC `-specs=` file, a clang `--config` file), undeclared code is linked while
  both layers pass. Real links on both linkers.
- **Expected defect (Medium):** link detection (`ccwrap` and `linkcheck.is_link`) looks for
  `-c`, `-E`, `-S`, `-M`, `-MM`, `-dump*` anywhere in the argument list without parsing option
  values. A real link carrying `-Xlinker -S` (strip debug info, valid on ld64 and GNU ld),
  `-Xlinker -E` (GNU `--export-dynamic`) or `-dumpdir DIR` (GCC aux-file directory) is treated
  as a compile: no map is requested and the argument layer skips it, so an undeclared archive
  passes whenever the build records any other link.
- Observation expected: nothing ties the shipped binary to a recorded, mapped link (a recipe
  that links the final program with a hard-coded compiler bypasses `ccwrap`; only "no link
  recorded at all" is caught).
- `libemutls_w.a` (macOS) and `libgcc_eh.a` (Linux): expect both in my rebuilds' maps, both
  built from GCC's `libgcc/` sources under GPL-3.0-or-later with the GCC Runtime Library
  Exception 3.1 (file headers checked in the GCC source tarball the payload ships), and the
  libgcc notice entry (pattern `lib(gcc|gcc_eh|emutls_w)\.a`, `COPYING3`, `COPYING.RUNTIME`)
  covering them. Expect **pass**.

**A4.2 R3-B1 (`DT_AUDIT`/`DT_DEPAUDIT`).** Colon lists: each module checked; empty entries
(`::`, leading/trailing colon) skipped as glibc does. Non-slash names are searched like
`DT_NEEDED` and reported unless bundled or OS. **Open question to measure:** whether glibc
expands `$ORIGIN` in an audit list. Hypothesis: it does (the module goes through
`_dl_map_object`, which expands DSTs), so binscan's acceptance of a bundled `$ORIGIN/...`
module is right. If it does not, `$ORIGIN/...` is a cwd-relative path and accepting it is a
defect (Medium). Decided by real ld.so in `gcc:14` with a planted working directory.

**A4.3 R3-S1 (pax global headers).** 4 096 members, each after 8 × 1 MiB global headers with
new keys: expect peak RSS within 50 MiB of the control. Global `path`, `linkpath`, `size`,
`uid`, `gid`, `uname`, `gname`, `mtime` and `GNU.sparse.*`: refused, not dropped. Other keys
`tarfile` would act on (`hdrcharset`, which changes how later pax values are decoded):
discarded, which cannot create a difference between what is checked and what is extracted
(both use the same `TarInfo`). Member-level pruning runs after `tarfile` applied the fields, so
nothing applied is lost. Expect **pass**. Observation expected: CPU time grows with the number
of members (metadata bytes are not counted against `max_bytes`; `max_files` = 200 000 bounds
it); measured per member, pre-existing for `x` headers.

**A4.4 R3-S2 (`install_id`).** Expect no false `failed`/`missing`/`modified` with 8 real
processes (install, remove, reinstall, verify) for at least 20 s; a record whose `install_id`
changes under `verify` is re-verified at most 3 times and a real failure is still reported; a
legacy record without `install_id` compares whole. Expect **pass**.

**A4.5 R3-L2 (SPDX).** `WITH` kept in the leaf and compared exactly; `A OR B AND C` parsed as
`A OR (B AND C)`; parentheses, `LicenseRef-`/`DocumentRef-…:LicenseRef-`; case-variant ids and
lower-case operators fail closed (a reported problem, never a silent pass). **Expected defect
(Low):** `program_licence` need only be "part of" the expression, so it can name the whole
expression or an `AND` that includes third-party licences, which then need no notice entry
(the R2-L1 gap reopens through a declared field). **The kept `order` xfail:** expect the
implementer's argument to be correct (with only an expression and entries,
`GPL AND BSD` + BSD entry → no problem, and `BSD AND GPL` + GPL entry → BSD reported, are mirror
images; no rule that does not know the program's licence satisfies both), and expect to
recommend rewriting it to the new rule (no `program_licence` → refused; with it, BSD reported)
instead of keeping a strict xfail that no correct fix can turn into a pass.

**A4.6 R3-W1.** Expect each exception pattern to accept only its plugin's own vendor library;
cross-pairs (MOSEK plugin → `libxprs`, KNITRO → `libipopt`) and IPOPT/OSQP not covered; the
pairs to agree with `otool -L` of the real casadi plugins. Expect **pass**.

**A4.7 Update bound to the confirmed plan.** Expect 409 when, between confirmation and action,
a source is refreshed to a new index, a newer version appears, or a dependency is installed or
removed; install re-checks its share under the store lock, so a change after `update`'s own
(unlocked) comparison also gives 409. Observation expected: a multi-component update can be
partly applied before a 409. **The observation pin now a strict xfail:** expect to recommend
rewriting it to assert the new behaviour (as round 2 did for tests that asserted a defect),
not keeping it as an xfail.

**A4.8 GitHub Releases distribution.** Expect: release-asset URLs exactly
`https://github.com/bradwasf/aeroforge/releases/download/<tag>/<asset>`, tags and asset names
validated, keyset transitions resolving next to the index in the rolling release,
`release-plan.json` listing every non-upstream artifact and its `.minisig` once;
`check_release` (non-test) refusing another source name, another URL and a non-adjacent
signature; no change to signature, hash, keyset or fetch code; the client reading only the
public keyset (no secret key file, no GitHub token); no tag, release or workflow run on
`bradwasf/aeroforge`. Rollback: state is keyed by the signed `source` and survives
`sources remove`, so a mirror or an old immutable `components-index-v<N>` cannot roll back a
client that has seen a newer index, and equal version with other bytes is refused. Residual by
design (observation): a client with no state (new store) accepts any unexpired older index
(180-day default expiry); the snapshot releases add no capability an attacker lacked.
Observation expected: replacing the rolling release's `index.json` and `index.json.minisig` is
not atomic, so a client can see a mismatched pair during publication. A bundle carrying an
older index must not replace a newer stored one.

**A4.9 Rebuild and e2e.** Expect the four solver binaries (`binary_sha256`) bit-identical to
round 2 (macOS host; `gcc:14 --network none`); e2e macOS XFOIL CL 0.7146, AVL CLtot 0.33720;
Linux e2e in `python:3.13-slim --network none`.

**A4.10 Privacy.** Expect no `/Users/` path or account name in committed reports and artifacts.

**A4.11 Regression.** Expect every earlier suite to pass unloosened and the gate to pass with
the two implementer xfails plus my new strict reproducers.

### Part B4: results (measured after Part A4 was committed in `559adbd`)

Host: macOS 27.2 arm64, Apple clang (ld64) and Homebrew GCC 16.2.0; Linux checks offline in the
existing `gcc:14` image (GNU ld 2.44, glibc 2.41) and `python:3.13-slim`, `--network none`,
containers named `af-r4-*` and removed by `--rm`. lld 22.1.8 came from the `ziglang` 0.17.1
wheel unpacked in a scratch directory and mounted read-only (nothing installed); gold is not in
`gcc:14`'s binutils 2.44 and mold is not on the host, so neither was run. Tests:
`tests/verify_components_r4_{link,licence,store_service}.py`. Scripts:
`validation/scripts/verify_components_r4_{gnu_links.py,elf_audit.sh,lld.sh,mutations.py}`.
Mutation results: `validation/reports/components-verification-r4-mutations.json`. Throwaway
keys only: the test helpers' (pytest temp directories) and `sign_test.py`'s (generated in
memory; only the public trust root is written, into `.tools/`, which is ignored).

#### B4.1 Pass/fail by area

| Area (brief item) | Result | Evidence |
|---|---|---|
| R3-L1 `-force_load`, `-all_load`, `--whole-archive` | **PASS** | real links (ld64; GNU ld in `gcc:14`): undeclared `libfoo.a` linked (main exits 7), refused "loaded by the linker, per its map" |
| R3-L1 LTO | **PASS** | `clang -flto` bitcode archive (ld64) and `gcc -flto` + `gcc-ar` (GNU): the map lists `libfoo.a(foo.o)`; refused |
| R3-L1 nested `@file` | **PASS** | driver `@outer.rsp` holding `@inner.rsp`: refused by both layers, both linkers |
| R3-L1 `-map`/`-Map` overrides | **PASS (fail-closed)** | an earlier `-Wl,-map,/dev/null` / `-Wl,-Map=/dev/null`: both linkers honour the last option, which is `ccwrap`'s, so the map is checked; a GCC spec appending `-Map=/dev/null` after it: no map at `ccwrap`'s path, refused "missing or not understood" |
| R3-L1 other linkers | **PASS (fail-closed)** | real lld 22.1.8 (`gcc -fuse-ld=lld` through `ccwrap`): its map (`VMA LMA Size Align Out In Symbol`) is "not understood" and refused, also when the arguments name no archive. gold, mold: not available (above) |
| R3-L1 unreadable / truncated map | **GNU PASS; ld64 FAIL — R4-L3 (Low)** | empty, directory, binary garbage and lld maps refused; a GNU map cut anywhere before "Memory Configuration" refused. A real ld64 map cut inside `# Object files:` is accepted with the archives after the cut unseen; two link records naming one map file are accepted |
| R3-L1 archive named like an object | **PASS** | `main.o vendor.o` (an `ar` archive): map line `vendor.o(foo.o)` refused, both linkers |
| R3-L1 link classification | **FAIL — R4-L1 (Medium)** | real links with `-Xlinker -S` (ld64 and GNU), `-Xlinker -E`, `-Xlinker -M` and `-dumpbase app` (GNU), `-dumpdir aux/` (Homebrew GCC on ld64; GNU): undeclared code in the program (exit 7, `nm` shows `foo`), check **accepted** with `link_lines: 1` (the clean link only) |
| R3-L1 map parsing | **FAIL — R4-L2 (Low)** | archive member `x(1).o` brought in by `clang --config` (ld64) or a GCC `-specs` file (GNU): the linker lists `libfoo.a(x(1).o)`, the parser drops it, check **accepted** with the code linked. The same route with an ordinary member name is refused by the map (the map layer works) |
| R3-L1 GNU argument layer | **FAIL — R4-L4 (Low, false refusal)** | `gcc other.c -o app` (compile and link in one call, no archive) refused: "other.c: linker script text 'int' outside INPUT/GROUP". Fail-closed, but a recipe that links sources directly cannot pass on Linux |
| `libemutls_w.a` / `libgcc_eh.a` | **PASS** | my rebuilds' maps: macOS `libPlt_gDP.a`, (AVL `libeispack.a`), `libemutls_w.a`, `libgcc.a`, `libgfortran.a`, `libquadmath.a`; Linux `libPlt_gDP.a`, (AVL `libeispack.a`), `libgcc.a`, `libgcc_eh.a`, `libgfortran.a`, as reported. In the shipped GCC 16.2.0 and 14.4.0 source tarballs, `libemutls_w.a` is built from `emutls.c` (`libgcc/config/t-darwin`) and `libgcc_eh.a` from `LIB2ADDEH` (`unwind-dw2.c`, `unwind-dw2-fde-dip.c`, `unwind-sjlj.c`, `unwind-c.c`, `emutls.c`; `libgcc/Makefile.in`); every one of those files carries the GPL-3.0-or-later header with the GCC Runtime Library Exception. The payloads' libgcc entry (`lib(gcc\|gcc_eh\|emutls_w)\.a`, `COPYING3`, `COPYING.RUNTIME`, both shipped) covers them |
| R3-B1 `DT_AUDIT`/`DT_DEPAUDIT` | **PASS** | real ld.so (glibc 2.41): `$ORIGIN/libaud.so`, `${ORIGIN}/…` and `::$ORIGIN/libaud.so:` load the bundled module (exit 98; the planted `./$ORIGIN/libaud.so` is not used), so the A4.2 hypothesis holds and no cwd-relative load is hidden; a relative `bin/libaud.so` loads from the cwd (exit 97) and binscan reports it; a bare name with a `$ORIGIN` run path loads the bundled module and binscan accepts it. binscan is stricter than needed: it reports the `$ORIGIN/…` forms "by path" and an all-empty list `:` (glibc loads nothing) as "needs :" (both false positives, harmless) |
| R3-S1 thousands of global headers | **PASS** | 2 048 members, each after 8 × 1 MiB global headers with new keys (16 GiB of headers, 3.4 MB `.tar.xz`): extracted in 22 s, peak RSS 61 MiB (control 36 MiB) |
| R3-S1 fields | **PASS** | global `path`/`size`/`linkpath`/`uid`/`mtime`/`GNU.sparse.size` refused (implementer's test; `gid`, `uname`, `gname` are in the same `tarfile.PAX_FIELDS` set). `hdrcharset` in a global header is discarded; tarfile is then never told of it, so the checks and the extraction both see the same `TarInfo` and nothing can differ between them. Member-level pruning runs after `tarfile` applied the fields |
| R3-S2 `install_id` | **PASS** | verifier stress test at 30 s (8 processes): passes; a modified tree whose record's `install_id` is rewritten after every check: re-checked exactly 3 times, `modified` reported; a legacy record without `install_id`: `modified` reported |
| R3-L2 SPDX | **PASS**, one gap **R4-L5 (Low)** | `A OR B AND C` → `A OR (B AND C)`; parentheses, `WITH`, `LicenseRef`/`DocumentRef` parsed; `MIT WITH`, `WITH MIT`, double `WITH`, unbalanced parentheses, trailing `AND`, lower-case `and` → not an expression (refused); an id differing in case and a `WITH` dropped → reported (fail closed). **But** `program_licence` = the whole expression, `BSD AND GPL`, or `GPL OR BSD` exempts BSD: no problem with no LAPACK-style entry |
| R3-L2 kept `order` xfail | **argument correct; rewrite** | see B4.4 |
| R3-W1 CasADi pairing | **PASS** | binscan on the real casadi plugins (casadi 3.8.2 in this `.venv`; plugin files `*.3.7.dylib`): 26 findings, all excepted, each vendor plugin paired with exactly its library (MOSEK `libmosek64`, Xpress `libxprs`, MA27 `libhsl`, CCOPT and MadNLP `libMad`, CONOPT `libconopt.4`, KNITRO `libknitro`, SNOPT `libsnopt7`; MATLAB bridge four libraries); IPOPT, OSQP, cross-pairs (KNITRO→`libipopt`, MOSEK→`libxprs`, CCOPT→`libknitro`), other version suffixes, sub-directories and absolute paths not excepted |
| Update bound to the plan | **PASS**; observation | republished index after `update()` compared the plan but before `install()` takes the lock → `ConflictError`, nothing installed; the update installed meanwhile by another manager → `ConflictError`. Observation: with two updates confirmed together, a change affecting only the second gives 409 after the first was installed |
| Update observation xfail | **rewrite** | see B4.4 |
| GitHub Releases URL forms, plan, hosting check | **PASS** | official layout from my rebuilds (`make_index --version 3 --keyset-version 2`): source `aeroforge-official`, every hosted artifact `https://github.com/bradwasf/aeroforge/releases/download/components-<id>-<version>-r<rev>/<name>`, signature resolving to `<url>.minisig`; `release-plan.json`: 5 releases, each component release lists every hosted artifact and its `.minisig` once, `components-index` (replaced) and `components-index-v3` (kept) hold `index.json`, `.minisig`, `keyset-2.json` and its `.minisig`. `check_release` without `--test` (only the production-keyset check bypassed to reach it): official layout exit 0; the `--test` layout refused per artifact because it is not the expected GitHub Releases asset URL |
| GitHub Releases trust unchanged | **PASS** | `fetch.py`, `keysets.py`, `signing.py`, `model.py`, `publish.py` unchanged in round 3; an install whose artifacts are served at `/releases/download/<tag>/<name>` with signatures only next to them succeeds, and a substituted asset there is refused; the client reads the keyset from the packaged file or `--trust-root` only; no token, `Authorization` header or secret key is read by `aeroforge.components` |
| GitHub Releases nothing published | **PASS** | `gh release list`: none; `git ls-remote --tags origin`: no tags; workflow runs only CI, Security, Dependabot and Dependency Graph; repository private |
| GitHub Releases rollback | **PASS**; residual by design | rollback state is keyed by the signed `source`, so a mirror under another source id serving the signed v1 (what `components-index-v1` holds) is refused "older"; removing both sources and re-adding the official id pointed at the old copy: still refused, stored index stays v2. A new store accepts an unexpired older index (B4.5) |
| Rebuild reproducibility | **PASS** | XFOIL and AVL, macOS host and `gcc:14 --network none`: `binary_sha256` identical to round 2 (`0a0f8eb`) and round 3 for all four (`ac5bcd19…`, `8b60a41a…`, `ab131ca7…`, `2161af01…`). Payload and source artifact hashes differ from the committed fragments (B4.5, O1) |
| e2e | **PASS** | macOS over HTTPS (`components_e2e.py` on my test release): XFOIL CL **0.7146** (6 iterations, rms 1.564e-06), AVL CLtot **0.33720**, offline bundle import and verify, removal without residue. Linux in `python:3.13-slim` (glibc 2.41) `--network none`, its four wheels downloaded beforehand and checked against `uv.lock`: same numbers, all steps ok. NeuralFoil was not rebuilt (its wheel set needs downloads; its code and fragments are unchanged since round 3) |
| Privacy | **PASS** | `git grep` over HEAD: the account name appears nowhere; `/Users/` only in upstream CI paths quoted as evidence (`/Users/runner/…` in Pillow and debugpy) and test fixtures; the six rebuilt payload and source artifacts, decompressed, contain neither |
| Regression | **PASS** | mutation check 13/13 real (B4.6); full gate green (B4.8) |

#### B4.2 Defects (each a strict xfail, checked with `--runxfail` to fail for its stated reason)

| ID | Severity | Defect | Reproducer | New / pre-existing |
|---|---|---|---|---|
| R4-L1 | Medium | `ccwrap` and `linkcheck.is_link` decide "not a link" when `-c`, `-E`, `-S`, `-M`, `-MM` or any `-dump*`/`-print-*` word appears anywhere in the argument list, without parsing option values. `-Xlinker -S` (ld64 and GNU: strip debug info), `-Xlinker -E` and `-Xlinker -M` (GNU), `-dumpdir DIR` and `-dumpbase NAME` (GCC options that do link) therefore turn a real link into a "compile": `ccwrap` asks for no map and the argument layer skips the line. With any other link recorded, an undeclared archive passes; with `require_maps=True` too | `verify_components_r4_link.py::test_a_link_with_these_options_is_still_a_link` (5), `…::test_ld64_link_with_xlinker_s_is_checked`, `…::test_ld64_link_with_dumpdir_is_checked` (real links); GNU: `verify_components_r4_gnu_links.py` cases `xlinker_S`, `xlinker_E`, `xlinker_M`, `dumpdir`, `dumpbase` | pre-existing classification (round 2's check had it), now also bypasses the round-3 map layer |
| R4-L2 | Low | `map_archives` requires the member name (both linkers) and the GNU archive path to contain no parenthesis (`\(([^()]+)\)$`, `[^(]*?`). A member named `x(1).o` (legal in `ar`) or a directory `build(1)` drops the archive from the parsed list; with an archive the argument layer cannot see (clang `--config`, GCC `-specs`), undeclared code links and both layers pass | `…r4_link.py::test_member_names_with_parentheses_keep_their_archive` (2, real map text), `…::test_gnu_archive_path_with_a_parenthesis_is_kept`, `…::test_ld64_real_link_member_with_parentheses_through_a_config_file`; GNU: `…gnu_links.py` `paren_member_specs` | new (round-3 map parser) |
| R4-L3 | Low | Map integrity is not checked: an ld64 map cut inside `# Object files:` (the header comes first) is accepted with the archives after the cut unseen; and two link records may name the same map file, while `ccwrap` names maps `$AEROFORGE_ARGLOG.$$.map` by PID, which the OS reuses in a long build, so a later link's map silently stands in for an earlier one's | `…r4_link.py::test_truncated_ld64_map_is_refused`, `…::test_two_links_cannot_share_one_map` | new |
| R4-L4 | Low | On GNU ld the argument layer reads every text input as an implicit linker script, so a source file on a link line (`gcc other.c -o app`, `gfortran prog.f90 -o prog`) is refused although no archive is involved. Fail-closed (no wrong acceptance), but it blocks any Linux recipe that compiles and links in one call | `…r4_link.py::test_gnu_link_line_with_a_source_file_is_accepted` (C, Fortran); GNU real link: `…gnu_links.py` `source_on_link_line` | new |
| R4-L5 | Low | `program_licence` need only have its ids inside the expression, so it may be the whole expression, an `AND` with a third-party licence or an `OR` naming one; every licence it names then needs no notice entry, and the R2-L1 rule (AVL's LAPACK BSD-3-Clause) passes with no LAPACK entry. Nothing ties it to the definition's own licence either | `verify_components_r4_licence.py::test_program_licence_cannot_exempt_third_party_licences` (3) | new |

#### B4.3 Hypotheses refuted or confirmed by measurement
- glibc does expand `$ORIGIN` in `DT_AUDIT` lists (A4.2): confirmed; no cwd-relative load hides
  behind binscan's handling (binscan refuses those forms outright).
- ld64 LTO archives appear in the map like any member (A4.1, least certain): confirmed.
- Both linkers honour the last `-map`/`-Map` (A4.1): confirmed; `ccwrap`'s comes last.
- The R4-L1, R4-L2 and R4-L3 gaps predicted in A4.1: confirmed. R4-L4 and R4-L5's `OR` form
  were not foreseen.

#### B4.4 The two xfails the implementer kept or added
- **R3-L2 `order` (kept strict xfail).** The implementer's argument is **correct**. The
  round-3 non-xfail test requires `GPL AND BSD` with a BSD entry to give no coverage problem,
  and `order` requires `BSD AND GPL` with a GPL entry to report BSD. The two inputs are mirror
  images, so with only an expression and entries, no rule can satisfy both unless it knows
  which licence is the program's own. But the xfail should **not be kept**. The defect it pinned
  (a first term never checked) is fixed. A manifest without `program_licence` is now refused
  outright, and with it named BSD is reported
  (`verify_components_r4_licence.py::test_order_case_under_the_program_licence_rule` passes both
  halves). A strict xfail that no correct fix can turn into a pass reads as an open defect in
  every gate count. **Recommendation:** rewrite the `order` case to the new rule (pass
  `program_licence` to `_notice_problems`, or assert the "is not named" refusal) and drop the
  marker. Make `_notice_problems` keep that refusal visible too: today it filters to "has no
  notice entry" messages, which is why the mirror-image test still passes without
  `program_licence`.
- **`test_update_confirmation_displays_no_plan` (new strict xfail).** It fails by design now
  that update is plan-bound, so the marker is honest. But it pins superseded behaviour
  inverted: it would only "pass" (and fail the gate as XPASS) if someone removed the binding,
  and the implementer's `test_update_is_bound_to_the_confirmed_plan` already guards that
  directly (mutation-checked real here). **Recommendation:** rewrite it to assert the new
  behaviour (the prompt shows the plan and its digest), as round 2 did for tests that asserted a
  defect, and drop the marker.

#### B4.5 Observations (not defects)
- **O1 Stale fragments.** Commit `7923654` changed a comment in `scripts/components/binscan.py`
  after the fragments were built in `2e63fa4`. Every committed solver fragment therefore records
  binscan.py `3cc37e4d…`, while HEAD's is `75fa7610…`. Rebuilding at HEAD gives the same binaries
  but different payload and source artifacts (they carry the build scripts), so a release built
  from HEAD does not match the committed fragments. Regenerate them before release. A test that
  compares each fragment's recorded build-script hashes with HEAD would catch this.
- **O2 Partial update.** A multi-component update confirmed as one plan can be partly applied
  before a 409 (measured: the first component installed, the second refused). Each installed
  step was in the confirmed plan, so nothing unconfirmed runs; the 409 response does not say
  what was already done.
- **O3 Rollback residuals (by design).** A store with no index state accepts any unexpired
  signed index, including an old `components-index-v<N>` snapshot (default expiry 180 days).
  The snapshots give an attacker nothing new, since any old index can be kept by anyone. The
  rolling release replaces `index.json` and `index.json.minisig` as two separate assets, and
  `release-plan.json` does not order them. A client that refreshes mid-publication can
  therefore see a mismatched pair: a signature failure, which is silent in the update check and
  an error in `sources refresh`. Upload the new `.minisig` together with the index, or document
  the window.
- **O4 Pax CPU.** Metadata bytes are not counted against `max_bytes`. Global headers made of
  minimal records cost 0.06 s per MiB here (`x` headers, parsed by `tarfile` itself: 0.09 s per
  MiB), i.e. 0.46 s per member at 8 × 1 MiB, from about 1.6 KB of `.tar.xz` per member. Bounded
  only by `max_files` (200 000): about 25 h of CPU from a ~320 MB bundle, or 31 min from 6.6 MB.
  This is a pre-existing class, and the round-3 code is the cheaper path. Counting metadata
  bytes into the archive budget would bound it.
- **O5 binscan audit nits.** `$ORIGIN/…` audit modules are refused although ld.so resolves them
  inside the payload, and an all-empty list `:` is reported as "needs :". Both are fail-closed.
- **O6 Binary-to-link tie (code reading, as expected in A4.1).** `build_solver` checks the
  links in the log; it does not check that the shipped program is the `-o` output of a
  recorded, mapped link. A recipe that links the program with a hard-coded compiler (not
  `$FC`/`$CC`) bypasses `ccwrap`, and only "no link step was recorded" (zero links) is caught.
  The current recipes use `$FC`/`$CC`. Recording each link's `-o` and requiring the shipped
  binary to be one of them would close this.
- **O7 Environment.** `uv sync` here picked a uv-managed CPython 3.13.18 that lives in another
  worktree's cache (`.worktrees/desktop/desktop/.cache/python/…`). It worked, but the venv
  depends on that directory.

#### B4.6 Mutation check (independent of the implementer's script)
`validation/scripts/verify_components_r4_mutations.py` →
`validation/reports/components-verification-r4-mutations.json`. 13 mutations, each reverting
one round-3 fix: the map layer, the map requirement, archive-by-content (argument layer), the
audit tags, the global-header handling (alone, and with pruning), `install_id`, exact SPDX ids,
`program_licence` ⊆ expression, the W1 pattern (the round-2 pattern restored), update binding
in the manager and in the service, and the release-asset URL check. **13 of 13 real guards**;
every file was restored byte for byte. My first archive-by-content mutation looked weak. The
guard I had named tests the opposite case (an ELF named `.a`). The real-link tests could not see
it either, because the map layer refuses `vendor.o` on its own. Aimed at the argument-layer-only
guard (`test_argument_forms_without_a_map[named_dot_o-*]`), it is real.

#### B4.7 Status and merge recommendation
- **Status:** the component manager stays **implemented**, not validated. The round-3 fixes
  hold (B4.1, 13/13 mutations real), the binaries rebuild bit-identically and the e2e passes on
  both platforms. But the static-link check, the control the licence enforcement rests on, can
  still be bypassed on real links (R4-L1, R4-L2).
- **Merge: changes requested (small).** Fix **R4-L1** before merge. Classify links by parsing
  option values: skip the argument after `-Xlinker`, `-Xassembler`, `-Xpreprocessor`, `-o`,
  `-MF`, `-MT`, `-MQ`, `-dumpdir` and `-dumpbase`. Treat only `-dumpversion`, `-dumpmachine`,
  `-dumpspecs`, `-dumpfullversion` and `-print-*` as queries. Then turn the R4-L1 xfails into
  plain tests. R4-L2 (allow balanced parentheses in member names and paths, or take the
  member from the last `(`… `)` pair that closes the line) and R4-L3 (require the ld64 map's
  `# Symbols:` section; key maps by a unique name, e.g. `mktemp`, not by `$$`) are a few lines
  each and best fixed together. R4-L4 and R4-L5 may follow. For R4-L5, require
  `program_licence` to be a single licence id, or the definition's own licence. Before release:
  rewrite the two xfails in B4.4 to the new rules, and regenerate the fragments (O1).
- **Dependencies:** #38 depends on no other PR. The web and desktop integration notes in its
  description are follow-up work, not prerequisites.

#### B4.8 Gate
`bash scripts/check.sh` (under the host's shared CPU-job limit) on `a91220f` plus this report and a
two-case addition to `verify_components_r4_gnu_links.py` (not part of the pytest run): **rc 0,
"All checks passed."**

| Step | Result |
|---|---|
| cargo fmt, clippy | clean |
| cargo test | 185 passed, 0 failed, 2 ignored (26 suites) |
| ruff | All checks passed |
| pytest | **714 passed, 3 skipped, 20 xfailed**, 1 warning, 158.8 s |
| cargo deny | advisories, bans, licenses, sources ok |
| Python licences, notices | ok, up to date |
| pip-audit | no known vulnerabilities |

The 20 xfails are the implementer's 2 (B4.4) and my 18 (R4-L1 to R4-L5: 15 in
`verify_components_r4_link.py`, 3 in `verify_components_r4_licence.py`). Each is strict, so a
fix shows up as XPASS and fails the gate until its marker is removed.

## 14. Fix round 4 (resolution of §13)

Merged `origin/verify/components-r4` (f86ad27). **All 18 strict xfails (R4-L1 to R4-L5) now
pass and only their markers were removed** (15 in `verify_components_r4_link.py`, 3 in
`verify_components_r4_licence.py`). The two xfails B4.4 discussed are rewritten to the new rules
and carry no marker:
- `order` (R3-L2) now names the program's licence, as every build writes it, and BSD is
  reported. A new test, `test_order_case_without_program_licence_is_refused`, checks that the
  same input without `program_licence` is refused whichever term comes first. The helper now
  keeps `program_licence` refusals visible.
- `test_update_confirmation_displays_no_plan` became `…_displays_the_plan_and_its_digest`. It
  asserts an empty plan with its digest when nothing is installed, then `fakesolver 1.3.0` and
  the digest of `plan_update()`.

| Defect | Fix | Tests (guards) |
|---|---|---|
| R4-L1 (Medium): links taken for compiles (`-Xlinker -S/-E/-M`, `-dumpdir`, `-dumpbase`) | `ccwrap` and `linkcheck.is_link` share one rule. Option values are skipped (`-o`, `-MF`, `-MT`, `-MQ`, `-dumpdir`, `-dumpbase`, `-dumpbase-ext`, `-specs`, `--config`, `-Xlinker`, any other `-X*`, …). Only `-c/-E/-S/-M/-MM/-fsyntax-only` and the real queries (`-dumpversion`, `-dumpmachine`, `-dumpspecs`, `-dumpfullversion`, `-print-*`, `--version`, `--help`, `-###`) stop a link. Anything that names or may add an input (`-l`, `-Wl,`, an `-X*` value, `@file`, `--config`, `-specs`) makes the call a link, so a call that cannot be classified is checked. `linkcheck` reads driver response files and leaves out a call whose file holds a compile flag; an unreadable file keeps the call a link | verifier 7 (5 classification, 2 real ld64 links) and 5 real GNU ld cases (`verify_components_r4_gnu_links.py` in `gcc:14`: all refused); own: the shell and Python rules agree on 1 981 argument lists, plus 21 link and 19 non-link cases, response-file cases and a real ld64 `-Xlinker -S` link |
| R4-L2: parentheses in member names and GNU paths | The `(` balancing the entry's last `)` opens the member. An entry that cannot be split exactly (unbalanced, or a parenthesis left in the archive's file name) makes the map "not understood" (fail closed). GNU short entries (padded to column 30) are parsed exactly | verifier 4 (2 map texts, GNU path, real ld64 link via `--config`); GNU `paren_member_specs` refused; own split table (12), unsplittable maps, short entries |
| R4-L3: truncated ld64 map, maps keyed by PID | An ld64 map must carry `# Sections:` and `# Symbols:` after the object list and end with a newline; a GNU map must carry `Memory Configuration` after the archive list. `ccwrap` names maps with `mktemp` (10 random characters). A map named by two links is refused, and builds delete the maps after reading them (`delete_maps=True`) | verifier 2; own: 4 cut maps, shared map, unique names and deletion |
| R4-L4: a source file on a GNU link line read as a linker script | Inputs the driver compiles are not linker inputs: by suffix (`.c`, `.f90`, `.F`, `.cpp`, `.s`, …), or every file after `-x LANG` until `-x none`. Their objects appear in the map like any other, so compile-and-link in one call is still fully checked | verifier 2 (C, Fortran); GNU `source_on_link_line` accepted; own: suffixes and `-x`, `-x none` restoring script reading, an archive with another name still judged by content, a real ld64 compile-and-link refused by the map when it pulls an undeclared archive |
| R4-L5: `program_licence` exempting third-party licences | It must be one licence id (with an optional `WITH` exception) that is a top-level operand of the expression; only that id is exempt. There is no positional fallback any more: without it, every licence needs an entry. The definition-level test now requires the same for each solver's `build.program_licence` against the policy expression | verifier 3; own: 6 refused and 5 accepted forms |
| Kept `order` xfail, update observation xfail | Rewritten to the new rules, markers dropped (above) | `verify_components_r3_licence.py`, `verify_components_r3_trust_service.py` |
| O1: stale fragments | Solver and benchmarks fragments rebuilt at the round-4 sources. Solver and dataset fragments now also record their definition file. New gate test `test_fragments_match_the_sources_they_record` (7 fragments): every recorded `scripts/components/*` and `packaging/components/*` SHA-256 must equal the current file, `policy_sha256` must equal the policy (except test-policy builds), and each wheel set's wheels and `runtime_provides` versions must still be in `uv.lock`. The NeuralFoil fragments pass it unchanged (their build scripts and definition did not change) | `test_components_build.py`; the mutation "comment-only edit to binscan.py" (as in 7923654) makes it fail |

**Rebuild.**
- **The four solver binaries are bit-identical** to rounds 2 and 3 (`binary_sha256` `ac5bcd19…`,
  `8b60a41a…`, `ab131ca7…`, `2161af01…`).
- The first round-4 macOS builds recorded recipe commit 2d09d08 and the Linux builds e649fd1:
  `origin/feat/avl-xfoil` moved while they ran, because another session fetched into the shared
  object store. The recipe files are byte-identical; only BUILD.txt and NOTICE.txt name the
  commit, so the shared source artifact differed. The macOS pair was rebuilt at e649fd1, and a
  further macOS rebuild was byte-identical. A build that resolves `--recipe-ref` once to a
  commit and passes that commit to every platform would avoid this. That is not done here.
- `check_release.py --test` on a fresh release directory with the committed policy: every
  artifact ok (NeuralFoil test-policy set: 307 native files, 45 upstream findings accepted by
  4 declared exceptions).

**End to end** (`components_e2e.py`):
- macOS: XFOIL CL 0.7146 (6 iterations, rms 1.564e-06), AVL CLtot 0.33720, NeuralFoil CL 0.8086.
- Linux, in `python:3.13-slim` with `--network none`: XFOIL CL 0.7146, AVL CLtot 0.33720. Its
  wheels came from the host-downloaded directory checked against `uv.lock` in round 3.

**Mutation checks** (all re-run on the round-4 code):
- `components_r4_fix_mutations.py`: **18 of 18 real guards**. It reverts option-value
  skipping, `-dump*` as a query, inputs through options, `ccwrap`'s value skipping, unreadable
  `@file` handling, the balanced split, ambiguous names, GNU short entries, map completeness,
  one map per link, random names, map deletion, source inputs, `-x none`, the single-id and
  top-level rules, the positional fallback, and a comment edit (the fragment gate).
- Round 3: **23 of 23**. One round-3 mutation was retargeted, because `program_licence` is now a
  single leaf.
- Round 2: **21 of 21**.

**Observations of §13 not acted on in this round:**
- O2: a partially applied multi-component update before a 409 runs only confirmed steps, but
  the 409 does not list what was done.
- O3: the rolling release's `index.json`/`.minisig` replacement is not atomic. Upload the new
  `.minisig` with the index, or accept a refresh failing once during publication.
- O4: pax metadata CPU is bounded only by `max_files`.
- O5: binscan refuses `$ORIGIN/…` audit modules (fail-closed false positives).
- O6: nothing ties the shipped binary to a recorded, mapped link. The current recipes use
  `$FC`/`$CC`.
- O7: the verifier's environment note.

These are recorded for the maintainer; none is a defect in the verifier's classification.

## 15. Round-5 verification (focused; `verify/components-r5` from `bedde37`)

Verifier: independent review agent. Own `.venv` (`uv sync --all-extras --all-groups`), nothing
copied from another worktree, the implementer's worktree not read. **Part A5** was written and committed after reading only §13,
§14, the PR's "Fix round 4" section, the catalogue-redistribution, published-licence, and GitHub Releases specifications, and the round-4 diff
(`f86ad27..bedde37`), before any test, build or experiment. Part B5 records measurements.

This is a focused, final-style round. **Blocking** is limited to: (a) an undeclared or
unlicensed library that passes the link/licence checks on a *realistic* build recipe; (b) a
signature, trust or rollback weakness; (c) a regression; (d) a broken gate. Everything else is a
follow-up.

### Part A5: expectations (written before running anything)

**A5.1 R4-L1, shared link classification, realistic flag sets.** Real links through `ccwrap`
with an undeclared archive, then `check_static_links(require_maps=True, delete_maps=True)`:
- ld64 (host clang and Homebrew gfortran) and GNU ld (`gcc:14`, `--network none`), with the
  flag sets that CMake (`-MD -MT … -MF … -o … -c`, link `… -o prog -Wl,-rpath,… libx.a`,
  objects via `@objects1.rsp`), meson (`-MD -MQ … -MF …`, `-Wl,--as-needed`,
  `-Wl,--start-group … -Wl,--end-group`), autotools/libtool (`-o .libs/prog main.o
  ./.libs/libx.a -lm`, `-DPACKAGE_STRING="x 1.0"` with spaces) and the solver recipes
  (Xplot11/XFOIL/AVL Makefiles via `$FC`/`$CC`, `-O -fdefault-real-8 -std=legacy`, `-m64`
  dropped) emit. Also compile-and-link in one call (`cc main.c libx.a`).
- Expect **every link with the undeclared archive refused**, every compile not asked for a
  map, and every link with only declared archives **accepted** (no fail-closed false positive on
  these realistic sets). Expect the shell rule and `linkcheck.is_link` to agree on every logged
  call of a real solver build.

**A5.2 R4-L2/L3 maps.** Real maps from build directories whose paths hold parentheses and
spaces split to the right archive (or fail closed). A truncated map is refused. Map names come
from `mktemp` (10 random characters), and no map file is left after a build. Expect **pass**.

**A5.3 R4-L4.** A source file on a GNU link line is not read as a linker script, and an
undeclared archive in the same compile-and-link call is refused by the map. Expect **pass**.

**A5.4 R4-L5.** `program_licence` must be one id (optional `WITH`) at the top level of the
expression: `A OR B`, `A AND B` as program licence, a nested operand or a missing field are
refused; the solver definitions' real values are accepted. Expect **pass**.

**A5.5 Fragment-hash gate.** Editing any recorded `scripts/components/*` or definition file
(even a comment) or `licenses/policy.toml` makes `test_fragments_match_the_sources_they_record`
fail. Expect **pass**. A file that changes payload bytes but is not recorded (for example the
tar writer in `python/aeroforge/components/`) is not covered: expected **follow-up**, because
`make_index`/`check_release` compare every artifact with its fragment's SHA-256 anyway.

**A5.6 Moving recipe ref.** `build_solver.py` resolves the ref once per build (`git_commit`)
and archives that commit, so one artifact cannot mix commits. Across platform builds, the shared
`*-source.tar.xz` differs when the commits differ. Expect `make_index` to **refuse** fragments
with different recipe commits or different source hashes, and to refuse an artifact whose file
differs from its fragment: no wrongly attributed release artifact. Then it is a **follow-up**
(resolve the ref once per release and pass the commit to every platform build).

**A5.7 Regression.** The four solver binaries rebuild bit-identical to §14
(`ac5bcd19…`, `8b60a41a…`, `ab131ca7…`, `2161af01…`); the macOS and linux/arm64 e2e give the §14
values; the full gate passes with only the documented xfails (expect 0 strict xfails left from
round 4 and any new ones only from defects found here).

### Part B5: measurements

**Verdict: no blocking defect.**
- All seven A5 expectations held on realistic recipes.
- One **Low** finding, R5-L1 (below), is outside the realistic-recipe bar. It is pinned as a
  strict xfail and listed as follow-up F2.

**B5.1 R4-L1 on realistic recipes (holds).**
`validation/scripts/verify_components_r5_links.sh` runs 19 scenarios through `ccwrap`, and
`components_r5_link_judge.py` judges them with `check_static_links(require_maps=True,
delete_maps=True)`. The scenarios are: CMake C (compile with `-MD -MT -MF -o -c`, link with
`-Wl,-rpath`), CMake with `@objects1.rsp`/`@linkLibs.rsp`, meson (`-MD -MQ -MF`,
`--as-needed`/`--start-group` on GNU, `-dead_strip_dylibs` on ld64), autotools/libtool (DEFS with
spaces, `.libs/` relink, `-L/-l` with `-lm`), one-call compile-and-link, `-x c … -x none`,
solver-recipe Fortran (`-O -fdefault-real-8 -std=legacy -J`), `LIBRARY_PATH`, and an
undeclared `-static-libgfortran`. Each runs once with an undeclared archive and once with only
declared ones.

| Linker | Scenarios | As expected | Refused (undeclared) | Shell/Python mismatches | Maps left |
|---|---|---|---|---|---|
| ld64 (host clang 21, Homebrew gfortran 16.2) | 19 | 19 | 10 | 0 | 0 |
| GNU ld (`gcc:14`, `--network none`) | 19 | 19 | 10 | 0 | 0 |

- Every refusal names the undeclared archive **twice**: once from the argument list and once
  "loaded by the linker, per its map".
- There are no false positives on the declared variants.
- Results: `validation/reports/components-verification-r5-links.json`. The ld64 half runs in
  every gate (`tests/verify_components_r5_links.py`).
- The real solver builds were also checked: 40 calls each for XFOIL and 50 each for AVL, on both
  platforms. `ccwrap` asked for a map exactly where `linkcheck.is_link` says "link" (0
  mismatches), and no `arglog.txt.map.*` file was left.
- 29 further driver forms all agree between the shell and Python rules, with the expected verdict:
  `-flto=auto`, `-pie`, `-shared`, `-r`, `-nostdlib`, `-Wl,-z,…`, `-fsanitize`, `--param`,
  `-MD`/`-MMD` at link, `-save-temps`, `-pipe`, `-target`, `-arch`, `-isysroot`,
  `-iframework`, `-install_name`, and the queries and compile-only flags.

**R5-L1 (Low; follow-up F2, strict xfail
`verify_components_r5_links.py::test_mapped_link_with_a_quoted_stop_word_is_still_checked`).**
`ccwrap` classifies the real argv, but it logs the arguments joined with spaces, and `linkcheck`
re-splits them on whitespace.
- **What fails.** A quoted argument that holds a standalone stop word is read as a compile by
  `is_link`. Examples: `-DUSAGE="try --help for usage"`, `-DMSG="use -c here"`. A word next to the closing quote (`--help"`) is not affected.
  - `ccwrap` asked for a map, but `_calls_to_check` skips the call.
  - If the build has another link, nothing is refused. Reproduced on ld64: `libundecl.a` is linked
    (`_und` is in the binary), and `check_static_links` with no declarations accepts the build.
  - With only one link, the build is refused ("no link step was recorded").
- **Why it is not blocking.** It needs a `-D` string value (or a path) with a space-separated `-c`,
  `-E`, `-S`, `-M`, `-MM`, `--help`, `--version` or `-print-*` word on a **link** line. Defines
  normally go only to compile lines. Neither solver recipe does this: the real builds show 0
  shell/Python mismatches over 180 calls. No common build system's generated link line in B5.1
  does it either.
- **Fix.** A logged call with `map=` whose map the linker actually wrote is always checked. This
  keeps the `@file`-holding-`-c` exception: such a map stays the empty `mktemp` file. Then log the
  arguments unambiguously (F2).

**B5.2 R4-L2/L3 maps (holds).**
- `verify_components_r5_map_paths.sh` makes real links of archives in `build (1)/`, `a(b)c/`,
  `sp ace/`, `x)(y/` and `deep/dir (copy)/lib/`, both as a path and as `-L… -l…`. On both linkers
  there is **0 leaks in 20 links**. The balanced split gives the right archive in every case.
- There are 3 fail-closed refusals per linker: a declared archive reached through `-L"dir with
  space"`. The `ccwrap` log joins arguments with spaces, so the `-L` directory is cut at the space
  and the `-l` is "not found". This is a follow-up, not a leak.
- Real maps (ld64: 18 lines; GNU: 509 lines) were cut at every line, with and without the final
  newline: 1 050 cuts and **0 leaks**. Every cut that hides the undeclared archive is "not
  understood" or "incomplete".
- Map names are `arglog.txt.map.` followed by 10 random characters. No map survived any build or
  scenario.

**B5.3 R4-L4 (holds).** On GNU ld, the `cclink_*` and `xlang_*` scenarios put a C source file on
the link line. It is not read as a linker script. The undeclared archive in the same call is
refused through both the argument list and the map. ld64 gives the same result.

**B5.4 R4-L5 (holds).** I checked 16 forms with `binscan.check_notices`:
- **Refused:** `A AND B` or `A OR B` given as `program_licence`; an OR expression; a nested
  operand; a missing field; the third-party id named as the program's licence (GPL is then
  uncovered); a lower-case id; a list; a `WITH` exception that is not in the expression; AVL's
  shape without its LAPACK entry.
- **Accepted:** the real XFOIL and AVL shapes, with their entries.

**B5.5 Fragment-hash gate (holds).** I appended a comment or a space to each file and ran
`test_fragments_match_the_sources_they_record`:

| File | Failing / 7 |
|---|---|
| `scripts/components/ccwrap` | 4 |
| `scripts/components/linkcheck.py` | 4 |
| `scripts/components/binscan.py` | 4 |
| `scripts/components/build_solver.py` | 4 |
| `scripts/components/_common.py` | 7 |
| `scripts/components/build_dataset.py` | 1 |
| `scripts/components/build_wheelset.py` | 2 |
| `licenses/policy.toml` | 6 |
| `packaging/components/avl.json` | 2 |
| `packaging/components/xfoil.json` | 2 |
| `packaging/components/neuralfoil.json` | 2 |
| `packaging/components/aeroforge-benchmarks.json` | 1 |

The policy edit spares only the test-policy build, as designed. The files that are not recorded
still pass: `python/aeroforge/components/publish.py` (the tar writer), `check_release.py` and
`platform-policy.json`. This is a follow-up: `make_index` and `check_release` compare every
artifact with its fragment's SHA-256, so a stale fragment cannot publish other bytes.

**B5.6 Moving recipe ref: no wrongly attributed artifact (follow-up only).**
- `build_solver.py` resolves the ref once (`git_commit`), archives that commit, and writes
  `BUILD.txt` and the fragment from it. One build cannot mix commits.
- Across platforms, `make_index` refuses three cases (`tests/verify_components_r5_release_ref.py`,
  4 tests):
  - fragments that name different recipe commits ("platform builds used different recipe
    commits");
  - fragments that disagree on the shared source artifact's SHA-256;
  - a source artifact overwritten by a later build at another commit ("hash differs from its
    fragment").
- So a moving ref can only make a release fail until every platform is rebuilt at one commit.
  Recommended follow-up: resolve `--recipe-ref` once per release and pass the commit to every
  platform build, or write the source artifact under a commit-qualified work path.

**B5.7 Regression (none).**
- **Rebuild.** All four solver builds (XFOIL and AVL; macOS and `gcc:14` linux/arm64) at
  `origin/feat/avl-xfoil` = `e649fd1` are **bit-identical** to the committed fragments. This
  covers the binaries (`ac5bcd19…`, `8b60a41a…`, `ab131ca7…`, `2161af01…`) and every payload,
  source and GCC artifact.
  - The NeuralFoil wheel sets (both policies) and the benchmarks dataset are bit-identical too.
  - Only `built_at` and ASLR addresses in `ldd` differ. I restored the committed fragments.
- **`check_release.py --test`** on a fresh signed test index (throwaway key) with the committed
  policy: every artifact ok.
- **e2e, macOS.** XFOIL CL 0.7146 (6 iterations, rms 1.564e-06), AVL CLtot 0.33720, NeuralFoil
  CL 0.8086. The offline import verified everything, and removal left nothing.
- **e2e, Linux** (`python:3.13-slim`, `--network none`; the four wheels were downloaded on the
  host and checked against `uv.lock`). XFOIL CL 0.7146, AVL CLtot 0.33720, offline import ok, no
  residue. NeuralFoil takes the guided path, as before.

**Follow-ups (none blocks the merge).**
- F1 (moving ref, B5.6): resolve the recipe ref once per release and pass the commit to every
  platform build. Today a moved ref makes `make_index` refuse until all platforms are rebuilt.
- F2 (**R5-L1**, strict xfail; highest priority of these, about 5 lines): check every logged call
  whose linker map was written, whatever `is_link` says of the re-split line. Also log the
  arguments unambiguously (NUL-separated or shell-quoted), which also ends the fail-closed
  `-L"dir with space"` refusals of B5.2.
- F3 (Ninja response files): Ninja deletes a `rspfile` after the command succeeds. A link through
  a deleted `@file` is then refused as "cannot be read" (fail closed). This does not apply to the
  current Make-based recipes. Copy the response file in `ccwrap`, or record its contents.
- F4 (archive patterns): `libPlt\w*\.a$` and `libeispack\.a$` are not anchored to a path
  component, so `/x/foolibPltz.a` would match. Anchor them as `(^|/)libPlt…`, as the GCC entries
  already are.
- F5 (fragment gate scope, B5.5): also record `python/aeroforge/components/publish.py` and
  `archive.py` (artifact bytes) and `platform-policy.json` (`release_eligible`) in each fragment.
- Carried from §14: O2 (a 409 does not list the steps already done), O3 (index and `.minisig`
  replacement is not atomic), O4 (pax CPU bound), O5 (`$ORIGIN` audit modules refused),
  O6 (nothing ties the shipped binary to a recorded link; the recipes use `$FC`/`$CC`).

**Gate** (`scripts/check.sh` under the host's shared CPU-job limit, at `e4c8ef2`): **exit 0**.

| Step | Result |
|---|---|
| cargo test | all ok |
| ruff | ok |
| pytest | **828 passed, 3 skipped, 1 xfailed**, 1 warning, 182 s |
| cargo deny | advisories, bans, licenses, sources ok |
| Python licences, notices | ok, up to date |
| pip-audit | no known vulnerabilities |

The only xfail is R5-L1 (strict). Every round-4 marker is gone, and its tests pass.

**Status.**
- Fix round 4 holds on realistic recipes, real ld64 and GNU ld links, rebuilds and both e2e runs.
- There is no blocking defect under the round-5 bar (a–d). R5-L1 is a Low robustness gap behind
  an unusual quoted link argument, and it is pinned.
- **Merge-ready: yes.** F1–F5 and R5-L1's fix belong in a follow-up PR.

## 16. Post-merge fix: licence re-judgement instead of a pinned policy hash

After main was merged (`6617050`), the fragment gate failed on all 7 fragments:
`licenses/policy.toml` had changed (matplotlib pip-install acceptance, new allowed ids, `bundling`). An
exact policy SHA-256 makes every unrelated policy edit force a rebuild.

- **Rule.** `policy_sha256` stays as provenance. `scripts/components/licence_recheck.py` re-judges
  each fragment's recorded licence inputs under the current policy, and the gate, `make_index.py`
  and `check_release.py` refuse any change in verdict, expression or reasons ("rebuild the
  fragment"). `check_release.py` re-reads wheel inputs from the shipped wheels, and override
  inputs from the definition the release recorded. `--licence-policy` (test only) substitutes a
  policy file.
- **Verdicts under the merged policy.**
  - XFOIL, AVL (both platforms) and benchmarks: unchanged (no rebuild).
  - NeuralFoil: matplotlib's override now names the DejaVu fonts (`Bitstream-Vera`,
    `LicenseRef-Arev-Fonts`, `LicenseRef-Public-Domain`) and is accepted for pip installation.
    Its `bundling = "needs-review"` keeps it `needs-review` in the component, which AeroForge
    redistributes.
  - The component verdict stays `needs-review` (casadi too), but the expression and the
    matplotlib reasons changed, so both NeuralFoil fragments were rebuilt. They now record their
    wheels' licence inputs, and the test-policy build records `test_accept`.
  - All 18 wheels are byte-identical. Only `wheelset.json` (matplotlib's per-wheel expression)
    and so the `.wheelset.tar` hashes changed. The test-policy verdict stays `accepted`.
- **Tests.** `tests/test_components_licence_recheck.py` (28):
  - an unrelated edit (a new allowed id, an unrelated override, `bundling` on scipy) passes
    every fragment, `make_index` and `check_release`;
  - removing an allowed id a fragment relies on fails the gate helper (each fragment),
    `make_index` and `check_release` (a wheel set and an override dataset);
  - clearing matplotlib's bundling review fails the NeuralFoil fragment;
  - a changed definition fails `check_release`.
  - Six hand mutations, one per rule: all killed.
- **Imports.** `check_release.py`, `make_index.py`, `sign_test.py` and `build_wheelset.py` are
  sorted. The I001 ignore now names only `_common.py`, `build_dataset.py` and
  `build_solver.py`, which the solver and dataset fragments record.

## 17. Round-5 follow-ups (issue #54, `fix/ai-components`)

| Item | Fix | Tests |
|---|---|---|
| R5-L1 / F2 | Every call whose linker map was written (a non-empty map file; `mktemp` creates it empty) is checked, whatever its logged arguments look like. `ccwrap` logs each argument shell-quoted and marks the line `quoting=sh`, so `linkcheck.parse_log` reads back the exact argument list. If an argument, the working directory, `LIBRARY_PATH` or the log path holds a tab or newline, the call stops before the tool runs. Unmarked lines are still split on spaces (hand-written test logs). | `test_mapped_link_with_a_quoted_stop_word_is_still_checked` (the strict xfail, now plain); the map-paths script now gives 20 OK and 0 FAILCLOSED (was 3 for `-L"dir with space"`); `tests/test_components_r5_followups.py`: 28 odd arguments read back exactly, quoted stop words, tab/newline refusals, a tampered line, a legacy line, real ld64 `-L` links with spaces |
| F3 | `ccwrap` copies each response file (`@f`, `-Wl,@f`, `-Xlinker @f`) when the call runs and records `rsp='f' 'copy'`. `linkcheck` reads the copy and deletes it with the maps. A missing file without a copy, a recorded copy that is gone, and a relative copy path are refused. | real ld64 links through a deleted response file in all three forms; the call-time copy wins over a rewritten file |
| F4 | `libPlt\w*\.a$` and `libeispack\.a$` are anchored as `(^|/)…` | every declared pattern starts with `(^|/)`; `/x/foolibPltz.a`, `/x/foolibeispack.a` and `xlibPlt.a` do not match |
| F5 | Every fragment records `publish.py`, `archive.py` and `platform-policy.json` (`_common.ARTIFACT_INPUTS`). The fragment gate also checks `python/aeroforge/components/`. | all 7 fragments |
| F1 | `build_solver.py` resolves the recipe ref once. `--release` builds macOS and then linux-aarch64 at that commit. `--recipe-commit` takes only a full id that names a commit object. | the ref moves between platforms and both builds still get the first commit; 6 malformed ids; a blob id; exclusive options |
| O6 | The built binary must be the output (`-o`) of a checked, mapped link (macOS: before the rpath edit; recorded as `linked_binary_sha256`). Limit: this compares the output file's content when the check runs, so an overwrite of that path after the link is not seen. | a real ld64 link ties; a binary built outside `ccwrap`, an unmapped link and an empty map do not |
| Imports | `_common.py`, `build_dataset.py` and `build_solver.py` are sorted. The I001 ignores are removed. | ruff |

**Rebuild** (offline, from the SHA-checked download cache):
- **AVL and XFOIL**, macOS and `gcc:14` linux/arm64, built with `--release --recipe-commit e649fd1d…`. That is the commit the previous fragments recorded; `origin/feat/avl-xfoil` has since moved to 0622e41.
  - The four binaries are **bit-identical**: `2161af01…`, `8b60a41a…`, `ab131ca7…`, `ac5bcd19…`.
  - The link check finds the same archives and the same declarations.
  - The source artifacts change because they carry the build scripts. The payloads change because NOTICE.txt names the source artifact's hash.
- **Benchmarks** at `404d5b7c…`, the recorded commit; `origin/feat/benchmarks` has since moved to 36181b9. The only difference is `LICENCE-EVIDENCE.json`'s `source_ref`, which is now the commit instead of the ref name.
- **NeuralFoil**, both wheel sets: byte-identical `.wheelset.tar`. The recorded build Python is now 3.13.18 (uv) instead of 3.13.7, and `tree_bytes` grew by 56 bytes.

Component suites (`-k component`): **881 passed, 14 skipped**.

Not done here: O2–O5 (§14).

## 18. Fix round 6 (issues #54 and #89, component builds; `fix/components-r6`)

Already done in #79 (§17) and confirmed here: R5-L1/F2, F1, F3, F4, F5 and the import re-sort.
- `verify_components_r5_links.py::test_mapped_link_with_a_quoted_stop_word_is_still_checked` is a
  plain test and passes for the stated reason: the mapped link is checked and `libundecl` is refused.
- `pyproject.toml` has no I001 per-file ignore, and `ruff check --select I` is clean on
  `scripts/components/`.
- `tests/test_components_r5_followups.py` (50) passes.

| Item | Fix | Tests (`tests/test_components_r6_followups.py`) |
|---|---|---|
| #89 nested response files | `ccwrap` also copies, when the call runs, every response file named inside a copied one (`@f`, `-Wl,…@f…`, `-Xlinker @f`), up to linkcheck's 16 levels. It reads a copy's words with `xargs` and stops at cycles. Builds pass `require_rsp_copies=True`: every response file read at any depth must be a call-time copy, and one without a copy is refused. | a nested file rewritten after the call is judged from its copy (no map, so the argument check alone); all three nested forms, a quoted name with a space and a cycle are copied; build mode refuses a missing nested copy and a missing top-level copy; a real ld64 link through two deleted response files passes with only the declared archive |
| #89 O6 | With a log, `ccwrap` runs the tool as a child rather than exec'ing it. The log line is written after the tool exits, with `status=N`. A link that succeeded also records `out_sha256=` of its `-o` output (`a.out` without one), taken at that moment. `linked_outputs` returns only the logged hashes, so a binary overwritten after its link no longer ties, and neither does a mapped line without a hash. | the logged hash and the stdin/stdout passthrough (fake linker); an overwritten binary is refused by `_tie_binary`; a failed link logs `status=3` and ties nothing; a compile records no hash; a mapped legacy line ties nothing; a real ld64 link ties |
| #89 moved refs | The definitions pin the commits the fragments record: `avl.json`/`xfoil.json` `build.recipe_ref` = e649fd1d…, and `aeroforge-benchmarks.json` `build.source_ref` = 404d5b7c…. Both are on main's history. `build_solver.py` and `build_dataset.py` refuse a definition ref that is not a full commit id. An explicit `--recipe-ref`/`--source-ref` is still resolved once. | definitions equal the fragments' `git_commit`; both commits are ancestors of HEAD; a build without options resolves no ref and builds both platforms at e649fd1; a branch name, `HEAD` or a short id in the definition is refused; the dataset pin |
| #54 O5 | binscan keeps `DT_AUDIT`/`DT_DEPAUDIT` modules apart. A `$ORIGIN/…` or `${ORIGIN}/…` module is judged like a run path: it passes if it stays inside the payload and names a file there. It is reported if it escapes or does not resolve. Real ld.so expands `$ORIGIN` in audit lists (§B4, glibc 2.41). An all-empty list (`:`, `::`) loads nothing. `$ORIGIN` in `DT_NEEDED` is still reported "by path", because only audit lists were measured. | 6 accepted forms; escaping, missing, `$ORIGINX`, relative and absolute paths refused; empty lists; the `DT_NEEDED` control |
| #54 O2 | When an update stops after earlier components of the same call were installed, the error (and so the 409 detail) ends with `already updated by this call: ID OLD -> NEW`, and the exception carries `completed`. An error before any install is unchanged. | the round-4 partial-update scenario; the no-install control |

Each test above fails on the code before this round (25 of 34), except the 9 controls: refusals
that held before and must still hold.

**Not done:**
- **O3** needs a decision (below).
- **O4** is a clear fix: count pax and GNU long-name header bytes against a budget tied to the
  signed installed size. But it edits `python/aeroforge/components/archive.py`, which every
  fragment records (F5), so the cad fragment would need rebuilding too. Its inputs are not cached
  on this host: the cadquery-ocp and vtk wheels and 10 upstream source archives. So it cannot be
  rebuilt offline here.

**Rebuild** (offline, from the SHA-checked download cache; macOS on the host, linux-aarch64 in
`gcc:14` with `--network none`):
- AVL and XFOIL were built with `build_solver.py --solver avl|xfoil --release --docker gcc:14`
  and no ref option, at the pinned e649fd1. All four binaries are **bit-identical**, and
  `linked_binary_sha256` and the static-link check are unchanged:

  | Build | Binary SHA-256 |
  |---|---|
  | AVL macOS | `8b60a41a…` |
  | AVL Linux | `2161af01…` |
  | XFOIL macOS | `ac5bcd19…` |
  | XFOIL Linux | `ab131ca7…` |

  - The new log fields work under dash in `gcc:14`. Every call logged `status=0`, and each
    build's link logged `out_sha256` equal to the shipped binary's hash (Linux AVL:
    `2161af01…`).
  - The recorded recipe files changed: `build_solver.py`, `ccwrap`, `binscan.py`,
    `linkcheck.py` and the definition. So did the source artifacts that carry them, and the
    payloads, because NOTICE.txt names the source artifact's hash.
  - `policy_sha256` (provenance only), `built_at` and `build_seconds` also changed.
- Benchmarks were built at the pinned 404d5b7. The dataset artifact is **byte-identical**. Only
  the recorded `build_dataset.py` and definition hashes, `policy_sha256` and `built_at` changed.
- NeuralFoil (both) and cad: unchanged, since none of the files they record was edited.

## 19. Verifier re-check of §17 and §18 on main d7ba84a

- I am an independent verifier, not the implementer. Worktree `.worktrees/recheck-web-components`,
  branch `verify/recheck-web-components`, at `origin/main` `d7ba84a`, 2026-12-12, macOS 27.2 arm64.
  Its own `.venv` (`uv sync --locked --all-extras --all-groups`); nothing copied.
- Scope: every item of §17 (issue #54, `fix/ai-components`) and §18 (issues #54 and #89,
  `fix/components-r6`), plus a spot re-check of the security core on main (signatures, threshold
  keysets, artifact and index hashes, tar extraction, `verify`).
- New tests: `tests/verify_components_r6_recheck.py`. A confirmed defect is a strict xfail named
  C-R7-n. No product code, build script or fragment was changed, even temporarily. No Docker and
  no network: the `gcc:14` rebuild claims are checked only against the committed fragments.

### 19.1 Expectations (written before running the checks)

| # | Item | Pass criterion |
|---|---|---|
| E1 | §17 R5-L1/F2 | Every argument, including `\r`, `\v`, `\f`, U+2028, NEL, quotes, `$`, backticks and spaces, reads back exactly from a `quoting=sh` line. A tab or newline in an argument stops the call before the tool runs, with no log line. A log path holding a space and a `'` still gives readable copy paths. |
| E2 | §17 F3, §18 #89 nested | A nested response file is copied when the call runs. A nested name that cannot be logged (a newline in a quoted name) or a file that cannot be parsed is refused in build mode (`require_rsp_copies`). ccwrap resolves a nested `@name` against the call's directory, so the driver must resolve it there too: measured with the host's `cc` and GCC 16. |
| E3 | §17 F4 | Every declared `archive` pattern in `packaging/components/*.json` starts with `(^|/)`. |
| E4 | §17 F5 | All 8 committed fragments (7 at §17, plus cad) record `publish.py`, `archive.py` and `platform-policy.json` with their current hashes, and the fragment gate covers `python/aeroforge/components/`. |
| E5 | §17 F1, §18 moved refs | `avl.json`/`xfoil.json` `recipe_ref` and `aeroforge-benchmarks.json` `source_ref` are full commit ids, name commit objects, are ancestors of HEAD and equal every fragment's `git_commit`. |
| E6 | §17 O6, §18 #89 O6 | The tie uses only the hash ccwrap logged at link time. A forged `out_sha256` on a line whose map was not written ties nothing. A Linux fragment's `linked_binary_sha256` equals its `binary_sha256`. On macOS they may differ, because of the later rpath edit. |
| E7 | §18 #54 O5 | `$ORIGIN`/`${ORIGIN}` audit modules pass only if, read lexically, they stay inside the payload and name a file there. `../` escapes, `$ORIGIN//x`, `$LIB`/`$PLATFORM`, malformed `${ORIGIN`, a bare `$ORIGIN`, `$ORIGIN/.` and mixed lists with an absolute entry are refused, and empty entries are ignored. **Risk:** binscan counts symlinks as present, so an in-payload symlink that points outside would pass. That is a hole only if a payload can ship a symlink. |
| E8 | §18 #54 O2 | After a partial update, a typed error names what was already updated and carries `completed`. **Risk:** the note is added only in `except ComponentError`, so an `OSError` such as ENOSPC would lose it. |
| E9 | O3/O4 | Both still open, as §18 says. |
| E10 | Security core | A tampered artifact is refused, also when re-signed with the release key (the hash in the signed index). A tampered index is refused and the stored index is kept. Threshold 2 with one signer, or one key signing twice, is refused. `../`, inner `..`, absolute, drive and backslash names are refused. So are symlinks (also a file through one), hard links (inside or outside), case collisions and a member below a file, with nothing written outside the target. `verify` reports a one-byte change and a deleted file. Existing suites pass. |

### 19.2 Results

**Suites** (each run with 4 pytest workers, `-n 4`, under the host's shared CPU-job limit):
- `uv run pytest -q -n 4 -k component tests`: **953 passed, 17 skipped, 2 xfailed**, EXIT 0. The two xfails are estimation tests whose names contain "component", not component-manager tests. This run was collected before my file existed.
- `uv run pytest -q -n 4 tests/verify_components_*.py tests/test_components*.py -rs`: **970 passed, 5 skipped, 1 xfailed** (C-R7-1). The 5 skips:
  - the rsign oracle is not built in this worktree (3). Building it needs the network, so the independent minisign oracle cross-check did not run here;
  - no local AVL build (1);
  - no built benchmarks artifact (1).
- `tests/verify_components_r6_recheck.py` alone: **54 passed, 1 xfailed** (strict).
- `ruff check` on the new file: clean (I, then RUF100, then the full check). `ruff check --select I scripts/components/`: clean, and `pyproject.toml` has no I001 ignore.

**Per item.**
- **E1 (R5-L1/F2): holds.** All 12 odd arguments read back exactly. A tab or newline exits 2 before `touch` runs, with no log written. A log directory named `it's a dir` gives copy paths that `response_copies` reads back.
- **E2 (F3, #89 nested): holds.**
  - A quoted nested name with a newline gets no copy, and build mode refuses it ("has no call-time copy"). An unparsable nested file is refused ("response file inner.rsp cannot be parsed").
  - **Measured:** Apple clang (`cc`) and Homebrew GCC 16 both resolve a nested `@sub.rsp` inside `dir/top.rsp` against the working directory (`FROMCWD`), not `dir/`. That matches what ccwrap copies.
  - The linker map stays the primary check. A rewrite between ccwrap's copy and the tool's read is caught by the map, not by the argument cross-check (inherent; Info).
- **E3 (F4): holds.** All 10 archive patterns in avl/xfoil start with `(^|/)`.
- **E4 (F5): holds.** All 8 fragments record the three inputs with their current SHA-256. `test_fragments_match_the_sources_they_record` covers `python/aeroforge/components/`.
- **E5 (F1, moved refs): holds.**
  - `e649fd1d…` and `404d5b7c…` are commit objects and ancestors of HEAD.
  - avl/xfoil (both platforms) record `git_commit` e649fd1d…, and benchmarks records 404d5b7c….
  - `_check_commit` requires 40 lowercase hex digits and `git cat-file -t` = `commit`.
- **E6 (O6): holds.**
  - `linked_outputs` ignores a forged `out_sha256` on a line whose map is empty.
  - Linux AVL and XFOIL record `linked_binary_sha256` = `binary_sha256` (`2161af01…`, `ab131ca7…`).
  - macOS records the pre-edit link hash (`0892e3d8…`/`989ff459…` against shipped `8b60a41a…`/`ac5bcd19…`), as §17 states.
  - The shipped binary SHAs equal those in §17 and §18.
  - I could not check the build logs themselves: they are not committed, and Docker was not used.
  - **Residual (by design, Info):** the recipe can write to `$AEROFORGE_ARGLOG`. A deliberately hostile recipe could append a forged mapped line with a fake map. The check guards against accidental undeclared static archives, not against a malicious recipe.
- **E7 (O5): holds; the risk is not reachable.**
  - All 12 hostile audit lists are refused with the expected reason, and the 4 bundled forms pass.
  - binscan does accept `$ORIGIN/../lib/libaud.so` when `lib/libaud.so` is a symlink to a file outside the payload (lexical check). However, `publish.make_tar_xz` refuses it ("symlink in component tree"), and `extract_tar` refuses every link member. So no installable payload can carry one.
  - Info: a `DT_NEEDED` string that is identical to an audit module is judged by the audit rule, so it is accepted when inside the payload. §18 says "$ORIGIN in DT_NEEDED is still reported" only for strings that are not also audit entries. This is not a hole: glibc expands `$ORIGIN` in `DT_NEEDED` as well, and the file is inside the payload.
- **E8 (O2): partially fixed.**
  - A typed error during the second update's extraction gives "…; already updated by this call: ID OLD -> NEW" and `completed` (passes).
  - **C-R7-1 (Low):** `OSError(ENOSPC)` raised from the second extraction propagates with neither the note nor `completed`. `_install_locked` re-raises any `BaseException`, and `update` adds the note only in `except ComponentError`.
  - By reading `service_api._run`, which maps only `PermissionError` and `ComponentError`, that update answers 500 rather than a 409 naming the completed steps.
  - A full disk is the most likely way a multi-component update stops part-way. Strict xfail: `test_r7_o2_a_full_disk_after_a_partial_update_names_what_was_updated`.
- **E9: as stated.** O4 is unchanged: metadata bytes are not counted against `max_bytes`. The bound is `MAX_META_BYTES` (1 MiB) × 8 headers per member × `DEFAULT_MAX_FILES` (200 000), which is CPU and memory churn, not disk. O3 is unchanged. Doc nit: §18 says "O3 needs a decision (below)", but nothing follows below.
- **E10 (security core): holds.**
  - A flipped artifact byte is refused (`VerificationError`). Re-signed with the release key, it is still refused by the signed index hash. Nothing is installed and no object is left.
  - A tampered index gives `SignatureError`, and the available list is unchanged.
  - Threshold 2: one signer is refused, the same key twice is refused, and two keys pass (control).
  - All 11 unsafe tar layouts are refused, with nothing outside the target and no symlink created.
  - `verify` gives `modified` for a same-size one-byte change and for a deleted file.

### 19.3 Verdicts

| Item | Verdict | Evidence |
|---|---|---|
| §17 R5-L1/F2 quoted log, tab/newline refusal | **fixed** | E1; `verify_components_r5_links` quoted stop-word test passes |
| §17 F3 response-file copies | **fixed** | E2; r5 follow-ups pass |
| §17 F4 anchored patterns | **fixed** | E3 |
| §17 F5 artifact inputs recorded, gate covers `python/aeroforge/components/` | **fixed** | E4 (8 of 8 fragments) |
| §17 F1 ref resolved once, full commit ids | **fixed** | E5; r5 follow-ups pass |
| §17 O6 binary tied to a checked link | **fixed** (superseded by §18's logged hash) | E6 |
| §17 imports | **fixed** | ruff I clean; no I001 ignore |
| §18 #89 nested response files, `require_rsp_copies`, cycles | **fixed** | E2; r6 follow-ups pass |
| §18 #89 O6 `status=`/`out_sha256`, overwritten binary refused | **fixed** | E6; r6 follow-ups pass |
| §18 #89 moved refs pinned | **fixed** | E5 |
| §18 #54 O5 `$ORIGIN` audit modules | **fixed** | E7 (two Info notes) |
| §18 #54 O2 partial-update note | **partially fixed** | E8, **C-R7-1** (Low) |
| O3, O4 | **not done** (as declared) | E9 |
| Security core on main | **holds** | E10, 970 passed |

### 19.4 Defects

| ID | Severity | Where | What | Fix (suggested) | Test |
|---|---|---|---|---|---|
| C-R7-1 | Low | `manager.update` (`except ComponentError`) | An `OSError` (ENOSPC, EIO, EACCES) during a later component of a multi-component update loses the "already updated by this call" note and `completed`. The service then answers 500 instead of a 409 naming the done steps. | Catch `Exception` in `update` to attach the note (or wrap `OSError` raised by install in a `ComponentError`) | `test_r7_o2_a_full_disk_…` (strict xfail) |
| — | Info | `docs/modules/components.md` line 5 | Still says the fixes are "pending re-verification" (stale since rounds 4 and 5 and this round) | Update the status line | — |
| — | Info | §18 | "O3 needs a decision (below)": no decision text follows | Add the text or drop "(below)" | — |
| — | Info | `binscan.scan` | `$ORIGIN` paths are judged lexically and count symlinks as present. This is not reachable, because the writer and extractor refuse symlinks. | Optionally treat a symlink as not present | `test_r7_a_symlink_…` |

**No blocking defect.** No hole was found in signature verification, threshold keysets, artifact and index hash checks, or tar path, symlink or hard-link handling.

### 19.5 Status recommendation

**implemented**, and **not** numerically verified or benchmark validated. Those classes concern numerical results, which a component manager does not produce. The build-time checks (ccwrap, linkcheck, binscan) and the install-time security core have now been independently verified over five rounds plus this one, and every §17/§18 claim holds except C-R7-1 (Low, non-blocking).
- The two §18 items still open by declaration (O3, O4) and C-R7-1 should be tracked as issues.
- The rsign oracle cross-check did not run in this worktree.
- I recommend that the maintainer record the module as "implemented, independently verified (round
  7)", without a higher class.

### 19.6 Hygiene

- Every pytest run used 4 pytest workers and 4 slots of the host's shared CPU-job limit.
- Scratch probes ran in the session scratchpad. The HTTPS test servers ran in-process on 127.0.0.1 with ephemeral ports.
- No Docker, no network, no git state change by me, and no process left behind (`pgrep -fl recheck-web-components` is empty for my processes).
- Changed files: this section, one pointer line in `components-verification.md`, and `tests/verify_components_r6_recheck.py` (new).

## 20. Implementer resolution of C-R7-1 (`fix/web-round-11`)

- **Root cause:** `manager.update` attached O2's "already updated by this call" note and
  `completed` only in `except ComponentError`. An `OSError` (a full disk while the second
  component is extracted) propagated without them. The components HTTP router mapped only
  `ComponentError`, so it answered 500.
- **Fix:** `update` catches `(ComponentError, OSError)` and attaches `completed` to both. For an
  `OSError` with a `strerror`, the note is appended to `strerror`, so the type, the errno and
  `str(e)` stay intact. Otherwise it is appended to `args[0]`, as before. The components router
  maps any other `OSError` to **409**, with its type and `strerror` only (no path).
- **Tests:** the strict-xfail marker on
  `test_r7_o2_a_full_disk_after_a_partial_update_names_what_was_updated` was removed; its body is
  unchanged. `tests/verify_components_r6_recheck.py`: **55 passed**. New:
  `test_c_r7_1_an_oserror_from_a_component_action_is_a_409_without_a_path`
  (`tests/test_web_r11_fixes.py`).
