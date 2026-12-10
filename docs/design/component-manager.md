# Design: integrated solver and component manager (T23)

Status: **design, fixed before implementation** (2026-12-10). Decision records: D-036 to D-040.
Branch `feat/component-manager`. This document is the contract that T21 (`feat/desktop`) uses to
pre-seed components and to wire the manager into the desktop app. Sections marked
*(evidence)* cite a measurement made on this branch; the commands are in §12.

## 1. Requirements and where each is met

| # | Requirement (owner, binding) | Where |
|---|---|---|
| R1 | End users never install languages, compilers, environments, package managers or essential solvers by hand | §2, §7, §9 |
| R2 | Download, install, update, verify and remove optional computational packages and databases | §6, §10 |
| R3 | Isolated, version-pinned dependencies; no global changes; no interference with other software | §5, §7 |
| R4 | Verify redistribution licences, platform compatibility, artifact integrity, signatures, provenance | §3, §4, §8 |
| R5 | Offline installation packages; full offline operation once installed | §9 |
| R6 | No AI, telemetry, accounts or subscriptions | §9.3 |
| R7 | Guided installation where native bundling is impractical | §8.3, §8.4 |
| R8 | Sizes measured, never budgeted against functionality | §11 |

Division of work: T21 builds the installers, bundles the private Python runtime (CPython 3.13
from python-build-standalone, see `docs/design/desktop-updater.md` §3.2 on `feat/desktop`) and the
essential solvers, and pre-seeds components **in the format defined here** (§9.2). T23 (this
branch) owns the formats, the manager library, its CLI / Python / service interfaces, the build
and packaging scripts, and offline bundles.

## 2. Vocabulary

- **Component**: one installable unit with an id, a SemVer version and a packaging revision,
  e.g. `xfoil 6.99.0 (rev 1)`.
- **Artifact**: one file that belongs to a component for one platform (or for every platform),
  e.g. the macOS arm64 binary archive, or the corresponding-source archive.
- **Index**: the signed list of component manifests that a source publishes.
- **Store**: the per-user directory where the manager keeps verified artifacts and installed trees.
- **Project lock**: `components.lock.json` inside a project. It pins exact component versions.
- **Kinds**: `solver-binary`, `python-wheels`, `dataset`, `model-weights`, `external`.

## 3. Component model (D-036)

The normative definition is the JSON Schema `schemas/component-manifest.schema.json`, together
with `schemas/component-index.schema.json`, `schemas/component-keyset.schema.json`,
`schemas/component-lock.schema.json` and `schemas/component-bundle.schema.json`. The library
validates the same rules in code (`aeroforge.components.model`); tests check that the code and the
schemas accept and reject the same documents.

A manifest has:

| Field | Content |
|---|---|
| `id` | `^[a-z0-9][a-z0-9._-]{0,63}$` |
| `version`, `revision` | SemVer 2.0 of the component, plus an integer packaging revision ≥ 1. Order is SemVer precedence, then revision. `upstream.version` keeps the upstream string verbatim ("6.99"). By convention `version` mirrors upstream where upstream is SemVer-like (`6.99.0`), and packaging-only rebuilds bump `revision` |
| `kind` | one of the five kinds above |
| `name`, `summary` | display text |
| `validation_status` | AeroForge vocabulary: `experimental`, `implemented`, `numerically verified`, `benchmark validated`, plus `validation_evidence` (path of the report) |
| `licence` | `expression` (SPDX), `verdict` (`pass` / `accepted` / `needs-review` / `violation`) and `reasons` from the licence tooling, `policy_sha256`, `evidence`, `redistribution` (`redistributable` / `upstream-only` / `not-applicable`), `requires_acceptance` and `terms` (text shown before installing) |
| `upstream` | name, homepage, source URL, upstream version, upstream SHA-256 |
| `provenance` | build recipe (path, git commit, SHA-256 of each recipe file), builder (host OS/arch, tool versions), build time, measured facts (dynamic library dependencies, macOS minimum version, glibc floor) |
| `dependencies`, `conflicts` | `[{id, versions}]`, with `versions` a SemVer range (`>=1.2.0,<2.0.0`) |
| `requires` | `disk_bytes` (installed size, measured), `python` (for wheel sets: interpreter, ABI and the exact versions of runtime-provided distributions the set depends on) |
| `artifacts` | per platform: `platform` (`os`, `arch`, optional `libc` + `libc_min`, `macos_min`), `role` (`payload` or `source`), `format` (`tar.xz`, `wheelset.tar`), `url`, `size`, `sha256`, `installed_size`, `tree_sha256`, `signature` |
| `entry_points` | `executables` (name → relative path), `python_paths`, `data_root` |
| `detect` | how `verify` runs a smoke test: arguments, stdin, the version regex and the expected version |
| `guidance` | for `external` and upstream-only components: per-platform steps, detection, expected version |

