# Independent verification: component manager (T23, PR #38)

Verifier: independent review agent, branch `verify/component-manager`, from
`origin/feat/component-manager` at `d7fad77`. Own `.venv` and `target/`, built in this worktree.

This file has two parts. **Part A** was written and committed *before any test, build or
experiment was run*, after reading only the code and documents. **Part B** (added later) records
what was measured. Where a result contradicts Part A, Part A is left unchanged and the
difference is stated in Part B.

## Decisions this report relies on

- **Component model, trust, store, licences, and interfaces (`docs/design/component-manager.md`):**
  - *Component model:* `(id, SemVer, packaging revision)` across five kinds (`solver-binary`, `python-wheels`, `dataset`, `model-weights`, `external`); signed manifest; GPL-family binaries carry corresponding source (including static GCC runtime); installs resolve and validate the full dependency closure before downloading; native payloads declare `build.static_libraries` and carry `NOTICES.json`.
  - *Signatures and trust:* minisign format (`ED` only, Ed25519 over BLAKE2b-512) via pyca/cryptography, interoperable with minisign/rsign2; packaged threshold keysets counting distinct keys; monotonic, expiring index checked against rollback and equivocation.
  - *Store and isolation:* per-user content-addressed store under an inter-process lock with journalled crash-recoverable transactions; tools found by absolute path (never PATH); native payloads must pass `binscan` (relocatable `@rpath`/`@loader_path`/`$ORIGIN`, no absolute run paths, declared OS floors).
  - *Licence gating:* redistribution requires `pass` or `accepted` audit verdicts (checked at build and install); unlicensed data stripped (except `isa_table.csv` constants); per-component licence acceptance on displayed terms.
  - *Interfaces:* Python API, CLI (`aeroforge components`), and service/MCP where agents may only list/inspect/verify; mutating actions require a human interactive confirmation bound to the request (same-user OS processes remain inside the trust boundary).
- **Component catalogue redistribution verdicts:** initial verdicts covered (1) `casadi` (LGPL-3.0-only; reverted to `needs-review` after round-1 verification found bundled EPL-2.0/EPL-1.0 libraries and missing source offer), (2) `matplotlib` (reverted to `needs-review` narrowly for DejaVu and Adobe AFM texts), (3) benchmark data outbound GPL-3.0-or-later licence, (4) `isa_table.csv` shipped unmodified as standard-atmosphere constants, (5) Xplot11 (headers LGPL-2.0-or-later, distributed under LGPL-2.1-or-later), and (6) EISPACK in AVL (initially recorded as residual risk, later superseded by the published-licence rule below).
- **Platform minimums from measured dependency floors:** Supported OS minimums equal the maximum floor measured across all shipped binaries, runtimes, and wheels (`packaging/components/platform-policy.json`: macOS 26.0, glibc 2.38), superseding the earlier macOS 15.0 / glibc 2.35 baseline.
- **XFOIL and AVL licensing from published licences:** Licensing verdicts for XFOIL, AVL, and routines their authors ship inside them (EISPACK in AVL; routines citing *Numerical Recipes* such as XFOIL `sort.f` HSORT) follow XFOIL's and AVL's published licences (GPL-2.0-or-later) rather than source-file comments. Third-party components named by upstream (e.g. LAPACK 3.10 in AVL) and statically linked build-toolchain runtimes keep their own notices.

## Part A — expectations (written before running anything)

Sources read: `SECURITY.md`, `docs/design/component-manager.md`, the component-manager architecture and catalogue redistribution verdicts above, `validation/reports/components.md`,
`licenses/data-and-models.md`, `python/aeroforge/components/*.py`,
`scripts/components/binscan.py`, `scripts/components/build_solver.py` (part),
`origin/feat/service:python/aeroforge/server/security.py` and `…/service/identity.py`.

### A.1 Signatures and trust
- E-SIG-1: no custom cryptography. Ed25519 comes from pyca `cryptography`, BLAKE2b-512 from
  `hashlib`; `signing.py` only parses the minisign layout. Expect: confirmed by reading and by
  rsign2 interoperability in both directions.
- E-SIG-2: trusted-comment tampering is detected (the global signature covers it). Legacy `Ed`
  signatures by a trusted key are refused. A signature by an unknown key counts as none.
  Expect: pass.
- E-SIG-3: duplicate *key ids* are refused in a keyset, and one key is counted once even if it
  signs twice. **Expect a defect**: `Keyset.parse` does not refuse the same *public key* listed
  twice under two different key ids (minisign key ids are arbitrary 8 bytes, not derived from
  the key). A "2-of-2" keyset made of one key twice is accepted and is satisfied by one private
  key, so the threshold silently degrades.
- E-SIG-4: rotation. A transition signed only by the new key is refused (old threshold not met).
  An index signed by a key removed in keyset N+1, once N+1 is trusted, is refused. Expect: pass.
- E-SIG-5: rollback (lower version) and equivocation (same version, other bytes) are refused per
  source. Expiry uses the local clock; with the clock moved back, an expired index is accepted
  (inherent to any client without a time source; documented risk, not a defect). Expect: pass
  for the coded checks.
- E-SIG-6: mix-and-match. An artifact is accepted only if its SHA-256 and size equal the signed
  index entry *and* its own signature verifies; the linux artifact served at the macOS URL is
  refused by hash. Expect: pass.
- E-SIG-7: **expected robustness defect**: after a key rotation accepted from one source, a
  *second* stored source whose index was signed by the older keyset makes `stored_sources()`
  raise `TrustError` (target keyset older than trusted), which breaks `available()`, `install`
  and `info` for every source until that source is refreshed.
- E-SIG-8: python-tuf rejection (E1). Expect: the stated facts (expired timestamp is a hard
  refusal) are plausible; the argument is partly well-founded. TUF attack classes not covered by
  this design (to be listed in Part B): no separate timestamp/snapshot roles, so a single key
  compromise allows freeze-until-expiry with no fast-forward recovery; no delegations; no
  consistent snapshots; endless-data limited only by size caps; slow-retrieval not bounded
  (per-read timeouts only); key-compromise of a threshold-1 root is unrecoverable.

### A.2 Download and extract
- E-DL-1: HTTPS only, including redirects (non-HTTPS redirect refused). Expect: pass.
- E-DL-2: size cap; resume poisoning (partial file replaced between runs) ends in a hash
  failure and deletion, never an install. Expect: pass.
- E-DL-3: archive traversal (`..`, absolute, drive, UNC, backslash), links, devices, setuid
  bits (mode reduced to 0755/0644), case collisions, size and count caps. Expect: pass.
- E-DL-4: **expected defect (low)**: Unicode normalisation collisions are not detected
  (`casefold` does not normalise NFC/NFD). On APFS the second member fails with a raw
  `FileExistsError` (not `UnsafeArchiveError`); on Linux both files are created. Fail-closed on
  macOS, inconsistent across platforms.
- E-DL-5: possible memory exhaustion from a huge pax header inside an (unsigned) offline bundle
  tar, since the stdlib reads pax headers whole. Expect: to be measured; low severity.

### A.3 Store
- E-ST-1: crash recovery. A process killed at any point of install or remove leaves either the
  old or the new state after the next locked operation, never a half state. Expect: pass.
- E-ST-2: concurrent installs/removes serialise on `flock`. Expect: pass.
- E-ST-3: **expected defect (low)**: `verify` and `register_external` run smoke tests in
  `txn/detect-*` directories *without* the store lock, while `Store.recover()` (run by every
  locked operation in any process) deletes every directory under `txn/`. A concurrent install
  can delete a running smoke test's working directory.
