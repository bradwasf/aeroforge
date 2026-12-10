# Validation report: component manager (T23)

Branch `feat/component-manager`, 2026-12-10. Module status claimed: **implemented**. Verified
once independently (`validation/reports/components-verification.md`, verdict "merge after
fixes"); this report includes the fix round (§7), which awaits re-verification. Design:
`docs/design/component-manager.md`; decisions D-036 to D-040 (amendments proposed in §8; the
decision log is local-only and is not edited on this branch).

Host: macOS 27.2.1 arm64 (Darwin 27.2.0), CPython 3.13.7, Homebrew GCC 16.2.0, Docker 29.10.1
(linux/arm64 containers). All numbers below were measured on this host on 2026-12-10.

## 1. Automated tests

`uv run pytest -q tests/test_components_*.py tests/verify_components_*.py`: **292 passed, 0
skipped, 0 xfailed** (195 implementer tests, 97 verifier tests with every strict xfail marker
removed; the rsign2 oracle was present in `.tools/oracles/bin`). Full gate: see §9.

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
| Variants | `su2-mpi` installs its `openmpi` dependency; serial and MPI variants side by side; `info` reports the variant; code and schema reject the same malformed variants; one `(family, name)` cannot be claimed by two ids | `test_components_relocation.py` (3) |
| Build scripts and catalogue | `filter_wheel` removes paths and keeps RECORD valid for `installer`; missing exclude fails; glibc floor; `sign_test` path guard; committed catalogue assembles, parses and matches the schema; GPL platforms have toolchain sources; recorded verdicts still follow from the policy; NeuralFoil exclusions | `test_components_build.py` (15) |

## 2. Catalogue builds (measured)

| Artifact | Bytes | Installed bytes | Facts |
|---|---|---|---|
| `xfoil-6.99.0-r1-macos-aarch64.tar.xz` | 403 384 | 1 207 212 | `otool -L`: libSystem only; Homebrew `LC_RPATH`s deleted, ad-hoc re-signed; relocation scan clean; macOS floor 26.0 (binary minos 15.0; Homebrew libgfortran.a/libquadmath.a minos 26.0) → **above policy 15.0, `release_eligible: false`**; static: Xplot11, libgfortran, libgcc, libquadmath (link-line check); `NOTICES.json`, `licences/gcc/` |
| `xfoil-6.99.0-r1-linux-aarch64.tar.xz` | 478 324 | 1 403 636 | `ldd`: libm, libc, loader; no run path; glibc floor 2.38 (scan: highest `GLIBC_2.38`) → **above policy 2.35, `release_eligible: false`**; gcc:14 (GCC 14.4.0); static: Xplot11, libgfortran, libgcc |
| `xfoil-6.99.0-r1-source.tar.xz` | 4 514 284 | — | upstream xfoil6.99.tgz (SHA-256 verified), recipe from `origin/feat/avl-xfoil`, build scripts (incl. `ccwrap`), BUILD.txt |
| `avl-3.52.0-r1-macos-aarch64.tar.xz` | 407 844 | 1 228 048 | as XFOIL; static also EISPACK (`libeispack.a`) |
| `avl-3.52.0-r1-linux-aarch64.tar.xz` | 482 288 | 1 408 016 | as XFOIL; static also EISPACK |
| `avl-3.52.0-r1-source.tar.xz` | 1 793 312 | — | as XFOIL |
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
| install neuralfoil (test-policy build) | ok, 4.4 s, 6 383 files | skipped: no artifact for linux-aarch64 (guided path) |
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

The test release now contains payloads that are above the platform policy (§7, D5), so it is
made with `make_index.py --test` and checked with `check_release.py --test --platform-policy
.tools/components-build/test-platform-policy.json` (a local file allowing macOS 26.0 and glibc
2.38, never committed; `check_release.py` refuses a non-committed policy without `--test`).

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
  name rules; there are no Windows artifacts.
- macOS x86_64, Linux x86_64: no artifacts built.
- Production keys, hosting and T21 pre-seeding: open items (design §13).
- JSBSim: not built or verified; not in the catalogue.

## 7. Fix round after independent verification

Verification: `validation/reports/components-verification.md` (merged from
`origin/verify/component-manager` at 6fc0383). Every strict xfail in `tests/verify_components_*.py`
now passes and only its marker was removed. One verifier test,
`verify_components_licence.py::test_dependency_terms_are_accepted_by_the_dependants_flag`, pinned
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
| T22-05 D5 floor above the app's minimum | `packaging/components/platform-policy.json` (macOS 15.0 from T21 `minimumSystemVersion`, glibc 2.35 from T21's ubuntu-22.04 runners); `build_solver.py` (default `--macos-min 15.0`; `--allow-floor-above-policy` marks local builds `release_eligible: false`), `make_index.py` (skips them unless `--test`) and `check_release.py` (refuses) | `test_components_binscan_formats.py` (policy, committed values), `test_components_build.py` (make_index skip, policy guard); real payloads refused by `check_release.py` |
| D7 GLIBCXX/CXXABI not measured | all `GLIBCXX_*`, `CXXABI_*`, `GCC_*` needs recorded; a bundled `libstdc++` must define each one (verdef) | `test_components_binscan_formats.py` |
| D8 statically linked code not noticed | definitions declare `build.static_libraries`; `ccwrap` logs every compiler call; the build fails on any undeclared static flag or archive on a link line; payloads carry `NOTICES.json` and the GCC licence texts (extracted from the GNU-verified tarball, SHA-256 pinned); the release check verifies the manifest and that every listed licence file exists | `test_components_build.py` (link check, ccwrap, definitions), `test_components_binscan_formats.py` (notices); **the check failed the first AVL build** on undeclared `libeispack.a`, now declared |
| D9 Windows payloads unscanned | minimal PE/COFF import scan (import and delay-import tables): system DLLs or files next to the binary only, no absolute paths; unparseable PE = problem | `test_components_binscan_formats.py` (PE tests) |
| Open MPI relocation | design §11.1: compile prefix, run-path rewrite (enforced by binscan), `OPAL_PREFIX` in the child environment (the documented mechanism), relocated-tree `mpirun` acceptance test | design only (not built here) |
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