Platform strings are `<os>-<arch>`: `macos-aarch64`, `macos-x86_64`, `linux-aarch64`,
`linux-x86_64`, `windows-x86_64`. The `any` platform is for data. An artifact matches the host when
`os` and `arch` are equal and the host meets `libc_min` / `macos_min`.

Versions: a project lock pins `(version, revision)` and the per-platform artifact SHA-256.
`update` only moves to a strictly greater `(version, revision)`. An older version can still be
installed explicitly, side by side, because projects may pin it. That is not a rollback attack:
the rollback protection applies to the index metadata (§4.4).

## 4. Signatures and trust (D-037)

### 4.1 Format and library
- Signatures use the **minisign** format (Ed25519, with the BLAKE2b-512 prehashed variant `ED` and
  the legacy variant `Ed`). The Ed25519 primitive comes from `cryptography` (pyca; Apache-2.0 OR
  BSD-3-Clause), and BLAKE2b from `hashlib`. AeroForge only parses the documented file layout
  (`aeroforge.components.signing`); it implements no cryptographic primitive.
- Interoperability is tested against `rsign2` (the minisign author's Rust implementation) as an
  oracle: signatures made by `rsign` verify in AeroForge, and AeroForge's test signatures verify in
  `rsign`.
- This is the format of T21's updater (tauri-plugin-updater, minisign; D-022/D-023 on
  `feat/desktop`), so the maintainer uses one tool and one set of procedures for both.
- The components key is a **separate key** from the updater key, with the same format and the same
  procedures (§4.5). Compromise of one key does not compromise the other channel.

### 4.2 What is signed
- `index.json` carries detached signatures in `index.json.minisig`. The file may hold several
  minisign signature blocks, one per key, for threshold signing.
- Every artifact has its own signature `<artifact>.minisig`, and the signed index also records
  its SHA-256 and size. Both checks must pass. The per-artifact signature also lets a user verify a
  file by hand with the `minisign` CLI.
- Keyset transition records `keyset-<N>.json` (+ `.minisig`) carry key rotation (§4.3).
- Unsigned, malformed, wrongly signed or tampered input is rejected before it is parsed further.
  A signature by a key outside the trusted keyset counts as no signature.

### 4.3 Trust root and key rotation
- The trust root is a **keyset**: `{format, version, threshold, keys[]}`, each key a minisign
  public key. Release builds read `python/aeroforge/components/trust/keyset.json`, which the
  **maintainer** commits. It is absent on this branch, so the official source cannot be used
  until the maintainer adds it, by design. Like T21's `build.rs`, the loader refuses a missing or
  empty file, placeholder markers, malformed keys, and keys whose untrusted comment carries the
  test marker `AEROFORGE THROWAWAY TEST KEY`.
- Tests and local builds pass an explicit trust root (Python argument, or the CLI option
  `--trust-root PATH`). Every result produced under an explicit trust root is labelled
  `trust_root: override` in provenance and output.
- **Rotation** (TUF-style root chaining): `keyset-<N+1>.json` contains the new keyset and the
  SHA-256 of keyset N. Its `.minisig` must hold `threshold(N)` valid signatures by keys of
  keyset N **and** `threshold(N+1)` signatures by keys of keyset N+1 (proof of possession).
  - The client walks the chain from its trusted version to the version that signed the index.
  - It stores the newest verified keyset in `<store>/trust/keyset.json` and never goes back.
  - A transition can remove a compromised key. With threshold 1, a thief of the only key can also
    sign a transition. The mitigation is a 2-of-n keyset; this is documented as a residual risk,
    as T21 documents it for the updater.