- E-ST-4: store directories are created with the process umask (typically 0755: readable by
  other local users); a symlinked store root is followed. Another local user cannot write the
  default store (inside the user's home); reasoning only.
- E-ST-5: executables are found by absolute path from records; PATH is never searched; project
  locks pin version, revision and artifact SHA-256. Expect: pass.

### A.4 Licence gating
- E-LIC-1: only `pass`/`accepted` verdicts install; revoked versions refused. The verdict is a
  signed manifest field, so it cannot be changed without the signing key. Expect: pass.
- E-LIC-2: **expected defect**: `install` resolves and installs *dependencies before* the
  dependant's own checks (licence verdict, revocation, platform, Python runtime). So
  `install su2-mpi` with `su2-mpi` blocked (or with no artifact for the host) still installs
  `openmpi` first, then refuses. This also breaks "nothing downloaded before the refusal" for
  components with dependencies.
- E-LIC-3: **expected defect**: offline bundle import installs a component without checking
  its dependencies (no dependency resolution in `import_bundle`), e.g. `su2-mpi` without
  `openmpi`.
- E-LIC-4: `--accept-licence` given on the first call records acceptance of terms that were
  never displayed, and it propagates to dependencies. Expect: confirmed; severity low (it is an
  explicit human flag), but it does not match "the terms are shown".
- E-LIC-5: GPL binaries carry a `role: source` artifact (enforced) and a toolchain source
  (enforced only by the catalogue test, not by the manifest parser). Expect: confirmed by
  inspecting the built source tarballs.
- E-LIC-6: python-wheels with LGPL content (casadi) are not required by the parser to carry
  corresponding source. The catalogue verdict item 1 condition ("ship or offer the corresponding source") is
  therefore not enforced by the code. Expect: condition unmet in the current `neuralfoil`
  manifest.
- Component catalogue redistribution verdicts, expectations before checking:
  1. casadi: expect the wheel to contain `libcasadi` shared libraries plus plugin libraries,
     some of which may have their own licences (e.g. solvers under EPL/other); "replaceable
     shared library" plausible; corresponding-source condition unmet (E-LIC-6).
  2. matplotlib: expect the wheel to ship DejaVu and STIX fonts plus others (e.g. cmr10 / BaKoMa
     Computer Modern), with licence files under `LICENSE/`; verdict likely holds.
  3. benchmark compilation outbound licence: owner-level choice; nothing to refute on evidence.
  4. isa_table.csv: expect US76 to give T = 186.946 K as the molecular-scale temperature at
     H = 84.852 km and the kinetic temperature at 86 km geometric to be 186.87 K; the
     explanation is plausible.
  5. Xplot11: expect the header text to say "version 2 of the License, or (at your option) any
     later version" of the *Library* GPL; LGPL-2.1-or-later election valid.
  6. EISPACK: no licence statement in AVL; Netlib EISPACK has no explicit licence either;
     residual-risk verdict plausible but evidence is "custom of redistribution", not a licence.

### A.5 binscan.py
- E-BIN-1: handles LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB,
  LC_LOAD_UPWARD_DYLIB, LC_RPATH, LC_ID_DYLIB, LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX,
  DT_NEEDED, DT_RPATH, DT_RUNPATH, GNU verneed. Expect agreement with `otool -l` on real
  binaries.
- **Expected false passes / defects**:
  - E-BIN-2: `FAT_MAGIC_64` (`0xcafebabf`) universal binaries are not recognised: not scanned.
  - E-BIN-3: CPU type / `e_machine` is never checked: an x86_64 binary in an aarch64 payload
    passes.
  - E-BIN-4: OS-library test is a string prefix: `/usr/lib/../../opt/homebrew/lib/x.dylib`
    passes as an OS library.
  - E-BIN-5: ELF parsing uses section headers only: a binary with section headers stripped
    (`e_shnum = 0`) still loads (the loader uses `PT_DYNAMIC`) but reports no DT_NEEDED and no
    run path, so it passes. `PT_INTERP` (absolute loader path) is not checked.
  - E-BIN-6: a `$ORIGIN/../../..` (or `@loader_path/../../..`) run path that escapes the payload
    is accepted when every needed library is an OS library.
  - E-BIN-7: possible hang on a malformed `SHT_GNU_verneed` (count `0xFFFFFFFF`, next offset 0).
  - E-BIN-8: not detectable by design: `dlopen` strings, `LC_DYLD_ENVIRONMENT`, ELF
    `DT_AUXILIARY`/`DT_FILTER`.
  - Truncated/malformed files raise `ValueError` (crash with non-zero exit), not a false pass.
- E-BIN-9: the claim "`otool -L` does not show LC_RPATH" is true by construction (`-L` lists
  dylib load commands only); expect confirmed on a real binary.

### A.6 Offline bundles
- Tampered artifact, forged index, artifacts from another index, older bundle after a newer
  index: refused. Expect: pass. Import with the network refused (OS-level sandbox and Python
  audit hook): expect zero connection attempts.

### A.7 Agent and service tiers
- `agent_tools()` returns the read tier only; `call_tool` refuses a human-tier tool for
  principal `ai_agent`. Expect: pass.
- **Expected finding (design-level)**: on `feat/service` every holder of the per-start API token
  *is* the human session (`server/app.py`). Any local process of the same OS user that reads
  `<state dir>/server/api-token-<port>` (mode 0600 protects only against *other* users) can call
  `POST /api/components/install` with `accept_licence: true`. "Human" is therefore enforced
  against the built-in assistant and MCP, not against an agent running as the same OS user.
- `GET /components/verify` is a read-tier GET that executes installed binaries (smoke tests).
- No telemetry: expect only GETs of the index, its signature, keyset records, artifacts and
  their signatures, with `User-Agent: aeroforge-components/1`, no query string.

### A.8 Platform gate
- Expect `PlatformError`, exit 3, guidance printed, and no artifact request before the refusal
  (for a component without dependencies; see E-LIC-2 for components with dependencies).

### A.9 End-to-end (macOS arm64)
- Expect XFOIL NACA 2412, Re 10⁶, α 4°: CL = 0.7606; AVL AR 10 rectangular wing, α 4°:
  CLtot = 0.33720, with binaries rebuilt in this worktree from the pinned upstream sources.

### A.10 Merge hazards (#31, #36)
- Expect the conflicts the implementer listed (pyproject `[project.scripts]` duplicated,
  `uv.lock`, `THIRD_PARTY_NOTICES.md`) and the feat/service network-client test flagging
  `components/fetch.py`.

## Part B — results (measured after Part A was committed)

Run on macOS 27.2 arm64 (Apple Silicon), Python 3.13 from this worktree's own `.venv`, binaries
rebuilt in this worktree. Linux runs used throwaway `--rm` containers (`python:3.13-slim-bookworm`,
`python:3.13-slim`, `gcc:14` for ELF experiments), all images already present on the host; no image was pulled
or removed, and no container of others was touched.
Throwaway keys and CAs lived only in temporary directories and memory.

Artifacts of this verification:
- tests: `tests/verify_components_{trust,binscan,licence,store,service}.py` (63 tests; strict
  `xfail`s name the defect ID; each xfail was checked with `--runxfail` to fail for the stated
  reason). The slow crash-injection test is `-m slow`.
- `validation/scripts/verify_components_e2e.py` → `validation/reports/components-verification-e2e.json`
- `validation/scripts/verify_components_linux.py` → `validation/reports/components-verification-linux.json`
- `validation/scripts/verify_components_pax.py` (E-DL-5 measurement)

### B.0 Reproducibility of the shipped binaries
`build_solver.py` in this worktree rebuilt all four binaries (XFOIL and AVL, macOS and Linux
aarch64) **bit-identical** to the `binary_sha256` recorded by the implementer. The payload
tarballs differ only because the recipe commit on `feat/avl-xfoil` moved on (`6697780`, NOTICE
text). GCC source tarball sizes match (107 200 820 / 91 586 872 bytes). `check_release --test`
passes on the rebuilt release. The rebuilt fragments were not committed (implementation files).

### B.1 Pass/fail by area

| Area | Result | Evidence |
|---|---|---|
| 1. No custom crypto | PASS | `test_no_custom_crypto_only_pyca_and_hashlib` (AST scan: only pyca Ed25519 + hashlib BLAKE2b) |
| 1. rsign2 interop (both directions) | PASS | rsign2 0.7.0 built from crates.io into `.tools/oracles`; `test_rsign_verifies_each_block_of_a_threshold_file_and_rejects_tampering` plus implementer's interop test |
| 1. Same signer twice / duplicate key id | PASS | counted once; duplicate id refused |
| 1. Same public key under two ids | **FAIL — VC-01** | a "2-of-2" keyset is met by one private key |
| 1. Rotation (new-key-only record, retired key, version skip, 2-of-n) | PASS | 4 tests |
| 1. Rotation from one source vs another stored source | **FAIL — VC-02** | `stored_sources()` raises `TrustError` for the other source |
| 1. Rollback, equivocation across mirrors, persistence across managers | PASS | |
| 1. Expiry / clock set back | PASS (as designed) | clock set back reopens an expired index: inherent, Part A E-SIG-5 |
| 1. Mix-and-match (other platform's artifact, other artifact's signature, manifest from another source) | PASS | |
| 1. Algorithm confusion (legacy `Ed`), trusted-comment tamper, appended untrusted block | PASS | |
| 2. HTTPS only incl. redirects, size cap | PASS | implementer tests `test_plain_http_and_downgrading_redirect_refused`, `test_download_size_cap`; code read (`fetch.py:53-59`) |
| 2. Resume poisoning | PASS | poisoned `.part` → SHA-256 mismatch → `.part` deleted (`fetch.py:139-141`); never installed |
| 2. Traversal (`..`, absolute, drive, UNC, backslash), links, devices, setuid, case collision, bomb | PASS | 6 tests |
| 2. Unicode NFC/NFD collision | **FAIL — VC-13** | raw `FileExistsError` on APFS, not `UnsafeArchiveError` |
| 2. Huge pax header in an (unsigned) bundle | **FAIL — VC-15** | 400 MiB pax header → 2 042 MiB peak RSS before any signature check |
| 3. Kill at every filesystem step (install 59 points, remove 35) | PASS | every point ends absent-or-installed after the next locked op, `verify` clean |
| 3. Concurrency (6 processes install/remove) | PASS (store) / **FAIL — VC-16** | store always consistent afterwards; but an intermittent raw `FileNotFoundError` from `remove()` (found by the second gate run) |
| 3. Smoke test vs concurrent recovery | **FAIL — VC-12** | |
| 3. Permissions / symlinked root | PASS (observation) | store follows the umask (0755); symlinked root followed; other local users can read, not write |
| 3. Absolute paths, no PATH; locks pin version+revision+sha256 | PASS | all runs used `PATH=""` |
| 4. Only pass/accepted installs (online and bundle); revoked refused | PASS | |
| 4. Dependency installed before dependant's refusal | **FAIL — VC-09** | `su2-mpi` blocked → `openmpi` still installed / downloaded |
| 4. Bundle import ignores dependencies | **FAIL — VC-10** | |
| 4. `--accept-licence` records unseen terms, propagates to deps | **FAIL — VC-11** (low) | |
| 4. GPL binaries carry source + toolchain source | PASS | export bundle contains `xfoil-…-source`, `avl-…-source`, `gcc-16.2.0.tar.xz` |
| 4. Catalogue redistribution verdicts | 2 of 6 refuted in part | §B.3 |
| 5. binscan vs `otool -l` on 70 real Mach-O files (4 fat, ~13 with rpaths, 10 weak) | PASS | full agreement |
| 5. `otool -L` hides absolute run paths | CONFIRMED | `-L` lists libgfortran/libquadmath/libSystem; `-l` shows `@loader_path` + 3 absolute Homebrew Cellar `LC_RPATH`s |
| 5. ELF vs `readelf` (intact `$ORIGIN` payload) | PASS | NEEDED, RUNPATH, GLIBC_2.34 agree |
| 5. FAT_MAGIC_64 | **FAIL — VC-03** | fat64 dylib loads in a real process; binscan does not see it |
| 5. CPU type / e_machine | **FAIL — VC-04** | x86_64 Mach-O in an arm64 payload passes |
| 5. `/usr/lib/..` prefix | **FAIL — VC-05** | `/usr/lib/../..<tmp>/libx.dylib` really loads (returned 42), unflagged |
| 5. ELF program headers | **FAIL — VC-06** | section-header-stripped binary runs and loads via absolute RUNPATH; binscan reports nothing and a 2.17 floor instead of 2.34; absolute `PT_INTERP /opt/evil` passes |
| 5. Escaping run paths | **FAIL — VC-07** | |
| 5. Fuzz (4 000 mutated inputs) | **FAIL — VC-08** | 7 uncaught `OverflowError`, 3 hangs (verneed loop, `binscan.py:177`); no Mach-O crash |
| 5. Missed load classes | by design | `dlopen` strings, `LC_DYLD_ENVIRONMENT`, `DT_AUXILIARY`/`DT_FILTER` not detectable statically (E-BIN-8) |
| 6. Tampered / forged-keyset / mixed (index v2 + v1 artifacts) bundles | PASS | |
| 6. Offline import with network refused | PASS | `sandbox-exec (deny network*)` + PEP 578 audit hook: zero socket events except my deliberate probe, which was refused (`EPERM`) |
| 7. Agent tier = list/info/verify; agent principal refused human tools; router human routes | PASS | |
| 7. "Human" against a same-user agent holding the API token | **design finding F-1** | §B.4 |
| 7. No telemetry | PASS | 14 requests in the e2e run: index, its signature, artifacts and their signatures only; headers `Accept`, `Accept-Encoding: identity`, `Connection: close`, `Host`, `User-Agent: aeroforge-components/1`; no query strings; every connection to 127.0.0.1 |
| 8. Platform gate | PASS (no deps) / FAIL with deps (VC-09) | exit 3 + guidance, zero artifact requests; Linux bookworm (glibc 2.36 < 2.38): exit 3, `artifact_requests_during_install: []` |
| 9. E2E macOS arm64: install, verify, runs with empty PATH, export, offline import, remove without residue | PASS | `components-verification-e2e.json` |
| 9. AVL CLtot 0.33720 | PASS | macOS and Linux (`python:3.13-slim`, glibc 2.41) |
| 9. XFOIL CL 0.7606 | **FAIL — VC-14** | 0.7606 is Newton iteration 1 (rms 0.19); converged CL = **0.7146** (rms 1.56e-6) on macOS and Linux |
| 10. Merge hazards | hazards found | §B.5 |

Gate before this report (baseline, own `.venv`): implementer suite 171 passed, 1 skipped (the
rsign interop test, before rsign was built; it passes once built). Verifier tests (not slow):
72 passed (parametrised), 18 xfailed.

### B.2 Defects

| ID | Severity | Defect | Test |
|---|---|---|---|
| VC-01 | Medium | `Keyset.parse` refuses duplicate key *ids* but not the same public key under two ids; a 2-of-2 keyset is then met by one private key (threshold silently degraded; needs a maintainer error or a hostile keyset author, but defeats the control it claims) | `verify_components_trust.py::test_one_private_key_cannot_meet_a_two_key_threshold` |
| VC-02 | Low | After a rotation is accepted from source A, `stored_sources()` raises for a stored source B whose index uses the older keyset; `available`/`install`/`info` fail for all sources until B is refreshed (availability) | `…trust.py::test_rotation_in_one_source_does_not_break_other_sources` |
| VC-03 | Medium | binscan does not recognise `FAT_MAGIC_64` universal binaries: they are not scanned at all (relocation / OS-floor false pass) | `verify_components_binscan.py::test_fat64_dylib_with_absolute_reference_is_reported` |
| VC-04 | Medium | No CPU-type / `e_machine` check: a binary for another architecture passes | `…binscan.py::test_binary_for_another_cpu_is_reported` |
| VC-05 | Medium | OS-library check is a string prefix: `/usr/lib/../..` paths pass as system libraries and really load | `…binscan.py::test_dotdot_path_under_usr_lib_is_reported` |
| VC-06 | Medium | ELF uses section headers only: `PT_DYNAMIC` ignored when section headers are stripped (absolute RUNPATH loads, nothing reported, wrong glibc floor); `PT_INTERP` unchecked | `…binscan.py::test_elf_without_section_headers_is_still_checked`, `…::test_elf_nonstandard_interpreter_is_reported` |
| VC-07 | Low | `$ORIGIN/../../..` / `@loader_path/..` run paths escaping the payload accepted | `…binscan.py::test_run_path_escaping_the_payload_is_reported` |
| VC-08 | Low | Malformed verneed loops forever (`binscan.py:177`); huge offsets raise uncaught `OverflowError` (fuzz: 7 crashes, 3 hangs / 4 000) | `…binscan.py::test_malformed_verneed_does_not_hang`, `…::test_huge_section_offset_is_a_reported_error_not_a_crash`, `…::test_truncated_files_never_pass_silently` |
| VC-09 | Medium | `install` installs dependencies before the dependant's licence / revocation / platform checks: a refused `su2-mpi` leaves `openmpi` installed, and "nothing downloaded before the refusal" does not hold for components with dependencies | `verify_components_licence.py::test_refused_dependant_installs_no_dependency`, `…::test_platform_refusal_downloads_nothing_even_with_dependencies` |
| VC-10 | Medium | `import_bundle` does not resolve dependencies: a dependant installs without its dependency, or with a blocked one | `…licence.py::test_bundle_import_refuses_component_without_its_dependency`, `…::test_bundle_import_skips_dependant_of_blocked_dependency` |
| VC-11 | Low | `--accept-licence` on the first call records acceptance of terms never displayed, and the flag also accepts the dependencies' terms | `…licence.py::test_cli_shows_the_terms_it_records_as_accepted`, `…::test_dependency_terms_are_accepted_by_the_dependants_flag` |
| VC-12 | Low | `verify` / `register-external` smoke tests run in `txn/detect-*` without the lock; `Store.recover()` in any other process deletes them mid-run | `verify_components_store.py::test_recovery_by_another_process_does_not_break_a_running_verify` |
| VC-13 | Low | Unicode NFC/NFD name collisions are not detected (`casefold` only): raw `FileExistsError` on APFS, two files on Linux | `…store.py::test_unicode_normalisation_collision_is_refused` |
| VC-14 | Medium | Validation evidence: `components_e2e.py:137` takes the *first* `CL =` line, which is XFOIL's first Newton iteration. The reported XFOIL CL 0.7606 (macOS and Linux; `components.md:66`, `component-manager.md:626`, both e2e JSONs) is unconverged; the converged value is 0.7146 (6 iterations, rms 1.56e-6; unchanged with `ITER 100`) | `verify_components_e2e.py` step "XFOIL: implementer's 0.7606 is the converged CL" (FAIL) |
| VC-16 | Low | `remove()` reads the install records before taking the store lock (`manager.py:867`) and does not re-read them under it: a concurrent remove of the same component makes it fail with a raw `FileNotFoundError` at the commit point (`manager.py:894`) instead of a clean "not installed". The store stays consistent (the journal is recovered by the next locked operation). Seen once in a full gate run, then reproduced deterministically | `verify_components_store.py::test_remove_rechecks_the_record_under_the_lock` (the 6-process test now tolerates and reports this race so it checks store consistency only) |
| VC-15 | Low | Bundle import extracts before verifying; Python's `tarfile` reads a pax header whole: 400 MiB header → 2 042 MiB peak RSS (≈5×). A multi-GB unsigned file can exhaust memory before the signature check (local, human-chosen file) | `validation/scripts/verify_components_pax.py` (measured, no test: needs GBs of RAM) |

Observations (not defects): `allow_expired` stored in `origin.json` persists to later installs
from that source (recorded in provenance, as designed); `components_verify` is a read-tier GET
that executes installed binaries; the design text says legacy `Ed` is "parsed but refused" and
the trust specification says "ED only", consistent in practice; `gc` deletes cached GPL source artifacts (they
can be re-fetched, but an air-gapped site loses them); rollback state and the stored keyset are
keyed by the packaged trust root's SHA-256, so an AeroForge release that changes the packaged
keyset resets rollback protection once (an older, unexpired index becomes acceptable again);
per-socket timeouts only, no overall download deadline (slow-retrieval bounded per read, not in
total).

### B.3 Catalogue redistribution verdicts on evidence

| # | Item | Assessment | Status |
|---|---|---|---|
| 1 | casadi | **Refuted in part.** Evidence: wheel `casadi-3.8.2-cp311-abi3-macosx_11_0_arm64.whl` (sha256 `7bd66af7…`, matches `uv.lock`). `_casadi.so` links `@rpath/libcasadi.3.7.dylib` + libc++, so libcasadi itself is a separate, replaceable dylib (the verdict's LGPL argument holds for casadi). But the wheel also bundles ~20 other native libraries: Ipopt, Cbc, Clp, Cgl, Osi, CoinUtils, Bonmin, MUMPS (coin build), fatrop (EPL-2.0); METIS coin build (EPL-1.0, GPL-incompatible); libgfortran.5 / libquadmath.0 / libgcc_s.1.1 (GCC runtime, no licence text in the wheel); HiGHS (MIT), BQPD, qpOASES (LGPL-2.1). The initial verdict treats the wheel as "LGPL casadi" only. NeuralFoil inference loads only `_casadi.so`, `libcasadi`, `libc++`, but **AeroSandbox's `Opti` (same component) loads `libcasadi_nlpsol_ipopt`, `libipopt`, `libcoinmumps`, `libcoinmetis`, `libgfortran`, `libquadmath`, `libgcc_s` into the process** (measured with `_dyld_get_image_name`). The EPL-1.0/2.0 object-code and GCC-runtime notice/source obligations are not in the conditions, and the stated conditions (corresponding source or pinned URL) are not implemented: the neuralfoil manifest has no source artifact and the parser does not require one for python-wheels. | → **needs-review** |
| 2 | matplotlib | **Refuted in part (the condition's evidence).** The wheel has no `LICENSE/` directory: `dist-info/LICENSE` is one 1 253-line file. It covers cm*/BaKoMa, STIX, LastResort, Courier10, FreeType, Qhull, Yorick, etc., but **not DejaVu** (its licence is `mpl-data/fonts/ttf/LICENSE_DEJAVU`, not named in `LICENSE`), and **41 Adobe AFM files in `mpl-data/fonts/afm/`** carry "Copyright … Adobe Systems Incorporated. All Rights Reserved." with no permission text anywhere in the wheel (the Adobe grant in `fonts/pdfcorefonts/readme.txt` covers only the 14 core AFMs in that directory). The overall verdict (permissive, widely redistributed) is likely right, but the condition as written would ship an incomplete notice set and the AFM permission is unevidenced. Note: merging `feat/service` sets the matplotlib override to `resolved` (§B.5). | → **needs-review** (narrow: DejaVu notice + Adobe AFM permission) |
| 3 | benchmark data outbound licence | Owner-level choice; nothing to refute. | upheld |
| 4 | `isa_table.csv` | **Confirmed against US76 itself** (NTRS 19770009539, scanned PDF, sha256 `23eb6b68…`, rendered pages). Report p. 10 §1.2.6: "at Z₇ = 86 km, T₇ … has a value 186.8673 K, i.e., 0.0787 K smaller than that of T_M"; Table 8 (p. 9): Z = 86 000 m ↔ H = 84 852.0 m, M/M₀ = 0.999579. The CSV (°C) chains exactly through the US76 layers (15, −56.5, −56.5, −44.5, −2.5, −2.5, −58.5 °C); the last row's −86.28 °C = 186.87 K is the kinetic T at 86 km, while its own previous row gives T_M = 214.65 − 2 × 13.852 = 186.946 K at H = 84.852 km. Exactly as the catalogue verdict states. | upheld |
| 5 | Xplot11 | Upheld with a transcription correction. All plotlib headers (XFOIL; AVL 10 of 11 files, `util-ops.f` has none) read "GNU **Library** General Public License … either version 2 of the License, or (at your option) any later version", with the LGPL-2.0 text in `plotlib/GPL-library`: i.e. **LGPL-2.0-or-later**, not "GPL-2.0-or-later / LGPL-2.1-or-later". Electing LGPL-2.1-or-later is valid under "or any later version", and the implementer's override text already says LGPL-2.0-or-later. | upheld (fix verdict wording) |
| 6 | EISPACK in AVL | Not refuted. `eispack/eispack.f` (76 routines) has no copyright or licence line anywhere (Argonne contact lines, "THIS VERSION DATED AUGUST 1983"); `README.eispack` none. No contrary licence statement was found; equally, no primary netlib statement granting redistribution was found (public search: third-party mirrors only). The verdict's "distributed without restriction" is an assertion, correctly labelled residual risk. | upheld as residual risk |

On the branch itself both casadi and matplotlib are still `needs-review` in
`packaging/components/built/neuralfoil-macos-aarch64.json`, so NeuralFoil is blocked: the gate
works; the two items above should stay blocked until resolved.

### B.4 Service tiers (F-1, design-level, Medium)
The component code enforces the tiers correctly: `agent_tools()` is exactly list/info/verify, an
`ai_agent` principal is refused human tools, and the router's human routes require the human
dependency. But on `feat/service` the per-start API token *is* the human session: any process of
the same OS user that can read `<state dir>/server/api-token-<port>` (mode 0600 stops only
other users) can `POST /api/components/install` with `accept_licence: true`. "Human-only" is
enforced against the built-in assistant and MCP, not against an agent running as the same OS
user (e.g. a coding agent in a terminal). Documented here; fixing it is a service-level design
change (e.g. OS-level confirmation for licence acceptance), not a change to this PR.

### B.5 Merge hazards (throwaway local merges, never pushed)
- `origin/feat/service` (`4af2b20`): conflicts in `pyproject.toml`, `uv.lock`,
  `THIRD_PARTY_NOTICES.md`. **`[project.scripts]` merges silently into two tables** (git
  reports no conflict there); resolving the dependency conflict by keeping both sides gives
  invalid TOML (`Cannot declare ('project', 'scripts') twice`). The two tables must be merged
  by hand. `uv.lock` and `THIRD_PARTY_NOTICES.md` must be regenerated, not hand-merged (the notices' Python
  section lists 21 packages on this branch and 47 on `feat/service`).
- After that merge, `tests/verify_service_agents.py::test_library_has_no_network_client_outside_the_assistant`
  fails on `components/fetch.py` (`urllib.request`); the test needs an explicit, reviewed
  allow-list entry for the component fetcher.
- The `feat/service` policy sets the matplotlib override to `resolved`; with matplotlib (catalogue item 2) back at
  needs-review, the merge should not let NeuralFoil's matplotlib verdict flip to accepted
  without the AFM/DejaVu notice fix (casadi stays `needs-review` either way).
- `origin/feat/desktop` (`4a49ca3`): conflicts in `pyproject.toml` (dependencies; and the same
  silent duplicate `[project.scripts]` table, since `feat/desktop` carries the `feat/service`
  scripts block), `uv.lock`, `THIRD_PARTY_NOTICES.md`,
  local-only project notes (desktop vs component-manager entries; resolve by keeping both).
- The umbrella `aeroforge` CLI does not mount the component commands yet (`register(subparsers)`
  is the one-line hook, as the design says).

### B.6 python-tuf (E1) and TUF attack coverage
E1 is well-founded on its main claim. Inspected `tuf==7.0.1` in an isolated environment:
`UpdaterConfig` has no expiry or offline option, and `TrustedMetadataSet` raises
`ExpiredMetadataError` for root, timestamp, snapshot and delegated targets against `now()`.
An air-gapped import of an older bundle is therefore impossible through `ngclient` without
re-signing timestamp/snapshot or bypassing the client (`tuf.api.metadata` would allow a custom
workflow, which is essentially what AeroForge built). The "second key toolchain" point is real
(minisign cannot sign TUF metadata).

Covered by this design: arbitrary artifact, rollback, indefinite freeze (bounded by `expires`),
endless data (size caps), mix-and-match, wrong-key / revoked-key signatures, threshold keys with
chained rotation. Not covered: no separate short-lived timestamp role (freeze window = index
lifetime, not hours); no role separation (one keyset signs index and artifacts, so one
compromise is total, mitigated only by the threshold); fast-forward recovery only by shipping a
new packaged trust root (which also resets rollback state, see observations); slow retrieval
bounded per read, not in total; no consistent snapshots (atomic publish is the publisher's job);
threshold-1 root compromise unrecoverable in-band (documented). Delegation attacks do not apply.

### B.7 Differences from Part A
- A.9: XFOIL CL 0.7606 expected (from the implementer's report) → measured converged 0.7146
  (VC-14). AVL as expected.
- A.4 item 2 (matplotlib): expected "licence files under `LICENSE/`" → single file, DejaVu and
  41 Adobe AFMs not covered.
- A.4 item 1: the EPL libraries are not merely present; AeroSandbox `Opti` loads them.
- A.10: additionally, `[project.scripts]` duplicates *without* a git conflict, and a
  local-only project notes conflict with `feat/desktop`.
- E-DL-5 measured (VC-15). VC-14, VC-15 and VC-16 are new IDs beyond Part A; VC-16 contradicts
  E-ST-2 ("serialise on `flock`"): the operations serialise, but `remove` decides outside the lock.

### B.8 Would today's gates catch the T22-05 release blockers D5–D8?
Context from the orchestrator: `origin/verify/airfoil-cfd` (`e93cd4c`) lists D5–D9 for the SU2,
Open MPI and Construct2D builds. Answers for packaging those binaries as components *today*
(binscan + manifest parser + licence gate + catalogue tests). D5–D7 are pinned by passing tests
`tests/verify_components_binscan.py::test_d5_*`, `test_d6_*`, `test_d7_*` (synthetic binaries).

| Blocker | Caught? | How / gap |
|---|---|---|
| D5: no macOS deployment target | **Not as a defect; only made honest** | `minos` from `LC_BUILD_VERSION`/`LC_VERSION_MIN_MACOSX` is measured, and the scan fails only if the declared `macos_min` is *below* it. `build_solver.py:183` sets the declared floor to the maximum measured value, so a binary built against the SDK default (e.g. 26.0) ships with floor 26.0, and older macOS hosts get exit 3 + guidance. Nothing refuses a too-high floor. A fat64 (VC-03) or other-CPU (VC-04) slice would not be measured. |
| D6: Homebrew absolute load paths (omp/mpi variants) | **Yes for load commands**, with gaps | Absolute `LC_LOAD_DYLIB` (all variants incl. weak/reexport/lazy/upward), absolute `LC_RPATH` and absolute install names outside `/usr/lib`/`/System/Library` are reported; an `@rpath/libomp.dylib` that does not resolve in the payload is reported. Gaps: fat64 slices (VC-03), `/usr/lib/..` spellings (VC-05), and **paths that are not load commands**: Open MPI finds its MCA plugins, help files and `mpirun` helpers through its compile-time prefix at run time (`dlopen`/file paths; E-BIN-8). binscan cannot see these; the run-time prefix handling must be tested by actually running `mpirun` from a relocated tree. On Linux, absolute RUNPATH is reported unless section headers are stripped (VC-06). |
| D7: glibc 2.38 and GLIBCXX_3.4.32 floors | **glibc: made honest. GLIBCXX: only indirectly** | The highest `GLIBC_x.y` across all ELF files is measured, and the declared `libc_min` must be ≥ it (a lower one is refused); the floor itself is not refused, so it just ships as 2.38 (bookworm 2.36 hosts get exit 3, as measured in the Linux run). `GLIBCXX_*` versions are **not measured** (only `GLIBC_`, `binscan.py:178`). An unbundled `libstdc++.so.6` is reported (it is not in `GLIBC_SONAMES`), so the build must bundle it via `$ORIGIN`; the bundled copy then satisfies GLIBCXX_3.4.32 and is itself scanned for its glibc floor. Undetected if section headers are stripped (VC-06). |
| D8: libquadmath statically linked into Construct2D, no LGPL text | **No (binscan); partly (catalogue)** | Static linking leaves no load command, so binscan cannot see it. The manifest parser and the licence gate trust the declared licence expression and do not inspect payload notices. Static-runtime detection (`nm` for quadmath) and the NOTICE text exist only in `build_solver.py`, which accepts `--solver xfoil|avl` only. What *would* fire: `test_components_build.py::test_catalogue_manifest_is_valid` requires every copyleft `solver-binary` platform to carry a `toolchain: true` source artifact (GCC source, which contains libquadmath's source) plus a platform-independent source artifact. But it checks presence of source, not the LGPL text or notice, and `test_every_definition_has_measured_fragments` would first need the new definitions added. So a Construct2D component missing the LGPL text would pass every gate. |
| D9: Windows / MS-MPI untested | **No** | binscan does not parse PE. A Windows payload of PE files yields **no binaries and no problems** (measured: `MZ` stub → `problems == []`); the "native files in a windows payload are not checked" message fires only for Mach-O/ELF files in such a payload. So a Windows artifact would pass the scan silently. Today no Windows artifacts are built (guided install), so this matters only once a release build produces them. |

---

# Round 2: re-verification of the fix round (`ec0a095`)

Verifier: independent review agent, branch `verify/components-r2` from `feat/component-manager`
at `ec0a095`. Own `.venv` built in this worktree with `uv sync --all-extras --all-groups`; no
`.venv` or `target/` was copied. As in round 1, **Part A2** was written and committed *before any
test, build or experiment*, after reading only the code, the PR description, the reports, the
design and the component-manager architecture and catalogue verdicts (+ amendment). **Part B2** records the measurements; Part A2 is
not edited afterwards.

## Part A2 — expectations and pass/fail criteria (written before running anything)

### Criteria
- A round-1 finding is **fixed** only if (a) a test I write independently passes, and (b) reverting
  the fix locally makes the implementer's/round-1 guard test fail (mutation check). A guard that
  still passes with the fix reverted is a **weak guard**.
- Every new defect gets a strict `xfail` test with a minimal reproducer in
  `tests/verify_components_r2_*.py`, checked with `--runxfail` to fail for the stated reason.
- Severity: **Medium** = a trust, licence or portability claim is defeated by a realistic input or
  build; **Low** = needs a crafted/adversarial input, or robustness / documentation accuracy.
- Only `ValueError` may escape `binscan.read_binary`; a fuzz case is a **hang** if it takes
  longer than 5 s (per-case timeout in a child process).

### A2.1 Round-1 findings
- VC-01, VC-03..VC-07, VC-09, VC-10, VC-12, VC-13, VC-16: expect fixed; each guard fails when the
  fix is reverted.
- VC-02: expect fixed (stale source reported and skipped); the rule "older-keyset index usable if
  it meets the *current* threshold" is sound because retired keys no longer count.
- VC-08: expect no crash/hang in ordinary mutation fuzzing. **Expected gap**: the verneed walk is
  bounded per loop (4 096 × 4 096) but not in product; a crafted 128 KiB ELF can make
  `_verneed` produce ~16.7 M entries (memory in GB, tens of seconds) — a hang under the
  5 s criterion.
- VC-11: expect per-component recording and display. **Expected weakness**: with the CLI the
  decision (`--accept-licence`) precedes the display; the terms are printed and recorded in the
  same step without a chance to decline. Classified as an observation unless a claim says
  otherwise.
- The rewritten test `test_dependency_terms_are_accepted_by_the_dependants_flag`: expect the
  rewrite to be **legitimate in substance** (the original asserted the defect without an xfail,
  so it had to change) but its **name now contradicts its body**.
- **Expected weak guard**: `test_bundle_import_skips_dependant_of_blocked_dependency` claims
  in a comment that the dependant is not installed but asserts only on `openmpi`.
- VC-15: expect fixed (pax/long-name > 1 MiB refused before allocation), but no pytest guard
  exists (script only).
- VC-14: expect CL 0.7146 to be the converged value by my own check (last iteration rms < 1e-4,
  CL change between the last two iterations < 1e-4, same value with a higher `ITER` limit).

### A2.2 Trust
- Distinct-key thresholds, rotation across sources, rollback, equivocation, expired index for
  install, mixed old/new-keyset signatures not combining: expect **pass**.
- **Expected new defect (Low)**: `refresh()` reads `keyset_version` from the *unverified* index and
  fetches every transition record from the trusted version up to it *before* verifying anything;
  a hostile mirror can name keyset version 10⁹ and keep the client fetching (unbounded requests).

### A2.3 binscan (expected false negatives beyond round 1)
- H-B1: Mach-O `LC_LOAD_DYLINKER` (non-system `dyld` path) is not read: a non-system loader passes.
- H-B2: `LC_DYLD_ENVIRONMENT` is a load command (statically visible), yet the module and the
  design call it "not detectable statically"; a `DYLD_LIBRARY_PATH=/abs` entry makes dyld load a
  library from an absolute directory while the scan is clean.
- H-B3: a universal header with 20..204 slices (or 0) is treated as "not native" (`0 < n < 20`),
  so the file is not scanned at all.
- H-B4: in a payload without executables, `@executable_path` is resolved against the payload root
  although at run time it is the host process's directory.
- H-E1: ELF `DT_AUXILIARY` / `DT_FILTER` strings (absolute paths) are not read; also called
  "not detectable statically", which is inaccurate.
- H-P1: PE import names are not normalised: `c:\windows\system32\..\..\x\evil.dll` passes as a
  System32 import.
- Cross-checks: expect full agreement with `otool -l`/`-L` (macOS) and `readelf -d -l -V`
  (gcc:14, offline). Fuzzing: expect no exception other than `ValueError`.
- GLIBCXX/CXXABI: expect a need not defined by the bundled `libstdc++` to be reported.

### A2.4 Dependency closure, licences, build
- Nothing downloaded before the closure is checked; acceptance per component; a mapping that
  covers only the dependant is refused: expect **pass**.
- **Expected new defect (Medium)**: `check_static_links` recognises static linking only by
  `-static*`/`-Bstatic` flags and `*.a` arguments. A `-lfoo` that resolves to `libfoo.a` (no
  shared library in the search path; ld64 and GNU ld both fall back silently) and GNU
  `-l:libfoo.a` are not recognised, so an undeclared static library passes the D8 check.
- `NOTICES.json` of rebuilt XFOIL/AVL payloads: expect complete (Xplot11, EISPACK for AVL,
  libgfortran, libgcc, libquadmath when linked) with every licence file present.
- EISPACK: expect `NOASSERTION` wording, no licence claimed, item left for the owner.
- Observation expected: `check_release` scans only `tar.xz` payloads with binscan; wheel sets
  are not scanned.

### A2.5 Store
- Crash injection at every filesystem step of install/remove/scratch: expect pass.
- Concurrent processes: expect consistent store and no raw `OSError` escaping.
- NFC/NFD and case collisions: expect `UnsafeArchiveError` on APFS (and in a Linux container).
- Oversized pax/GNU long-name headers: expect refusal with small peak RSS.
- TOCTOU: `remove` now reads records under the lock (pass). **Expected new defect (Low)**:
  `lock_component` reads the install records *before* taking the store lock and does not
  re-check, so a concurrent remove leaves a project lock pinning a version that is gone.

### A2.6 F-1 confirmation
- Token one-time, bound to the exact request digest, expiring after 300 s; replay and reuse for
  another request fail: expect **pass**.
- **Expected gap (Low)**: the plan shown at confirmation is resolved from the index at that time;
  for an `install` without a version, a newer index accepted between confirmation and the action
  installs a version the human was not shown (licence terms stay bound by SHA-256).
- Threat-model wording: expect honest ("not a boundary against same-user code").

### A2.7 Open MPI
- Expect labelled design-only everywhere. **Expected design gap**: §11.1 says `su2-mpi` finds
  `libmpi` "through its own run path pointing into the `openmpi` object"; binscan refuses any run
  path that leaves the payload, so that mechanism cannot pass the enforced scan (the design must
  bundle `libmpi`, or define a sanctioned cross-component reference).

## Part B2 — results (measured after Part A2 was committed in `c76abd4`)

Host: macOS 27.2 arm64; Linux checks offline in the existing `gcc:14` image (`--network none`).
Tests: `tests/verify_components_r2_{trust,licence,store,binscan,service}.py`. Scripts and raw
results: `validation/scripts/verify_components_r2_*.{py,sh}`,
`validation/reports/components-verification-r2-*.json`. Throwaway minisign keys were made with
`rsign generate -E` inside pytest temp directories and deleted in `finally` blocks; no real key
was used.

### B2.1 Pass/fail by area

| Area (brief item) | Result | Evidence |
|---|---|---|
| 1. Round-1 fixes VC-01..VC-13, VC-15, VC-16 | **PASS** (all fixed) | independent r2 tests pass; mutation check (revert fix → guard fails) in `components-verification-r2-mutations.json`: 19 real guards |
| 1. Round-1 guard quality | **3 weak guards** | VC-08a (round-1 hang test still passes with two of the three loop guards reverted: the `nxt == 0` break saves it; reverting all three fails it), VC-10 `test_bundle_import_skips_dependant_of_blocked_dependency` (asserts only on `openmpi`; the implementer's `test_components_closure.py` and my r2 test do cover it), VC-13 round-1 test (passes on APFS through the generic `O_EXCL` "collides" path; my r2 test is a real guard) |
| 1. Rewritten `test_dependency_terms_are_accepted_by_the_dependants_flag` | **Legitimate**, name misleading | The original asserted the defect without an xfail, so it had to change; the body now pins per-component acceptance (mutation VC-11b: real guard). The name still says the opposite of what it checks: rename it |
| 1. VC-14 XFOIL CL | **PASS** | e2e re-run over HTTPS from a test release of my rebuilt (bit-identical) payloads: `CL = 0.7146`, 6 iterations, final rms 1.564e-6. My check: CL unchanged between the last two iterations (ΔCL = 0), same 6 iterations and CL with `ITER 100` and `ITER 200`; iteration 1 is 0.7606 (`components-verification-r2-e2e.json`) |
| 2. Distinct-key thresholds (VC-01) | **PASS** | same key under two ids or comments refused; relabelled key id in a signature does not count |
| 2. Rotation across sources (VC-02) | **PASS** | old-only source reported stale, others usable; a stored old-keyset index counts only keys still trusted; going back to keyset v1 refused |
| 2. Rollback / freeze / mixed keysets | **PASS** | older index replayed online, after remove/add of the source, and from a bundle: refused; equivocation refused; expired index refused for refresh and install, listing still works; old+new signatures do not combine; a transition signed by only one side refused; artifact signed only by a retired key refused; rsign-made 2-of-3 keyset and rotation verify |
| 2. Transition fetching | **FAIL — R2-T1** | 398 requests before the first verification |
| 3. Fuzz (own structure-aware fuzzer) | **PASS** | 3 × 50 000 cases (Mach-O thin/fat/fat64, ELF, PE seeds from real binaries), 5 s per-case timeout: 0 non-`ValueError` exceptions, 0 timeouts, slowest 2.2 s |
| 3. Oracle agreement | **PASS** | 1 448 ELF files vs `readelf`/`objdump` in `gcc:14` (also with section headers stripped): 0 disagreements. 2 233 Mach-O files vs `otool -arch all -l`: only my crafted >16-slice fat files differ (dyld refuses them too) and one real file (debugpy `attach.dylib`) whose `LC_ID_DYLIB` differs per slice; binscan keeps the first (harmless) |
| 3. Portability rules (abs paths, `@rpath` escapes, loader, CPU, OS floor vs policy, GLIBCXX/CXXABI) | **PASS** for the listed rules | `verify_components_r2_binscan.py` (18 rule cases, floor declared/measured/max-over-files, GLIBCXX and CXXABI) |
| 3. False negatives beyond the listed rules | **FAIL — R2-B1..B4, R2-P1** | see B2.2 |
| 4. Closure checked before any download (VC-09) | **PASS** | 3-level closure, 7 refusal kinds: 0 artifact requests; expired index and total disk checked first |
| 4. Per-component acceptance of displayed terms (VC-11) | **PASS** | mapping must cover every component with the exact terms SHA; `True` without a display callback is a usage error; CLI prints each component's terms, dependency first |
| 4. Bundle closure (VC-10) | **PASS** | dependant never installed without its closure (3 cases) |
| 4. ccwrap / undeclared static libraries (D8) | **FAIL — R2-L2** | path-form `.a` refused; `-L. -lfoo` → `libfoo.a` and `-l:libfoo.a` pass undeclared (real link, `nm` proof) |
| 4. NOTICES.json complete | **FAIL — R2-L1** | Xplot11, EISPACK, libgfortran, libgcc, libquadmath present with texts; LAPACK 3.10 (BSD-3-Clause) in AVL has no notice |
| 4. EISPACK | **Flagged, not decided** | entry is `NOASSERTION` with no licence claimed (test passes); catalogue item 6 stands as recorded |
| 5. Crash injection | **PASS** | audit-hook kill at every mutating syscall: install 48, remove 29, bundle import 96, verify 23, lock 18, gc 31 points; store consistent and recoverable after each |
| 5. Concurrent processes | **PASS with defects** | 6 processes × 12 s: store consistent; raw errors / wrong status only from R2-S4, R2-S5 |
| 5. NFC/NFD and case collisions (VC-13) | **PASS** on APFS | 5 cases incl. KELVIN SIGN; not re-run in a Linux container this round |
| 5. Oversized tar/pax headers (VC-15) | **PASS**, bypass found | 4 MiB pax header refused before `tarfile` reads it (new pytest guard, real by mutation); **R2-S1** hides one behind a pax size override |
| 5. TOCTOU on remove (VC-16) | **PASS** | concurrent remove → clean not-found; related races R2-S3..S5 |
| 6. F-1 confirmation | **PASS** (one gap) | default TTL 300 s on `time.monotonic` (299.999 s ok, 300 s refused); single use after success and after a mismatch; 8 concurrent consumers → exactly one wins (50 rounds); forged/missing tokens, decline, no broker → 403; arguments changed after confirmation (`accept_licence` added) → 403; every human tool refused to the agent principal; **R2-F1**: bound to the request, not to the displayed plan |
| 6. Threat-model wording | **PASS** | module docstring and design §8.4 both say it is not a security boundary against same-user code |
| 7. Open MPI labelled design-only | **PASS**, wording nits | design §11.1 "(design; not built on this branch)", components.md §6 "not built, packaged or scanned here", fix table "design only", modules doc "planned". Nits: components.md §1 "Variants: `su2-mpi` installs its `openmpi` dependency" describes fake test payloads without saying so; the proposed store-and-isolation text "Open MPI is relocated with `OPAL_PREFIX`…" reads as present tense. Design gap **R2-D1** |
| Rebuild reproducibility | **PASS** | XFOIL and AVL macOS rebuilt in this worktree: `binary_sha256` and payload SHA unchanged (only `built_at`/`build_seconds` differ) |

### B2.2 Defects (all new IDs; each a strict xfail checked with `--runxfail` to fail for its reason)

"New" = introduced by the fix round (`ec0a095`); "pre-existing" = present at round 1 (`2ed1aa1`)
and missed by round 1.

| ID | Severity | Defect | Reproducer (test) | New / pre-existing |
|---|---|---|---|---|
| R2-L1 | Medium | AVL links LAPACK 3.10 routines (`src/matrix-lapacksubs.f`, "LAPACK and BLAS routines from lapack-release-lapack-3.10", Univ. of Tennessee; `nm`: `_dgetrf_`, `_dgetrs_`, `_dtrsm_`, `_idamax_`, `_ilaenv_` …). `licenses/policy.toml` lists BSD-3-Clause for it, but the payload, `NOTICE.txt` and `NOTICES.json` carry no LAPACK copyright or BSD text, which BSD-3-Clause requires for binary redistribution | `verify_components_r2_licence.py::test_every_licence_in_the_avl_expression_has_a_notice_entry_and_text` | pre-existing (no notices at round 1; the D8 fix did not cover it) |
| R2-L2 | Medium | `check_static_links` misses static archives reached through `-L<dir> -lfoo` when only `libfoo.a` exists (ld64 and GNU ld fall back silently) and GNU `-l:libfoo.a`: an undeclared static library passes D8 | `…licence.py::test_static_archive_found_through_dash_l_is_refused_unless_declared`, `…::test_gnu_colon_archive_form_is_refused_unless_declared` | new (incomplete D8 fix) |
| R2-B2 | Medium | `LC_DYLD_ENVIRONMENT` is ignored. A real app built with `-Wl,-dyld_env,DYLD_LIBRARY_PATH=<abs>` loads its `@rpath` library from outside the payload (exit 99) while the scan is clean. The binscan docstring calls the command "not detectable statically"; it is a plain load command | `verify_components_r2_binscan.py::test_dyld_environment_command_is_reported` (3 cases); impact: `…::test_dyld_environment_really_loads_a_library_from_outside_the_payload` (oracle, passes) | pre-existing gap; the inaccurate doc claim is new |
| R2-B3 | Medium | ELF `DT_AUXILIARY` / `DT_FILTER` are ignored; in `gcc:14`, ld.so loads a filtee by absolute path and runs its constructor (exit 99) while the scan is clean. Same inaccurate "not detectable statically" claim | `…binscan.py::test_elf_filtee_is_checked_like_a_needed_entry` (4 cases); run-time: `validation/scripts/verify_components_r2_elf_filter.sh` | pre-existing gap; doc claim new |
| R2-B1 | Low | `_verneed` bounds records and aux entries at 4 096 each but not their product: a 128 KiB ELF gives 16 777 216 entries (20.1 s, 798 MB RSS), a hang under the 5 s criterion. VC-08 is incomplete | `…binscan.py::test_verneed_product_is_bounded`; shape: `…::test_small_verneed_bomb_shows_the_product_shape` | new finding against the VC-08 fix |
| R2-B4 | Low | With no executable in the payload, `@executable_path` is resolved against the payload root; dyld uses the host program's directory. A library-only payload passes the scan and then fails to load (measured with `ctypes`) | `…binscan.py::test_executable_path_without_an_executable_is_reported`; impact: `…::test_executable_path_library_only_payload_fails_to_load_from_a_host` (oracle, passes) | pre-existing |
| R2-P1 | Low | PE import `C:\Windows\System32\..\..\evil\x.dll` passes the "System32 only" rule by prefix (the Mach-O rule is canonical-only since VC-05). Run-time effect not confirmed (no Windows host) | `…binscan.py::test_pe_system32_path_with_dotdot_is_reported` (2 cases) | new (PE scan is new) |
| R2-S1 | Low | `_precheck_headers` walks ustar size fields; a small pax header with `size=…` makes `tarfile` skip a different span than the precheck, so a hidden 4 MiB pax header reaches `tarfile` (bypass of the VC-15 guard; local, human-chosen bundle) | `verify_components_r2_store.py::test_pax_size_override_cannot_hide_an_oversized_header_from_the_precheck` | new |
| R2-S2 | Low | Archive with a file `x` then member `x/y` (or `X/y` on APFS) raises a raw `NotADirectoryError` instead of `UnsafeArchiveError` (nothing escapes) | `…store.py::test_file_then_member_below_it_is_an_unsafe_archive_error` | pre-existing |
| R2-S3 | Low | `lock_component` reads the install record before taking the store lock and does not re-check: a concurrent remove leaves a project lock pinning a removed version | `…store.py::test_lock_component_rechecks_the_record_under_the_lock` | pre-existing |
| R2-S4 | Low | `verify` hashes trees and runs smoke tests without the lock: a component removed meanwhile is reported `failed`, or a raw `FileNotFoundError` escapes | `…store.py::test_verify_does_not_report_a_concurrently_removed_component_as_failed`, `…::test_verify_does_not_raise_a_raw_oserror_when_a_tree_disappears` | pre-existing |
| R2-S5 | Low | `install` re-reads the record after releasing the lock: a concurrent remove makes a successful install raise a raw `FileNotFoundError` | `…store.py::test_install_does_not_raise_a_raw_oserror_after_a_concurrent_remove` | new (install rewrite) |
| R2-T1 | Low | `refresh()` takes `keyset_version` from the unverified index and fetches every transition record up to it before verifying the first: a hostile mirror naming version 200 caused 398 requests; the count is unbounded | `verify_components_r2_trust.py::test_refresh_does_not_fetch_an_unbounded_transition_chain` | pre-existing |
| R2-F1 | Low | The confirmation is bound to the request, not to the plan displayed: `install X` confirmed while 1.2.0 was shown installs 2.0.0 if a refresh lands before the action (licence terms stay SHA-bound, so only same-terms or no-terms changes slip through) | `verify_components_r2_service.py::test_install_executes_the_plan_the_prompt_displayed` | new |
| R2-D1 | Low (design) | Design §11.1 says `su2-mpi` finds `libmpi` "through its own run path pointing into the `openmpi` object", but binscan refuses any run path that leaves the payload, and §6 says shared runtimes are copied into `lib/`. As written the mechanism cannot pass the enforced scan; the design must bundle `libmpi` or define a sanctioned cross-component reference | documentation (no code exists) | new (§11.1 text added in the fix round) |

### B2.3 Hypotheses refuted by measurement
- H-B1 (`LC_LOAD_DYLINKER`): the macOS 27 kernel kills any main executable whose dylinker is not
  `/usr/lib/dyld` (relative and absolute copies: exit 137; control rewritten to `/usr/lib/dyld`:
  runs). Not a gap on current macOS.
- H-B3 (fat with ≥ 20 slices): dyld refuses more than 16 slices ("fat file has too many slices
  (17)"), so binscan's `< 20` bound leaves no loadable file unscanned; zero-slice files are
  reported as unreadable (fail closed).

### B2.4 Open licensing questions (not decided here)
- **EISPACK in AVL**: `NOASSERTION`, no licence claimed; catalogue item 6 records it as a residual risk.
- **Numerical Recipes**: XFOIL `src/sort.f` (`HSORT`, "Stolen from Numerical Recipes.") and AVL
  `src/matrix.f` (`LUDCMP`, same comment) are compiled into the shipped binaries (`nm`:
  `_hsort_`, `_ludcmp_`, `_baksub_`). Numerical Recipes code carries its own restrictive licence;
  whether these routines are copies or re-implementations is not assessed here. Not mentioned in
  the repository documentation at the time of round 2.

### B2.5 Observations (not defects)
- CLI `--accept-licence`: the decision precedes the display; terms are printed and recorded in one
  step with no chance to decline (as expected in A2.1; no claim says otherwise).
- `check_release.py` runs binscan on `tar.xz` payloads only; wheel sets are not scanned.
- `rsign2` 0.7 generates SLH-DSA keys by default; the maintainer must use `minisign -G` or
  `rsign generate -E` to get Ed25519 keys AeroForge accepts.
- Export-bundle `contents` lists the shared toolchain source `gcc-16.2.0.tar.xz` twice; the
  bundle size (114 MB with a 107 MB GCC tarball) shows it is stored once.
- binscan's fat merge keeps the first slice's `LC_ID_DYLIB` when slices differ (debugpy
  `attach.dylib`).

### B2.6 Differences from Part A2
- Every expected defect was confirmed: VC-08 product (R2-B1), H-B2 (R2-B2), H-B4 (R2-B4), H-E1
  (R2-B3), H-P1 (R2-P1, static only), R2-T1, R2-L2, `lock_component` (R2-S3), the plan gap
  (R2-F1), the Open MPI design gap (R2-D1), the weak VC-10 guard and the rewritten test's name.
- Refuted: H-B1, H-B3 (B2.3).
- Not expected: R2-L1 (LAPACK notice), R2-S1 (VC-15 bypass), R2-S2, R2-S4, R2-S5, two more weak
  guards (VC-08a, VC-13), the Numerical Recipes item.
- A2.1 said VC-15 had no pytest guard; that was true, and this round adds one
  (`test_oversized_pax_header_is_refused_before_tarfile_reads_it`, a real guard by mutation).
- A2.5 planned the collision check in a Linux container as well; this round ran it on APFS only.

### B2.7 Status and merge recommendation
- **Status**: the fix round holds. Every round-1 finding is fixed and guarded; trust, closure,
  store crash-safety and F-1 pass. The new defects are 4 Medium (R2-L1, R2-L2, R2-B2, R2-B3) and
  11 Low.
- **Recommendation**: *changes requested, small*. Before merge: add the LAPACK BSD-3-Clause
  notice and text to AVL (R2-L1); detect `-l` resolving to an archive and `-l:` (R2-L2); report
  `LC_DYLD_ENVIRONMENT` and `DT_AUXILIARY`/`DT_FILTER` entries under the same rules as load
  paths and correct the "not detectable statically" text (R2-B2, R2-B3). Each has a strict xfail
  that becomes an XPASS (strict failure) when fixed. The Low items can follow in a later PR. The
  Numerical Recipes item goes to the owner before any public release of XFOIL/AVL payloads; it
  does not block merging code that is not yet released.

### B2.8 Gate
`bash scripts/check.sh` (full) on `2c3900e`: **All checks passed** (exit 0). cargo fmt, clippy,
cargo test, uv sync, ruff, pytest (**420 passed, 23 xfailed**: the 23 strict xfails are the
R2-* reproducers above), cargo deny, licence audit, notices up to date, pip-audit (no known
vulnerabilities). The commit adding this section changes only this report.

# Round 3: re-verification of fix round 2 (`0a0f8eb`)

Verifier: independent review agent, branch `verify/components-r3` from `feat/component-manager`
at `0a0f8eb` (round-2 fixes `03804e0` plus XFOIL/AVL published-licence rule `0a0f8eb`). Own `.venv` built in this worktree
with `uv sync --all-extras --all-groups`; no `.venv` or `target/` copied. Downloaded build inputs
(upstream tarballs, GCC tarballs, licence texts; every one SHA-256-pinned by the definitions) are
copied from `.worktrees/components/.tools/components-build/dl`, so rebuilding needs no network.
Every CPU-heavy command runs under `.local-tools/cpu-slot.sh`. **Part A3** was written and
committed *before any test, build or experiment*, after reading only the diff `df96b6e..0a0f8eb`,
the reports, the PR description, the design, and the component-manager, platform-floor, and XFOIL/AVL licensing rules. **Part B3** records measurements;
Part A3 is not edited afterwards.

## Part A3 — expectations and pass/fail criteria (written before running anything)

### Criteria
- A round-2 fix **holds** if (a) the verifier's reproducer passes, (b) my own variant attacks
  pass, and (c) reverting the fix makes its guard fail (mutation check, ≥ 6 of the 22 guards).
- A variant that defeats a fix is a **defect** with a strict `xfail` reproducer in
  `tests/verify_components_r3_*.py`, checked with `--runxfail` to fail for its stated reason.
  Where a real loader or linker decides the question, the reproducer runs it (dyld, ld64, GNU ld
  and ld.so in `gcc:14 --network none`) rather than asserting my reading of the documentation.
- Severity as in round 2: **Medium** = a trust, licence or portability claim is defeated by a
  realistic input or build; **Low** = crafted/adversarial input, robustness, documentation.
- A rewritten verifier test is **justified** only if its real-loader oracle (dyld exit 99,
  `ctypes` `OSError`) is unchanged and only the assertion about binscan's verdict flipped.

### A3.1 Per-fix expectations
- **R2-L1** (LAPACK notice; "every licence of the expression after the first needs a notice
  entry"): expect the AVL payload to carry `licences/lapack/LICENSE` and the copyright. Expected
  weaknesses of the rule (Low): it matches by **substring** (`lic in entry["licence"]`), so a
  term can be "covered" by an unrelated entry whose free-text licence merely contains it, and it
  **skips the first term by position**, so the result depends on the order of the expression.
  Expect also to check that the declared copyright years match the shipped LICENSE text.
- **R2-L2** (`-l` resolution): expect `-L. -lfoo`, `-l:libfoo.a`, `-Bstatic`/`-Bdynamic`,
  `-Wl,-Bstatic,-lfoo` and `-static` handled. **Expected false negatives** (Medium, real links):
  (1) **response files**: `@args.txt` containing `-L. -lfoo` (or `libfoo.a`) is expanded by the
  compiler driver but logged by `ccwrap` verbatim, so nothing is checked; (2) **an archive whose
  name does not end in `.a`** (`vendor.o`, `libfoo.so` that is an `ar` archive): both linkers
  choose by content, `check_static_links` by suffix; (3) **`-L` after `-l`**: GNU ld applies every
  `-L` to every `-l` regardless of order, but the check resolves against the `-L`s seen so far,
  so an archive named like an OS library (`libm.a`, `libutil.a`) in a later `-L` directory is
  taken as the shared OS library; (4) `LIBRARY_PATH` directories (added by the driver, invisible
  in the arguments) holding `libm.a`-style archives; (5) GNU `-Wl,--library,foo` (separate
  argument) and `-Xlinker` pairs; (6) GNU linker scripts (`libfoo.so` that is `GROUP(libbar.a)`).
  Expect at least (1) and (2) to reproduce with real links on both linkers.
- **R2-B2** (`LC_DYLD_ENVIRONMENT`): expect absolute, `@rpath`, non-`_PATH` variables and `..`
  escapes reported. **Expected false negative** (Medium if dyld confirms): binscan accepts
  `@loader_path/…` entries, but dyld expands only `@executable_path` in `LC_DYLD_ENVIRONMENT`
  values (my reading of dyld); an `@loader_path` entry would then be a **cwd-relative** path. The
  same prefix test also accepts `@loader_pathX` / `@executable_pathX` (no slash) as the payload
  directory. To be decided by real dyld runs with a planted cwd.
- **R2-B3** (`DT_AUXILIARY`/`DT_FILTER`): expect fixed. **Expected sibling gap** (Medium if
  ld.so confirms): `DT_AUDIT` / `DT_DEPAUDIT` (`ld --audit=/abs/lib.so`), which glibc ≥ 2.32
  loads for the main executable, are not read either; also expect DST forms in filtees
  (`$ORIGIN/../x`, `${ORIGIN}`) to be refused as "by path".
- **R2-B1**: expect exactly 65 536 entries accepted and 65 537 refused, with a bomb refused in
  well under 5 s.
- **R2-B4**: expect fixed for load commands, run paths and (new) dyld-environment entries.
- **R2-P1**: expect `..`, `.`, empty segments, `/`, `\\?\`, `\\.\`, UNC and drive-relative forms
  refused; case-insensitive System32 accepted; 8.3 names (`SYSTEM~1`) refused as outside
  System32 (fail-closed). Windows run-time behaviour cannot be confirmed (no Windows host).
- **R2-S1**: expect pax/GNU chains ≤ 8 accepted and 9 refused, a header of exactly 1 MiB
  accepted and 1 MiB + 1 refused, every sparse variant (old GNU `S`, pax 0.0, 0.1, 1.0) refused.
  **Expected new gap** (Low): pax **global** headers (`g`) accumulate into
  `tarfile.pax_headers` for the life of the archive; the chain counter resets at every member,
  so N members each preceded by up to 8 × 1 MiB global headers with distinct keys retain about
  8·N MiB from a small xz file (memory amplification, the VC-15 class).
- **R2-S2/S3/S4**: expect no raw `OSError` and no false `failed` with real concurrent processes
  (install/remove/verify/lock loops for ≥ 20 s), store consistent afterwards.
- **R2-T1**: expect span 32 followed and 33 refused with zero requests; a fork (transition whose
  `previous` hash is not the trusted keyset) and a rollback (index naming an older keyset)
  refused; at most one request pair past the last valid link.
- **R2-F1**: expect: republished artifact, changed dependency or concurrently installed
  dependency between confirm and action → 409; caller-supplied `expect_plan` refused as an unknown
  argument; an unrelated index change → no false 409. **Observation expected**:
  `components_update` is confirmed without any displayed plan (no version shown), so it is not
  plan-bound; no claim says otherwise.
- **R2-D1**: expect the design text consistent with binscan; feasibility to be checked with
  real `otool`/`readelf` on T22-05's built SU2-MPI/Open MPI trees if they exist on this host.

### A3.2 Rewritten verifier tests
Expect all three rewrites justified: the dyld and `ctypes` oracles are unchanged and the binscan
assertion now requires the exact problem. The EISPACK test (a fourth rewrite) is justified by
the XFOIL/AVL published-licence policy.

### A3.3 Wheel-set scanning and the exceptions
- Expect CPU/format/floor problems never excepted (`PLATFORM_PROBLEM` covers every message
  of that kind). Expected gap to check: the D7 message "needs GLIBCXX_x from bundled …" is an
  ABI-floor problem that `PLATFORM_PROBLEM` does not list.
- **Expected defect (Low)**: exception 3 is not narrowly scoped. Its reason names seven vendor
  solvers and the MATLAB bridge, but the pattern accepts any `libcasadi_{conic,nlpsol,linsol}_*`
  plugin and any `@rpath/lib*.dylib`, so a missing **IPOPT** (`libcasadi_nlpsol_ipopt` →
  `@rpath/libipopt.3.dylib`), the solver NeuralFoil/AeroSandbox actually use, would also be
  accepted. Its reason also says the reference "cannot resolve outside the payload"; dyld's
  default fallback search may apply to `@rpath` leaves (to be measured).
- Expect exceptions 1 and 2 sound (install names and an unused run path are inert).

### A3.4 XFOIL/AVL published-licence policy
- Expect EISPACK under GPL-2.0-or-later with `COPYING`, NR routines resolved, LAPACK notice and
  toolchain notices kept, and definitions/built fragments/NOTICES/policy/design consistent.
- **Expected factual error to check**: report §10.1 and the proposed EISPACK replacement text say AVL
  `matrix.f` LUDCMP/BAKSUB are "not compiled into the AVL binary"; round 2 recorded `_ludcmp_`
  and `_baksub_` in `nm` of the shipped binary. Decided by `nm` on my rebuilt AVL.
- The proposed wording must not go beyond the owner's verbatim instruction: expect it to be
  faithful in substance; any extension (e.g. "third-party components the upstream names keep an
  extra notice") must be labelled as the orchestrator's addition, not the owner's words.

### A3.5 Rebuild and e2e
Expect bit-identical `binary_sha256` for XFOIL/AVL on macOS (round 2 found them reproducible)
and on Linux (`gcc:14`, `--network none`); floors macOS minos 26.0 and glibc 2.38; e2e XFOIL CL
0.7146, AVL CLtot 0.33720, NeuralFoil CL 0.8086 (same software, so identical to 4 digits).

### A3.6 Gate
`scripts/check.sh` passes with every new reproducer as a strict xfail.

## Part B3 — results (measured after Part A3 was committed in `f374930`)

Host: macOS 27.2 arm64 (load 15–25 from other agents); Linux checks offline in the existing
`gcc:14` image (`--network none`, containers named `af-r3-verify-*`, removed by `--rm`).
Tests: `tests/verify_components_r3_{licence,binscan,store,trust_service}.py`. Scripts:
`validation/scripts/verify_components_r3_*.{py,sh}`. Mutation results:
`validation/reports/components-verification-r3-mutations.json`. Throwaway minisign keys and CA
only, made inside pytest temp directories by the existing helpers and deleted with them.

### B3.1 Pass/fail by area

| Area (brief item) | Result | Evidence |
|---|---|---|
| R2-L1 LAPACK notice | **PASS** | rebuilt AVL payload carries `licences/lapack/LICENSE`; its copyright lines (1992-2021 UTK, 2000-2021 UC Berkeley, 2006-2021 CU Denver) are exactly the declared `copyright`; `NOTICE.txt`/`NOTICES.json` list it; `compiled_source` pin checked by the build. `nm`: AVL defines `dgetrf_ dgetrs_ dtrsm_ dgemm_ dlaswp_ dscal_ idamax_ ilaenv_ lsame_ xerbla_` |
| R2-L1 expression-coverage rule | **FAIL — R3-L2 (Low)** | substring match and position-based skip of the first term (3 strict xfails) |
| R2-L2 `-l` resolution | **FAIL — R3-L1 (Medium)** | the round-2 cases, `-Bstatic`, `-Wl,-force_load`, `-Xlinker -lfoo` pass; **8 forms on ld64 and 9 on GNU ld link an undeclared archive (real links, `nm` proof) that the check accepts** (table B3.2) |
| R2-B2 `LC_DYLD_ENVIRONMENT` | **PASS** | 4 inside-payload values accepted, 11 bad values (`..`, `@rpath`, relative, empty, one bad entry of two, `DYLD_INSERT_LIBRARIES`, `DYLD_IMAGE_SUFFIX`, `DYLD_PRINT_LIBRARIES`, lower case, no `=`) reported; library-only payload with `@executable_path` reported. Real dyld: the A3 hypothesis (`@loader_path` entries resolved against the cwd) is **refuted** — six values incl. `@loader_pathX` run the in-payload library with a planted cwd (`verify_components_r3_dyld_env.py`; control: a relative `DYLD_LIBRARY_PATH` env var does load the planted copy, exit 99) |
| R2-B3 `DT_AUXILIARY`/`DT_FILTER` | **PASS** | 10 filtee forms (`$ORIGIN/..`, `${ORIGIN}`, `$LIB`, absolute, unbundled) reported |
| R2-B3 sibling: `DT_AUDIT`/`DT_DEPAUDIT` | **FAIL — R3-B1 (Medium)** | gcc:14/glibc 2.41: an executable linked with `--audit=/abs/libaudit.so` or `--depaudit=` runs the module's constructor (exit 98); binscan reports nothing (`verify_components_r3_elf_audit.sh`) |
| R2-B1 verneed cap | **PASS** | 16×4096 = 65 536 accepted, 17×4096 refused, each < 5 s |
| R2-B4 | **PASS** | also for dyld-environment entries |
| R2-P1 canonical PE paths | **PASS** (static) | 18 forms: case-insensitive System32 accepted; 8.3 names, `/`, `\\?\`, `\\.\`, `\??\`, UNC, `\\?\UNC\`, drive-relative, root-relative, `D:`, `.`, empty segment, `System32evil` refused. No Windows host: run-time not confirmed |
| R2-S1 tar bounds | **PASS** at the limits; **FAIL — R3-S1 (Low)** in a variant | pax/pax-global header of exactly 1 MiB accepted; 1 MiB + 1 refused for `x`/`g`/`L`/`K`, plain and xz; 8 mixed metadata headers accepted, 9 refused; 8 before each of 20 members accepted; sparse old-GNU `S`, pax 0.0, 0.1, 1.0 refused. **Global headers accumulate**: a 105 KB `.tar.xz` (64 members × 8 × 1 MiB `g` headers) → 701 MiB peak RSS (control 34 MiB) |
| R2-S2/S3/S4/S5 under real processes | **PASS** for raw errors and consistency; **FAIL — R3-S2 (Low)** | 8 processes × 12 s, 2 706 successful operations (897 install, 882 verify, 419 lock, 424 gc, 84 remove): no raw exception, no stale transaction/orphan/missing object, every project pin installed. But **57 of 882 `verify` calls reported a non-ok status for an intact component**: remove + reinstall in the same second writes an identical record, so the R2-S4 re-check confirms a stale result |
| R2-T1 | **PASS** | exactly 32 rotations followed (64 requests); 33 → 0 requests; fork (v3 chaining to a v2′ signed by the v1 keys) refused after one request pair; rollback (newer index signed by retired v2, naming keyset 2) refused with 0 requests, trust stays v3; garbage after two valid links → 6 requests |
| R2-F1 | **PASS** | changed dependency version → 409; dependency installed by another process in between → 409 (no partial plan); unrelated index change → 200 (no false 409); digest changes with terms hash, artifact name, artifact hash; `expect_plan` in the body → 400 (implementer's test, re-run). Observation: `components_update` is confirmed with no plan in the prompt (not claimed to be plan-bound) |
| R2-D1 | **PASS** (design realisable) | T22-05's real SU2-MPI build (`airfoil-cfd/.tools/opt/su2-8.6.0-mpi`) loads `libmpi.40.dylib` by an absolute path into the Open MPI tree and has an ELF-style `$ORIGIN/../lib` LC_RPATH (meaningless to dyld): as built it fails binscan, as the design says. Bundling SU2_CFD with libmpi's closure (6 dylibs), `@rpath` install names, `@loader_path` run paths, ad-hoc re-sign: **binscan clean**, minos 26.0 for all 7 images, and dyld loads all six from the payload when started from another directory (`DYLD_PRINT_LIBRARIES`; `verify_components_r3_su2_bundle.sh`). `mpirun`/`OPAL_PREFIX` not exercised |
| Rewritten verifier tests | **Justified** (3 + EISPACK) | dyld test: same build, `returncode == 99` oracle kept, binscan assertion now the exact problem; `ctypes` test: `pytest.raises(OSError, match=@executable_path/lib/libbar.dylib)` kept, binscan now must report `@executable_path`; docstring test: the claim was the defect. EISPACK test: rewritten for the XFOIL/AVL published-licence policy, not to hide a defect |
| `check_release` wheel sets | **PASS**, exceptions **partly too broad — R3-W1 (Low)** | rebuilt release: 307 native files, 45 findings = 24 (exc. 1, `/DLC/` install names) + 1 (exc. 2, Pillow CI run path) + 20 (exc. 3, exactly the plugins its reason names: MOSEK, Xpress, HSL MA27, MadNLP, CCOPT, CONOPT, KNITRO, SNOPT under both file names, and 4 MATLAB-bridge references); 0 platform problems. Every CPU/format/floor message survives even a catch-all `.*` exception. Exception 3's pattern also accepts IPOPT and OSQP (bundled, used) references; its reason's "cannot resolve outside the payload" is inaccurate (dyld also searches the host program's run paths: measured; Python's `@executable_path/../lib`) |
| Published-licence policy application | **PASS** | definitions, built fragments, `NOTICE.txt`, `NOTICES.json`, `policy.toml` and design agree; EISPACK GPL-2.0-or-later with `COPYING`; LAPACK and toolchain notices kept. The A3 suspicion is **refuted**: AVL's `matrix.f` is not compiled (link log: `matrix-lapackdp.o`, `matrix-lapacksubs.o`); `_ludcmp_`/`_baksub_` in AVL are the `matrix-lapackdp.f` wrappers calling DGETRF/DGETRS (no NR citation). Round 2's B2.4 attribution of those AVL symbols to `matrix.f` was wrong. XFOIL compiles `sort.f` (`_hsort_` defined). Nit: committed `neuralfoil-macos-aarch64.json` and `aeroforge-benchmarks-any.json` record `policy_sha256` 1840bfdf… (prior policy; current 42698bd8…) and the NeuralFoil fragments the pre-exception definition hash; verdicts unchanged |
| Rebuild reproducibility | **PASS** | XFOIL/AVL macOS and gcc:14 (`--network none`): `binary_sha256`, payload SHA-256 and sizes identical to the committed fragments (only `built_at`, `build_seconds`, `ldd` load addresses differ); NeuralFoil wheel sets same size (97 771 520 B) |
| Platform floors (own measurement) | **PASS** | `otool -l`: XFOIL and AVL minos 26.0 (sdk 26.0), libSystem only, one LC_RPATH `@loader_path`. `objdump -T` in gcc:14: highest `GLIBC_2.38` (`__isoc23_strtol`; AVL also `fmod`), next `GLIBC_2.35`; interpreter `/lib/ld-linux-aarch64.so.1`; NEEDED libm, libc only |
| e2e | **PASS** | macOS over HTTPS (`components_e2e.py` on my rebuilt test release): XFOIL CL **0.7146** (6 iterations, rms 1.564e-6), AVL CLtot **0.33720**, NeuralFoil CL **0.8086**, offline import and verify, removal without residue. Linux: the gcc:14 payload binaries run offline on the same cases: CL 0.7146 (iteration 6, rms 0.1564E-05), CLtot 0.33720 (the full Linux harness needs pip downloads; not run) |
| Release check | **PASS** | `check_release --test`: every artifact ok; without `--test`: throwaway root refused (exit 1) |
| Regression | **PASS** | `tests/test_components_*.py tests/verify_components_*.py`: 554 passed, 21 xfailed (all 21 are the R3 reproducers); no round-1/round-2 test loosened |

### B3.2 Defects (new IDs; each a strict xfail, checked with `--runxfail` to fail for its reason)

"New" = in code added by fix round 2 (`03804e0`/`0a0f8eb`); "pre-existing" = present before.

| ID | Severity | Defect | Reproducer | New / pre-existing |
|---|---|---|---|---|
| R3-L1 | Medium | `check_static_links` (`build_solver.py:345–447`) reconstructs the linker's search from the literal `ccwrap` log and decides "archive" by the `.a` suffix and the `-L`s seen *so far*. Real links (ld64 and GNU ld) put an undeclared archive's code into the binary while the check passes, through: a driver **response file** (`@args.rsp` with `-L. -lfoo` or `libfoo.a`), a linker response file (`-Wl,@ld.rsp`), an **archive named `vendor.o`** (both linkers choose by content), **`-lm -L.`** with `./libm.a` (every `-L` applies to every `-l`; OS-named `-l` defaults to "shared"), and, on ld64, `-Wl,-filelist`, a `libfoo.dylib` that is an `ar` archive and `LIBRARY_PATH`; on GNU ld also `libfoo.so` that is an archive, `-Wl,--library,foo`, `-Xlinker --library -Xlinker foo` and a linker script `GROUP(…libbar_impl.a)`. Response files are what CMake/Ninja and Meson use for long link lines | `verify_components_r3_licence.py::test_static_archive_variants_are_refused_unless_declared` (5), `…::test_ld64_static_archive_variants_…` (3), `…::test_gnu_static_archive_variants_…` (4); real GNU links: `verify_components_r3_link_variants.sh` in gcc:14 | new (incomplete R2-L2 fix) |
| R3-B1 | Medium | `DT_AUDIT` (0x6ffffefc) and `DT_DEPAUDIT` (0x6ffffefb) of a main executable name rtld-audit modules that glibc ≥ 2.32 loads at start-up; binscan reads neither, so an absolute module outside the payload scans clean. Measured in gcc:14 (glibc 2.41): `--audit=` and `--depaudit=` on the executable both run the module (exit 98); `--depaudit` on a needed library is not honoured (exit 0). binscan's docstring now lists only `dlopen` and compiled-in paths as undetectable, which omits these | `verify_components_r3_binscan.py::test_elf_audit_module_is_checked_like_a_needed_entry` (2); run time: `verify_components_r3_elf_audit.sh` | pre-existing gap (same class as R2-B3) |
| R3-S1 | Low | pax **global** headers (`g`) are kept in `TarFile.pax_headers` for the life of the archive, and `_BoundedTarInfo`'s chain counter resets at every member, so N members each preceded by 8 × 1 MiB global headers with new keys retain ≈ 8N MiB. 105 KB `.tar.xz` → 701 MiB peak RSS (24 members: +283 MiB). Bundle import runs `extract_tar` on the bundle before verifying it (`bundle.py:256`) | `verify_components_r3_store.py::test_global_pax_headers_do_not_accumulate` | pre-existing (VC-15 bound is per header; unchanged by R2-S1) |
| R3-S2 | Low | R2-S4's re-check (`manager.py:988`, `_record_unchanged`) compares whole records; a remove and reinstall of the same version within one second writes an identical record (content-addressed object path, `installed_at` to the second), so a stale `failed`/`missing`/`modified` result for an intact component is reported. 57 of 882 verifies in the 8-process run | `verify_components_r3_store.py::test_verify_does_not_report_failed_after_a_concurrent_remove_and_reinstall` (real remove/reinstall during the tree read → `modified`) | new (incomplete R2-S4 fix) |
| R3-L2 | Low | The R2-L1 coverage rule (`binscan.py:779–781`) matches licence ids by **substring** and skips the expression's **first term by position**: `BSD-3-Clause` is covered by an entry reading "not BSD-3-Clause…", `GPL-3.0-or-later` by an `LGPL-3.0-or-later` entry, and `BSD-3-Clause AND GPL-2.0-or-later` never checks BSD (`OR` groups are one unparsed term). Today's catalogue is correct | `verify_components_r3_licence.py::test_coverage_rule_matches_licence_ids_exactly` (3) | new |
| R3-W1 | Low | Wheel-set exception 3 (`neuralfoil.json`) is broader than its reviewed reason: the pattern accepts every `libcasadi_{conic,nlpsol,linsol}_*` plugin and any `@rpath/lib*.dylib`, so a missing **IPOPT** (the solver AeroSandbox/NeuralFoil use) or OSQP would pass `check_release`. Its reason also says the reference "cannot resolve outside the payload"; dyld searches the run paths of every image in the load chain, including the host program's (measured: a host with an `LC_RPATH` to a vendor directory loads the plugin's `@rpath` library; CPython has `@executable_path/../lib`). The 20 findings it covers today are all the named plugins | `verify_components_r3_licence.py::test_casadi_plugin_exception_does_not_cover_bundled_solvers` (2) | new |

### B3.3 Hypotheses refuted by measurement
- `LC_DYLD_ENVIRONMENT` `@loader_path` entries resolved against the cwd (A3.1, R2-B2): dyld
  expands them; no planted-cwd load in 6 variants.
- AVL compiles the NR-cited `matrix.f` (A3.4): it does not; the implementer's §10.1 statement is
  correct and round 2's B2.4 symbol attribution for AVL was mine to correct.
- GNU `LIBRARY_PATH` variant (A3.1 (4)): gcc puts the system directories first for `-lm`
  (`libm.so` found, link fails); only ld64 is affected.
- dyld's *default* fallback path applies to an unresolved `@rpath` leaf: it does not
  (`tried:` lists only the image's run paths); an explicit `DYLD_FALLBACK_LIBRARY_PATH` or a
  host run path does.

### B3.4 Observations (not defects)
- Committed `packaging/components/built/neuralfoil-macos-aarch64.json` and
  `aeroforge-benchmarks-any.json` record `policy_sha256` 1840bfdf… (before the published-licence edit to
  `licenses/policy.toml`; current 42698bd8…), and both NeuralFoil fragments record the
  definition hash before `binscan_exceptions` was added. Rebuilding changes only provenance
  fields; regenerate them before release.
- `components_update` is confirmed without a plan in the prompt (installs the newest version at
  execution time). No claim says it is plan-bound; the component-interfaces amendment says "for an install".
- `PLATFORM_PROBLEM` does not list the D7 ABI-floor message ("needs GLIBCXX_… from bundled …,
  which does not define it"); a declared exception whose pattern matched it would accept it. No
  current pattern does.
- Report §9's "SU2 … minos 27.2" no longer describes the tree in `airfoil-cfd/.tools/opt`
  (now 26.0 for SU2_CFD and the Open MPI dylibs).

### B3.5 Published-licence policy wording (report §8, EISPACK item replacement)
Checked against the XFOIL/AVL published-licence policy (licensing verdicts follow the published XFOIL and AVL licences rather than source-file comments, applied in §8, §10.1, `policy.toml` and the design).
- **Faithful in substance.** Treating EISPACK and the NR-cited routines as part of the XFOIL/AVL
  distributions under their published licences follows the policy; "not a
  residual risk" follows from it. The factual parts are correct (EISPACK `libeispack.a`; XFOIL
  `sort.f` HSORT compiled; AVL `matrix.f` LUDCMP/BAKSUB not compiled).
- **Additional notice clauses:** the last sentence ("third-party
  components that the upstream distribution names keep an accurate extra notice …; the
  toolchain runtimes … keep their own notices") states the accompanying notice rules for
  upstream-named components and statically linked toolchain runtimes, distinct from the core
  published-licence principle. Suggested edit: label that sentence clearly as an accompanying
  implementation rule. No other change.
- Verdict: **accept, with that one attribution edit.**

### B3.6 Mutation check (independent of the implementer's script)
`validation/scripts/verify_components_r3_mutations.py` →
`validation/reports/components-verification-r3-mutations.json`. Thirteen of the 22 round-2
guards (more than the six asked for): each fix reverted in the working tree, the round-2
verifier guard plus my round-3 guard run (must fail), the file restored byte for byte, the
guards re-run (must pass). **13 of 13 real**: R2-B2, R2-B3, R2-B1, R2-B4, R2-P1, R2-L1, R2-L2,
R2-S1 (size), R2-S1 (chain), R2-S4, R2-T1, R2-F1, R2-S3. My first R2-S3 mutation removed the lock
altogether, which bypasses the guard's hook on `store.locked()` and so passed; that mutation was
unfaithful, not the guard weak. The faithful revert (the pre-fix `lockfile.py` order: read, then
lock) makes the guard fail. The sources were confirmed unchanged afterwards (`git diff --exit-code`).

### B3.7 Differences from Part A3
- Confirmed as expected: R3-L1 (response files, non-`.a` archives, `-L` after `-l`, GNU
  `--library`, `-Xlinker`, linker scripts; plus ld64 `-filelist` and a `.dylib` that is an
  archive, not foreseen), R3-B1 (`DT_AUDIT`, and `DT_DEPAUDIT` on the executable), R3-S1, R3-L2,
  R3-W1 (scope; the "cannot resolve outside the payload" wording, measured).
- Not foreseen: R3-S2 (found by the strict 8-process run, then pinned deterministically).
- Refuted: the dyld cwd hypothesis for R2-B2; the AVL `matrix.f` suspicion; GNU `LIBRARY_PATH`;
  the D7 message gap is real but no current pattern reaches it (observation, not a defect).
- A3.1 expected the R2-D1 check only "if the builds exist on this host"; they did, and the
  bundled layout was realised and loaded.
- A3.5's Linux e2e was planned in full; the harness needs pip downloads, so the Linux numbers
  come from running the gcc:14 payload binaries offline on the e2e cases.

### B3.8 Status and merge recommendation
- **Status:** the round-2 fix round holds. All 15 round-2 defects are fixed with real guards
  (13 mutation-checked here, all 22 by the implementer), every round-1/round-2 test passes, the
  rebuilds are bit-identical, measured platform floors and all e2e numbers reproduce, and the published-licence policy is applied
  consistently. New: **2 Medium** (R3-L1, R3-B1) and **4 Low** (R3-S1, R3-S2, R3-L2, R3-W1).
  Module status stays **implemented** (no change to the claim).
- **Merge recommendation: changes requested, small** (the same bar as round 2: Mediums before
  merge, Lows may follow):
  - R3-B1: treat `DT_AUDIT`/`DT_DEPAUDIT` like `DT_NEEDED` (two tags) and fix the docstring's
    "not detectable" list.
  - R3-L1: stop reconstructing the linker's search. Run each link with the linker's own trace
    (`-Wl,-t` on GNU ld and ld64) and judge every archive it reports opening by content
    (`!<arch>` magic), whatever its name; or at least expand `@file` (driver and `-Wl,`),
    `-filelist`, apply all `-L` before any `-l`, record `LIBRARY_PATH`, detect archives by magic
    and refuse linker scripts.
  - Lows: R3-S2 (compare a per-install nonce, not the record); R3-S1 (bound the total retained
    pax global data, or refuse `g` headers, which our publisher never writes); R3-L2 (parse the
    SPDX expression, compare ids exactly, name the program's own licence explicitly); R3-W1
    (list the eight plugin names and the MATLAB bridge in the pattern; correct the reason's
    wording).
  - Before release: regenerate the NeuralFoil and benchmarks fragments (B3.4); label the
    accompanying notice clauses in the last sentence of the EISPACK policy text (B3.5).

### B3.9 Gate

`bash .local-tools/cpu-slot.sh bash scripts/check.sh` was run on 8735995 (the commit holding
Parts A3 and B3.1–B3.8 and every round-3 test and script). Exit code **0**, "All checks passed."

| Step | Result |
|---|---|
| cargo fmt, cargo clippy | clean |
| cargo test | 185 passed, 0 failed, 2 ignored (diagnostic/manual tests, unchanged) |
| uv sync, ruff check | clean |
| pytest | 605 passed, 21 xfailed (all 21 are the round-3 strict xfails for R3-L1, R3-L2, R3-B1, R3-S1, R3-S2 and R3-W1), 0 failed, 149.8 s |
| cargo deny | advisories, bans, licences and sources ok |
| python licences, notices up to date | ok (69 crates, 21 Python packages) |
| pip-audit | no known vulnerabilities |

The round-3 8-process store stress test ran inside the gate at its default 12 s and passed.
Because the xfails are strict, a fix to any defect will make the gate fail until its marker is
removed.

Round-7 re-check of the §17/§18 fix rounds (main d7ba84a): `validation/reports/components.md` §19.

C-R7-1 (partial-update note lost on an OSError) is fixed: `validation/reports/components.md` §20.
