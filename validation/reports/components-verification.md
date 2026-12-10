# Independent verification: component manager (T23, PR #38)

Verifier: independent review agent, branch `verify/component-manager`, from
`origin/feat/component-manager` at `d7fad77`. Own `.venv` and `target/`, built in this worktree.

This file has two parts. **Part A** was written and committed *before any test, build or
experiment was run*, after reading only the code and documents. **Part B** (added later) records
what was measured. Where a result contradicts Part A, Part A is left unchanged and the
difference is stated in Part B.

## Part A — expectations (written before running anything)

Sources read: `AGENTS.md`, `SECURITY.md`, `docs/design/component-manager.md`, D-036 to D-040
(branch), D-042 (`origin/main`), `validation/reports/components.md`,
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
  corresponding source. D-042 item 1's condition "ship or offer the corresponding source" is
  therefore not enforced by the code. Expect: condition unmet in the current `neuralfoil`
  manifest.
- D-042 verdicts, expectations before checking:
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
| 4. D-042 verdicts | 2 of 6 refuted in part | §B.3 |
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
D-037 says "ED only", consistent in practice; `gc` deletes cached GPL source artifacts (they
can be re-fetched, but an air-gapped site loses them); rollback state and the stored keyset are
keyed by the packaged trust root's SHA-256, so an AeroForge release that changes the packaged
keyset resets rollback protection once (an older, unexpired index becomes acceptable again);
per-socket timeouts only, no overall download deadline (slow-retrieval bounded per read, not in
total).

### B.3 D-042 verdicts on evidence

| # | Item | Assessment | Status |
|---|---|---|---|
| 1 | casadi | **Refuted in part.** Evidence: wheel `casadi-3.8.2-cp311-abi3-macosx_11_0_arm64.whl` (sha256 `7bd66af7…`, matches `uv.lock`). `_casadi.so` links `@rpath/libcasadi.3.7.dylib` + libc++, so libcasadi itself is a separate, replaceable dylib (the verdict's LGPL argument holds for casadi). But the wheel also bundles ~20 other native libraries: Ipopt, Cbc, Clp, Cgl, Osi, CoinUtils, Bonmin, MUMPS (coin build), fatrop (EPL-2.0); METIS coin build (EPL-1.0, GPL-incompatible); libgfortran.5 / libquadmath.0 / libgcc_s.1.1 (GCC runtime, no licence text in the wheel); HiGHS (MIT), BQPD, qpOASES (LGPL-2.1). D-042 treats the wheel as "LGPL casadi" only. NeuralFoil inference loads only `_casadi.so`, `libcasadi`, `libc++`, but **AeroSandbox's `Opti` (same component) loads `libcasadi_nlpsol_ipopt`, `libipopt`, `libcoinmumps`, `libcoinmetis`, `libgfortran`, `libquadmath`, `libgcc_s` into the process** (measured with `_dyld_get_image_name`). The EPL-1.0/2.0 object-code and GCC-runtime notice/source obligations are not in the conditions, and the stated conditions (corresponding source or pinned URL) are not implemented: the neuralfoil manifest has no source artifact and the parser does not require one for python-wheels. | → **needs-review** |
| 2 | matplotlib | **Refuted in part (the condition's evidence).** The wheel has no `LICENSE/` directory: `dist-info/LICENSE` is one 1 253-line file. It covers cm*/BaKoMa, STIX, LastResort, Courier10, FreeType, Qhull, Yorick, etc., but **not DejaVu** (its licence is `mpl-data/fonts/ttf/LICENSE_DEJAVU`, not named in `LICENSE`), and **41 Adobe AFM files in `mpl-data/fonts/afm/`** carry "Copyright … Adobe Systems Incorporated. All Rights Reserved." with no permission text anywhere in the wheel (the Adobe grant in `fonts/pdfcorefonts/readme.txt` covers only the 14 core AFMs in that directory). The overall verdict (permissive, widely redistributed) is likely right, but the condition as written would ship an incomplete notice set and the AFM permission is unevidenced. Note: merging `feat/service` sets the matplotlib override to `resolved` (§B.5). | → **needs-review** (narrow: DejaVu notice + Adobe AFM permission) |
| 3 | benchmark data outbound licence | Owner-level choice; nothing to refute. | upheld |
| 4 | `isa_table.csv` | **Confirmed against US76 itself** (NTRS 19770009539, scanned PDF, sha256 `23eb6b68…`, rendered pages). Report p. 10 §1.2.6: "at Z₇ = 86 km, T₇ … has a value 186.8673 K, i.e., 0.0787 K smaller than that of T_M"; Table 8 (p. 9): Z = 86 000 m ↔ H = 84 852.0 m, M/M₀ = 0.999579. The CSV (°C) chains exactly through the US76 layers (15, −56.5, −56.5, −44.5, −2.5, −2.5, −58.5 °C); the last row's −86.28 °C = 186.87 K is the kinetic T at 86 km, while its own previous row gives T_M = 214.65 − 2 × 13.852 = 186.946 K at H = 84.852 km. Exactly as D-042 states. | upheld |
| 5 | Xplot11 | Upheld with a transcription correction. All plotlib headers (XFOIL; AVL 10 of 11 files, `util-ops.f` has none) read "GNU **Library** General Public License … either version 2 of the License, or (at your option) any later version", with the LGPL-2.0 text in `plotlib/GPL-library`: i.e. **LGPL-2.0-or-later**, not "GPL-2.0-or-later / LGPL-2.1-or-later". Electing LGPL-2.1-or-later is valid under "or any later version", and the implementer's override text already says LGPL-2.0-or-later. | upheld (fix D-042 wording) |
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
- The `feat/service` policy sets the matplotlib override to `resolved`; with D-042 item 2 back at
  needs-review, the merge should not let NeuralFoil's matplotlib verdict flip to accepted
  without the AFM/DejaVu notice fix (casadi stays `needs-review` either way).
- `origin/feat/desktop` (`4a49ca3`): conflicts in `pyproject.toml` (dependencies; and the same
  silent duplicate `[project.scripts]` table, since `feat/desktop` carries the `feat/service`
  scripts block), `uv.lock`, `THIRD_PARTY_NOTICES.md`,
  `DECISIONS.md` (D-022/D-023 vs D-036…D-040 blocks; resolve by keeping both).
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
  `DECISIONS.md` conflict with `feat/desktop`.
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
design and D-036..D-040 / D-042 (+ amendment). **Part B2** records the measurements; Part A2 is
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