### 4.4 Rollback, freeze and mix-and-match protection
The index carries `version` (integer, strictly increasing), `issued` and `expires` (UTC RFC 3339),
and `keyset_version`. The client keeps, per source, the highest accepted version and the SHA-256
of that index in `<store>/trust/index-state.json`. Then:
- **Rollback/downgrade attack**: an index whose version is lower than the stored one is refused.
  An index with the same version but different bytes is refused as equivocation.
- **Freeze attack**: an expired index is refused for new installs. Installed components keep
  working forever, because expiry never affects the use of installed components. The only override
  is a human-only `--allow-expired` on `import-bundle`, for air-gapped sites that import an older
  official bundle. It is recorded in the install record and in provenance.
- **Mix-and-match**: artifacts are accepted only by the SHA-256 and size in the signed index
  *and* their own signature.
- **Revocation**: `revoked[]` in the index lists `(id, version, revision, reason)`. Revoked
  versions cannot be installed, and `verify` flags installed revoked versions. They are not deleted,
  because projects may pin them and removal is a human decision.

### 4.5 Keys and maintainer procedure
- The maintainer generates the key offline: `minisign -G -p components.pub -s components.key`
  (strong password). The maintainer commits the public key as the keyset file. Agents never see
  production private keys.
- Signing a release index: `scripts/components/make_index.py` writes the unsigned `index.json`
  and the artifact list. The maintainer runs `minisign -S -s components.key -m <file>` on
  `index.json` and on each artifact. `scripts/components/check_release.py` then verifies
  everything with the production keyset before upload.
- Tests generate throwaway keys at run time in temporary directories (`signing.generate_keypair`,
  marked with the test comment). Test keys are never written into the repository.
  `tests/test_components_no_keys.py` fails if a minisign secret key is committed.

### 4.6 Why not python-tuf *(evidence)*
python-tuf 7.0.1 (Apache-2.0 OR MIT; depends on securesystemslib 1.6.0 and urllib3; 3.3 MB
installed) was evaluated in a throwaway environment (§12, E1):
- Offline use works. A custom `FetcherInterface` served a local repository, and a fresh
  repository refreshed and resolved a target.
- An **expired timestamp is a hard refusal** (`ExpiredMetadataError: timestamp.json is
  expired`), and the client has no override. An air-gapped site could not import an official
  bundle that is older than the timestamp lifetime. Re-signing the timestamp for every bundle
  needs an online or frequently used key.
- Four roles (root, targets, snapshot, timestamp) need re-signing with securesystemslib tooling,
  a second key toolchain next to T21's minisign.
- AeroForge has one publisher and no delegations, so TUF's role separation brings no benefit here.

Decision: a single signed index with TUF's protections that matter here (monotonic version,
expiry, hashes and lengths, threshold keysets with chained rotation), in minisign format. The
format stays mappable to TUF: index = targets + snapshot, keyset chain = root chain. Adopting TUF
later remains possible.

## 5. Store (D-038)

