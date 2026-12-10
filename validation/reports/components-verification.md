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