**Release check with the committed policy** (`check_release.py --test --keyset … rel-test`):
refuses all four solver payloads ("declared macOS floor 26.0 is above the policy maximum 15.0
(the app's minimum)", "declared/measured glibc floor 2.38 is above the policy maximum 2.35");
`make_index.py` without `--test` leaves all four out.

**Licence (D-042 as amended)**: casadi and matplotlib are `needs-review` again; NeuralFoil stays
blocked (production fragment verdict needs-review; the test-policy build is used only in the
local e2e run).

## 8. Decision amendments (proposed text; DECISIONS.md is local-only)

- **D-036 (component model)**, add: "Installing a component installs its dependency closure.
  The closure is resolved and every member is checked (revocation, licence verdict,
  redistribution, expiry, platform and OS floor, Python runtime, total disk) before anything is
  downloaded; a refused dependency refuses the dependant. Bundle import applies the same rule.
  Native payloads declare statically linked libraries (`build.static_libraries`) and carry
  `NOTICES.json`."
- **D-037 (trust)**, add: "A threshold counts distinct public keys; a keyset listing one key
  twice is invalid. Trust stays global and monotonic; after a rotation, an index signed by an
  older keyset remains usable only if its signatures meet the current keyset's threshold,
  otherwise that source is reported stale."
- **D-038 (store and isolation)**, add: "Payloads must pass binscan (normalised paths, CPU type,
  system loader, run paths inside the payload, PE imports) and declare an OS floor no higher than
  `packaging/components/platform-policy.json` (macOS 15.0, glibc 2.35: the desktop app's
  minimums). Smoke tests run in scratch transactions. Open MPI is relocated with `OPAL_PREFIX`
  set in the child process environment only."
- **D-039 (licences)**, add: "Licence acceptance is per component and only for terms that were
  displayed (by the manager through a display callback, or by the caller with the terms'
  SHA-256). Accepting a dependant never accepts its dependencies. Static libraries are listed
  with their licence texts in `NOTICES.json`; the build fails on an undeclared one." (D-042 as
  amended: casadi and matplotlib needs-review; NeuralFoil blocked.)
- **D-040 (interfaces)**, add: "Threat model: processes of the same OS user are inside the trust
  boundary. 'Human-only' service actions are enforced against the assistant and MCP tiers, and
  additionally require a one-time confirmation obtained on an interactive surface (desktop
  dialog or terminal prompt), bound to the exact request. This raises the bar; it is not a
  boundary against same-user code."

## 9. Gate

`bash scripts/check.sh` on the final commit: recorded in the final hand-off message (this report
is committed before the gate run).

## Reproduce

```sh
uv sync --all-extras --all-groups
uv run python scripts/components/build_solver.py --solver xfoil --allow-floor-above-policy  # and --docker gcc:14; and avl
uv run python scripts/components/build_wheelset.py --component neuralfoil --allow-blocked
uv run python scripts/components/build_wheelset.py --component neuralfoil \
    --test-policy-ref origin/feat/service --test-accept casadi,matplotlib
uv run python scripts/components/build_dataset.py
R=.tools/components-build/rel-test
uv run python scripts/components/make_index.py --out $R --version 1 --test --source aeroforge-local-test
uv run python scripts/components/sign_test.py $R
uv run python scripts/components/check_release.py --test --keyset $R/test-trust-root.json $R   # refuses: floors above policy
uv run python scripts/components/check_release.py --test --keyset $R/test-trust-root.json \
    --platform-policy .tools/components-build/test-platform-policy.json $R           # local test policy (26.0 / 2.38)
uv run python validation/scripts/components_e2e.py $R --out validation/reports/components-e2e.json
docker run --rm --network none --platform linux/arm64 -v "$PWD":/src:ro gcc:14 \
    python3 /src/validation/scripts/binscan_readelf_compare.py /usr/bin   # plus the libraries in §7
```