### 5.1 Location
The store is per user and never global. Root resolution:
1. `AEROFORGE_COMPONENTS_DIR` if set;
2. in a source checkout: `<repo>/.tools/components`, following ARCHITECTURE.md ("external solver
   binaries are built or installed into `<repo>/.tools/`");
3. otherwise the app's local data directory, using Tauri's `app_local_data_dir` for identifier
   `org.aeroforge.desktop`:
   - macOS: `~/Library/Application Support/org.aeroforge.desktop/components`;
   - Windows: `%LOCALAPPDATA%\org.aeroforge.desktop\components` (local, not roaming, because the
     store can be large);
   - Linux: `${XDG_DATA_HOME:-~/.local/share}/org.aeroforge.desktop/components`.

The store is **not inside the AeroForge home** (`AEROFORGE_HOME`). T21's datastore backup copies
the home before migrations, and the store can be gigabytes of immutable content that need no
backup.

### 5.2 Layout
```
<store>/
  store.json                         {"format": "aeroforge.components.store", "layout_version": 1}
  .lock                              exclusive lock for mutations (fcntl / msvcrt)
  sources.json                       configured remote sources (HTTPS index URLs), update setting
  trust/keyset.json                  newest verified keyset (never moves back)
  trust/index-state.json             per source: highest index version accepted + its SHA-256
  index/<source>/index.json(.minisig) + keyset-*.json(.minisig)   last verified index
  artifacts/sha256/<hex>             verified artifact archives (kept for repair and export-bundle)
  objects/sha256/<hex>/              installed, immutable trees, content-addressed by artifact hash
  installed/<id>/<version>+<rev>.json install records: the commit point of an install
  acceptances/<id>/<version>+<rev>.json  licence acceptance records (terms SHA-256, time)
  projects.json                      registered project locks (GC roots)
  downloads/<hex>.part               resumable partial downloads
  txn/<txn-id>/journal.json          in-flight transactions (staging, recovery)
  trash/                             trees being deleted
  log.jsonl                          local audit log of manager actions (never transmitted)
```
Python wheel sets install into `objects/sha256/<hex>/site-packages/`. Different versions sit
side by side because every artifact hash is its own directory.

### 5.3 Transactions, atomicity and crash recovery
Every mutation holds the store lock: `fcntl.flock` on POSIX, `msvcrt.locking` on Windows, both
standard library. The OS releases the lock when a process dies.
- **Install**:
  1. Write the journal.
  2. Download to `downloads/<hex>.part`, resuming with HTTP Range and capped at the signed size.
  3. Verify the SHA-256, size and signature, then rename into `artifacts/`.
  4. Extract or install into `txn/<id>/tree` (safe extraction, §5.4) and compare the tree digest
     with the signed `tree_sha256`.
  5. `os.replace` the tree to `objects/…`.
  6. Write the install record (temp file + `os.replace`). **This is the commit point.**
  7. Delete the journal.
- **Remove**:
  1. Write the journal.
  2. `os.replace` the record into the txn. **This is the commit point**: the component is no
     longer installed.
  3. If no other record references the object, `os.replace` it into `trash/` and delete it.
  4. Delete the journal.
- **Recovery** runs under the lock whenever the store is opened for writing:
  - a txn whose record exists is completed;
  - a txn whose record does not exist is rolled back (its staging is deleted);
  - objects that no record references and that were created by a rolled-back txn are deleted;
  - `trash/` is emptied.
  Readers never take the lock, because records appear and disappear atomically.
- **Concurrency**: two processes installing at the same time serialise on the lock. The second
  finds the component installed and reports it unchanged.

### 5.4 Safe extraction
Archives are untrusted until verified, and verified archives are still extracted defensively:
- refused entries:
  - absolute paths (POSIX `/`, Windows drive `C:`, UNC `\\`);
  - `..` components;
  - backslashes;
  - Windows-reserved names (`CON`, `NUL`, `COM1`, …) and trailing dots or spaces;
  - names that collide case-insensitively;
  - symlinks, hard links, devices and FIFOs;
- an entry count limit and a total-size limit equal to the signed `installed_size`;
- modes are reduced to `0o755` / `0o644`;
- the Python 3.12+ `tarfile` `data` filter runs in addition to these checks;
- path handling is tested with Windows-style inputs on every OS (`PureWindowsPath`).

### 5.5 Project locks, provenance and garbage collection
- `<project>/components.lock.json` pins
  `{id: {version, revision, artifacts: {platform: sha256}, origin, index: {source, version, sha256}}}`.
  `aeroforge components lock <id>[@version] --project P` writes it, and the manager registers the
  project in `projects.json`.
- Resolution for a project: the lock decides the version. If it is not installed, the error says
  exactly what to install. Without a lock, the highest installed version is used, and
  `resolve()` reports that it was unpinned.
- `component_provenance()` returns `{id, version, revision, platform, artifact_sha256, origin,
  index_version, trust_root}` for result records. The graph puts it into each result's solver
  identity when the adapter layer is wired (§10.4).
- Garbage collection runs **only** on the explicit `aeroforge components gc` command:
  - it removes installed versions that no registered project lock references;
  - it removes cached artifacts of removed components;
  - a registered project whose directory is missing (for example an unmounted drive) still
    protects its pins unless the user passes `--forget-missing`;
  - `remove` refuses a pinned version unless `--force` is given.

## 6. Isolation (D-038)

- **Binaries** are relocatable. XFOIL and AVL are linked with
  `-static-libgfortran -static-libgcc -static-libquadmath`, so they depend only on the OS C
  library. *(evidence: `otool -L` / `ldd` listing recorded in provenance at build time)*. They
  run from the store by absolute path, inside the adapter's per-run work directory.
- **Python components** are verbatim PyPI wheel sets (the upstream SHA-256 of each wheel is
  recorded). They are installed into their own `site-packages` directory per component with
  `installer` (pypa; MIT), which never runs package code. They are activated into the **single
  pinned runtime** with `site.addsitedir` when an adapter needs them. Chosen on evidence:
  - AeroForge's NeuralFoil and AeroSandbox adapters run **in process**
    (`aeroforge.solvers.aero.neuralfoil` on `feat/avl-xfoil`). A separate interpreter per
    component would turn them into IPC adapters.
  - The NeuralFoil closure beyond the runtime's NumPy and SciPy is 18 wheels and 98.1 MB
    compressed on macOS arm64; casadi alone is 55.3 MB *(evidence E2)*. A per-component
    environment would also duplicate NumPy and SciPy, which are already in the runtime.
  - The wheel set is resolved at build time against the **runtime's own lock**: the
    distributions the runtime provides are excluded, and their exact versions are recorded in
    `requires.python.runtime_provides`. Install refuses a runtime whose interpreter, ABI or
    provided versions differ. Activation refuses a second component that ships a conflicting
    version of the same distribution.
- **Nothing global**: no PATH, registry, shell-file, system-package or environment-variable
  change. Discovery is by component id and version through the store API, never through PATH.
  Tests assert that install and remove write nothing outside the store and leave `os.environ`
  unchanged.

## 7. Licences (D-039)

- At **build time**, `scripts/components/*` evaluate every artifact's licence with
  `scripts/license_audit.py` against `licenses/policy.toml`:
  - wheel sets: every wheel's METADATA and licence files, exactly as the environment audit does,
    with `distributed = True`;
  - binaries and datasets: an `[[override]]` with ecosystem `component` and its evidence.
  The verdict, reasons and the SHA-256 of `policy.toml` go into the manifest, which the
  maintainer signs.
- **Strict semantics**, because component distribution *is* redistribution: only `pass` and
  `accepted` are installable. `needs-review` and `violation` are refused at build time (the
  component is left out of the index unless `--allow-blocked` produces a non-installable entry
  for display) and refused again at install time.
- `requires_acceptance`: the terms are shown, and install needs an explicit human acceptance
  (`--accept-licence`). The acceptance record keeps the terms' SHA-256 and the time, locally only.
- **Upstream-only** (`redistribution = upstream-only`): for data whose terms do not allow
  AeroForge to redistribute it. The artifact URL is the upstream URL. The download is
  user-initiated (`install --from-upstream`), HTTPS-only, and verified against the upstream
  SHA-256 pinned in the signed manifest.
- **UIUC airfoil coordinates** carry no licence (T22, `docs/design/airfoil-workspace.md` §3 on
  `feat/airfoil-workspace`). They are **never bundled** in any component. They are offered only
  through T22's user-initiated per-file fetch, which writes a provenance record. The manager adds
  no UIUC entry.
- **Data inside redistributed wheels**: a wheel can carry data whose licence differs from the
  package licence. The AeroSandbox 4.2.10 wheel ships UIUC-derived coordinates
  (`geometry/airfoil/airfoil_database/`, verdict needs-review / not-used) and other data rows
  marked not-used or must-not-ship in `licenses/data-and-models.md`. The catalogue definition
  therefore lists `exclude` paths per wheel, each with the data-and-models row as its reason.
  - The build script removes these paths and rewrites the wheel's `RECORD`.
  - It **fails if an excluded path is not found**, so that a change in the upstream layout gets
    noticed.
  - It records the upstream wheel's PyPI SHA-256, the list of removed files with their hashes,
    and the filtered wheel's SHA-256.
  - A filtered wheel is labelled `modified: true` in provenance.
- **Policy state as found on main (2026-12-10)**: the `casadi` 3.8.2 and `matplotlib` 3.11.2
  overrides are `needs-review`. D-016 holds the casadi evidence. D-021 accepts matplotlib, and
  the policy change for it is on `feat/service`. Under strict semantics, a wheel set that contains
  either one is **blocked** until its override is resolved in `licenses/policy.toml`. The
  manager does not change those overrides. It reports the block and its reasons, and the
  maintainer decides.
- **GPL binaries ship with corresponding source**: every `solver-binary` artifact with a
  GPL/LGPL/AGPL licence must name a `role: source` artifact in the same manifest. That artifact
  holds the verified upstream tarball, the patches, the build script and the recipe. Index
  generation refuses a manifest without it, and `export-bundle` always includes it.

## 8. Interfaces (D-040)

### 8.1 Python API (`aeroforge.components`)
`ComponentManager(root=None, trust_root=None, ssl_context=None)` provides:
- `sources()`, `refresh(source=None)`, `available()`, `installed()`, `info(id)`;
- `install(id, version=None, *, accept_licence=False, from_upstream=False)`, `update(id=None)`,
  `verify(id=None)`, `remove(id, version=None, force=False)`;
- `export_bundle(path, ids)`, `import_bundle(path, install=True, allow_expired=False)`;
- `register_external(id, path)`, `gc(forget_missing=False)`.

Project functions: `lock(project_dir, id, version=None)`, `resolve(id, project_dir=None)`,
`find_executable(id, name, project_dir=None)`, `activate_python(id, project_dir=None)` and
`component_provenance(resolved)`.

### 8.2 CLI
```
aeroforge components list [--available] [--json]
aeroforge components info ID [--json]
aeroforge components install ID[@VERSION] [--accept-licence] [--from-upstream] [--bundle PATH]
aeroforge components update [ID] [--check]
aeroforge components verify [ID] [--json]
aeroforge components remove ID[@VERSION] [--force]
aeroforge components export-bundle OUT.tar ID... [--with-dependencies]
aeroforge components import-bundle BUNDLE.tar [--no-install] [--allow-expired]
aeroforge components lock ID[@VERSION] --project DIR
aeroforge components register-external ID PATH
aeroforge components gc [--forget-missing] [--dry-run]
aeroforge components sources [add URL | remove ID | updates on|off]
```
The `aeroforge` umbrella command is on `feat/service` (PR #31). This branch ships the same
grammar as `aeroforge-components` and `python -m aeroforge.components`, plus a
`register(subparsers)` hook, so the umbrella CLI mounts it with one line when PR #31 merges.
Exit codes: 0 ok; 1 verification or operation failed; 2 usage; 3 blocked (licence, platform,
trust); 4 not found.

### 8.3 Guided installation of external tools
When no artifact exists for the host platform, `install` prints the component's `guidance`
for that platform. Examples: on Windows, XFOIL and AVL are built from the recipe under MSYS2;
on Linux, glibc older than the artifact's floor. The guidance gives step-by-step instructions,
detection and the expected version. `register-external ID PATH` then:
- runs the `detect` smoke test with the file at `PATH` (no PATH lookup);
- checks the version against the manifest's expected version;
- records the file's SHA-256, size and detected version as an `origin: external` install record.

`verify` re-hashes the file and reports a change as `modified`. External components carry
`trust: user-provided` in provenance; they are never signed by AeroForge.

### 8.4 Service HTTP / MCP layer
`aeroforge.components.service_api` is a thin module.
- `TOOLS`: name, tier, argument schema and handler.
  - **read** tier: `components_list`, `components_info`, `components_verify`. Agents may call
    these.
  - **human** tier: `install`, `update`, `remove`, `import_bundle`, `export_bundle`, `lock`,
    `register_external`, `gc`.
- `agent_tools()` returns only the read tier. This follows D-019's human/agent split
  (`feat/model-graph`): agents may list and inspect, and installing or removing needs the human.
- `build_router(require_human)` returns a FastAPI router. The read routes use the service's
  normal authentication; the human routes require the `require_human` dependency, which PR #31's
  session model provides when wired.
- Before PR #31 merges, the module is tested on its own and in a throwaway local merge with
  `origin/feat/service`. That merge is never pushed.

## 9. Offline operation and updates (D-040)

### 9.1 Bundles
`aeroforge-components-bundle` is an uncompressed tar, because the artifacts are already
compressed:
```
bundle.json                       table of contents (unsigned, never trusted)
index.json, index.json.minisig    the signed index exactly as published
keysets/keyset-<N>.json(.minisig) transition records needed to reach the index keyset
artifacts/<sha256>.<ext>          artifacts, payload + source
artifacts/<sha256>.<ext>.minisig  their signatures
```
- **Authenticity comes from the maintainer signatures inside the bundle**, which are verified
  exactly as online (§4). So a user can export a bundle on a connected machine and carry it to an
  air-gapped one without any key.
- Import extracts the bundle into a fresh txn directory with the safe extractor (§5.4). It
  verifies the index, then installs through the same code path as a download, with the bundle as
  the source.
- `export-bundle` takes the listed ids, their dependencies, and the source artifacts of copyleft
  binaries, from the artifact cache, or downloads them first when online.

### 9.2 Pre-seeding by T21 installers
The desktop installer ships an official bundle (or several) as a resource. On first start, it
runs `python -I -m aeroforge.components import-bundle <resource>/components.tar --json` against
the default store. Effects:
- the pre-seeded components are verified exactly like any other bundle;
- they are registered with `origin: bundle`;
- the user can update or remove them like any other component.

T21 needs:
- the production keyset in `python/aeroforge/components/trust/keyset.json`;
- the CA trust for HTTPS in the bundled runtime;
- `AEROFORGE_COMPONENTS_DIR` left unset, so the platform default applies.

### 9.3 Update checks, network and telemetry
- `sources.json` lists HTTPS index URLs. No production URL is configured until hosting is
  decided (open item §13). Until then `update` reports "no source configured" and exits 0.
- Update checks are **opt-out**: `updates: on` is the default and `sources updates off`
  disables them. A check fails silently when offline. A failure goes to `log.jsonl` and appears
  in `list --available` as "last check failed at …"; there is no error popup.
- What a check sends: `GET <index URL>` and `GET <index URL>.minisig` with
  `User-Agent: aeroforge-components/1`, `Accept: */*`, and no query string, cookies, tokens,
  version, platform or identifier. Artifact downloads use `GET <artifact URL>` and optionally
  `Range`. Redirects must stay on `https`, with at most 5 hops. Socket timeouts are 15 s for the
  index and signatures, and 60 s for artifact downloads.
- Everything installed works without a network: resolution, activation and `verify` read only
  the store.

## 10. Build and packaging scripts

All scripts are under `scripts/components/`, run on a maintainer or build host, and never run
on users' machines.

| Script | Produces |
|---|---|
| `build_solver.py --solver xfoil\|avl [--recipe-ref REF] [--docker IMAGE]` | payload `tar.xz` (binary, licence, provenance) and source `tar.xz` (upstream tarball, patches, recipe) |
| `build_wheelset.py --component neuralfoil --platform P --python 3.13` | `wheelset.tar` from `uv.lock`, licence verdict per wheel |
| `build_dataset.py --component aeroforge-benchmarks [--source-ref REF]` | dataset `tar.xz` with licence evidence per file |
| `make_index.py --built DIR --version N --expires DAYS` | unsigned `index.json` from catalogue definitions and built fragments |
| `sign_test.py` | signs with a throwaway key, for local end-to-end tests only (refused for production paths) |
| `check_release.py --keyset FILE DIR` | verifies a signed release directory exactly as the client does |

Coordination with other branches:
- The XFOIL and AVL recipes are `scripts/build_xfoil.sh`, `scripts/build_avl.sh` and
  `patches/` on `feat/avl-xfoil`. `build_solver.py` takes them from a git ref with `git archive`
  (default `origin/feat/avl-xfoil`; `HEAD` once that branch merges), so they are not duplicated.
  Their blob hashes are recorded in provenance.
- The benchmark dataset is taken from `origin/feat/benchmarks` the same way.

Catalogue definitions (static metadata, licence evidence, guidance) live in
`packaging/components/<id>.json`. The measured outputs (sizes, hashes, platform facts) are
committed in `packaging/components/built/` so that the measurements are on record. The binaries
themselves are not committed: hosting is an open item.

## 11. Initial catalogue

| Component | Kind | Platforms built here | Notes |
|---|---|---|---|
| `xfoil` 6.99.0 | solver-binary + source | macos-aarch64, linux-aarch64 (Docker) | GPL-2.0-or-later; recipe from `feat/avl-xfoil` |
| `avl` 3.52.0 | solver-binary + source | macos-aarch64, linux-aarch64 (Docker) | GPL-2.0-or-later; recipe from `feat/avl-xfoil` |
| `neuralfoil` 0.3.3 | python-wheels (weights inside the wheel) | macos-aarch64 (cp313) | MIT; closure includes AeroSandbox (UIUC and other unlicensed data removed, §7), casadi and matplotlib (licence status §7, D-039) |
| `aeroforge-benchmarks` | dataset | any | NACA/NASA transcriptions from `feat/benchmarks` |
| SU2, JSBSim | — | **not available** | planned; listed only if built and verified here (§13) |
| UIUC coordinates | — | **never bundled** | T22's user-initiated per-file fetch with provenance; not a component |

Windows and macOS x86_64 artifacts are not built on this host. Users there get the guided path
(§8.3) until a release build produces artifacts. Measured sizes are in
`validation/reports/components.md` and `packaging/components/built/`.

## 12. Evidence log
- **E1, python-tuf**: `uv run --isolated --with tuf==7.0.1 --with cryptography python -I exp.py`.
  A fresh 1-key repository served through a custom `FetcherInterface` printed `fresh OK 8`. With
  the timestamp expired a day earlier it printed `expired-timestamp REFUSED ExpiredMetadataError
  timestamp.json is expired`. Installed size: tuf 192 575 B, securesystemslib 2 692 045 B,
  urllib3 450 637 B.
- **E2, NeuralFoil closure**: computed from `uv.lock` (neuralfoil 0.3.3 closure minus numpy and
  scipy, macOS arm64 cp313 wheels). 18 wheels, 98 108 709 bytes compressed, of which
  casadi-3.8.2-cp311-abi3-macosx_11_0_arm64 is 55 270 219 bytes.
- Further measurements (build times, artifact sizes, `otool`/`ldd` output, install times) are
  recorded in `validation/reports/components.md` as they are made.

## 13. Open items
- **Production keys**: the maintainer generates the components key offline and commits
  `python/aeroforge/components/trust/keyset.json`. A 2-of-n keyset is recommended (§4.3).
- **Hosting**: index and artifact URLs. GitHub Releases assets work once the repository is
  public. A private repository needs authentication, which the client must never carry (same as
  T21 R14).
- **T21 integration**: the pre-seed call (§9.2), CA trust in the bundled runtime, and the
  Components window in the desktop UI, which calls the service API.
- **Adapter wiring**: when `feat/avl-xfoil` merges, `solvers.execution.find_executable` consults
  `aeroforge.components.find_executable` first (one call). Once the store holds the tool, the
  `.tools/bin` and PATH fallbacks become developer-only.
- **Owner**: the licence of AeroForge's own data compilations
  (`licenses/data-and-models.md`, "pending-owner"), which affects the benchmark dataset's
  expression.
