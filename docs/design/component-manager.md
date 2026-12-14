# Design: integrated solver and component manager (T23)

Status: **implemented** (2026-12-10): the library, CLI, service layer, schemas, build scripts and
the initial catalogue are on this branch. Design choices are documented in §§3–9 below.
Branch `feat/component-manager`. This document is the contract that T21 (`feat/desktop`) uses to
pre-seed components and to wire the manager into the desktop app. Sections marked
*(evidence)* cite a measurement made on this branch; the commands are in §12.

## 1. Requirements and where each is met

| # | Requirement (binding) | Where |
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

## 3. Component model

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
| `variant` | optional `{family, name, summary}`: this component is one build of a program that has several (§3.1) |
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

### 3.1 Variants and dependency components

Some programs come in builds that differ in capability, not in version. SU2 is built serial,
with OpenMP and with MPI (T22-05). The manager never picks the smallest one for the user:

- Each variant is **its own component** (`su2-serial`, `su2-omp`, `su2-mpi`), with its own
  artifacts, licence verdict, provenance and `dependencies`. All three carry
  `variant: {family: "su2", name: …, summary: …}`, and `info` reports it, so the UI shows one
  family and lets the user choose (and explains what each gives, e.g. "distributed memory").
- A shared runtime that is large or has its own licence is a **dependency component**: Open MPI
  (119–128 MB installed, T22-05) is `openmpi`, and `su2-mpi` declares
  `dependencies: [{id: "openmpi", versions: ">=5.0.11,<5.0.12"}]` (the release whose client
  libraries it bundles, §11.1). `install su2-mpi` installs it first; `export-bundle` includes it
  (`--with-dependencies` is the default). A dependency is a separate payload: no file of one
  component loads a library from another component's tree (binscan refuses such run paths, §6);
  the dependant runs the dependency's *programs* by absolute path, resolved through the store.
- **The whole closure is checked before anything is fetched (VC-09/VC-10).**
  `plan_install(id)` resolves the dependency closure (dependencies first) and runs every policy
  check (revocation, licence verdict, redistribution, expiry, platform and OS floor, Python
  runtime, disk space for the total) on the dependant and every dependency that is not
  installed yet. Only then does `install` download anything. A refused dependency refuses the
  dependant with a message naming both ("su2-mpi … cannot be installed: its dependency openmpi
  … is refused: …"). `import-bundle` applies the same rule offline: a component is installed only
  if every dependency is installed already or installable from the same bundle, and
  `import-bundle --id X` installs X's closure.
- Variants install **side by side**: different ids, different store objects. An index may not
  give one `(family, name)` to two ids (enforced by the client).
- Small runtime libraries used by one component only (`libgomp`, `libstdc++` for `su2-omp`) are
  bundled in that component's payload under `lib/`, with their licence texts (§6, §7).

## 4. Signatures and trust

### 4.1 Format and library
- Signatures use the **minisign** format (Ed25519, with the BLAKE2b-512 prehashed variant `ED` and
  the legacy variant `Ed`). The Ed25519 primitive comes from `cryptography` (pyca; Apache-2.0 OR
  BSD-3-Clause), and BLAKE2b from `hashlib`. AeroForge only parses the documented file layout
  (`aeroforge.components.signing`); it implements no cryptographic primitive.
- Interoperability is tested against `rsign2` (the minisign author's Rust implementation) as an
  oracle: signatures made by `rsign` verify in AeroForge, and AeroForge's test signatures verify in
  `rsign`.
- This is the format of T21's updater (tauri-plugin-updater, minisign; see `docs/design/desktop-updater.md`), so the maintainer uses one tool and one set of procedures for both.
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
    Over the network it fetches one transition at a time and verifies each before fetching the
    next, and it follows at most `MAX_KEYSET_TRANSITIONS` (32) rotations in one refresh: the
    target version comes from the not-yet-verified index, so a hostile mirror gets at most one
    request pair past the last valid link (round-2 R2-T1).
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

## 5. Store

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
  .index.lock                        short lock ordering readers and writers of index/ and trust/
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
     with the signed `tree_sha256`. An existing `objects/…` tree is reused only if its digest
     equals the signed `tree_sha256` (or, for an artifact without one, the digest a record of
     the same object recorded); otherwise it is damaged, or left behind with nothing vouching
     for it (a tree kept because it was in use on Windows), and is moved to `trash/` and
     extracted afresh. If it cannot be moved (in use), the install is refused with `InUseError`.
  5. `os.replace` the tree to `objects/…` (a sharing conflict, such as a scanner reading the
     new files on Windows, is retried as for any store file).
  6. Write the install record (temp file + `os.replace`). **This is the commit point.**
  7. Delete the journal.
- **Remove** (#160):
  1. Write the journal.
  2. If no other record references the object, `os.replace` its tree into the txn
     (`txn/<id>/object`). On Windows this fails while another process holds a file of the tree
     open without `FILE_SHARE_DELETE` (how Python and most programs open files: a `verify`
     hashing the tree, a program reading its data). After a short retry the txn is deleted and
     the remove refused with `InUseError` ("in use; close the program and try again"):
     **nothing was committed**.
  3. `os.replace` the record into the txn. **This is the commit point**: the component is no
     longer installed.
  4. Move the tree into `trash/` and delete it; delete the licence acceptance; delete the txn.
     Nothing after the commit point fails the remove: an acceptance that cannot be deleted now
     (a reader holding it on Windows) keeps the txn, and recovery of the committed remove
     deletes it, so a reinstall always asks for the licence again.

  Step 2 needs every install record: if one cannot be read (damaged, or held open on Windows
  past the retry), whether the object is shared is unknown, and the remove is refused with
  `UnreadableRecordsError`, nothing changed. A sharing conflict on the record at step 3 moves
  the tree back and raises `InUseError`. Removing several revisions stops at the first that
  cannot be removed, and the error names the revisions already removed.

  Windows has a second case: a running program's image can be moved, with its directory, but
  not deleted until the program exits. Such a remove commits; what cannot be deleted stays in
  `trash/` ("pending trash") and every later recovery and `gc` deletes it once the program has
  exited (`gc` lists it in `pending_trash`). Nothing refers to `trash/`: no record, and it is
  not in `objects/`, so a reinstall of the same artifact extracts and verifies a fresh tree.

  Before this, the tree was moved after the commit point, and a failed move raised there: the
  record was committed as removed, the tree stayed in `objects/` and the txn could not finish,
  so every later mutation failed in recovery with the same `PermissionError`. Moving the tree
  first keeps the recovery rule unchanged (the record decides) and turns the case that cannot
  proceed (an open file) into a refusal before the commit point; the case that can proceed (a
  running program) commits and defers only the deletion of files the store no longer refers
  to. On POSIX open and running files can be moved and deleted, so a remove behaves as before.
  `gc` keeps a version whose tree cannot be moved (listed in `in_use`) and removes the rest; a
  later `gc` removes it. `gc` also deletes object trees that no record references, but only
  when every record could be read: with an unreadable record `gc` deletes nothing except the
  trash, lists the records in `unreadable_records` and exits 1, because a tree or artifact
  used only by that record would look unused.
- **Trust snapshot** (#161): `index/<source>/` (index, signature, keyset transitions,
  `origin.json`), `trust/keyset.json` and `trust/index-state.json` are read together: an index
  verifies only with its own signature and is checked against the rollback state. Accepting an
  index (refresh, bundle import) writes them as one step: each file is staged in a txn
  (`txn/<id>/stage/`), `commit.json` listing them is written (**the commit point**), and they
  are moved into place under `.index.lock`. Readers (`stored_sources`, behind every install,
  list and info) read and verify every file of the snapshot under `.index.lock`, so they never
  see one version's index with another's signature or rollback state. The lock is held for file
  reads and writes only, never for a download; the store lock may be held when it is taken,
  never the other way round. A retry or a re-read always verifies again in full.

  `commit.json` is written and the files moved under one hold of `.index.lock`, so a committed
  txn that still has staged files means the move failed partway (an I/O error, a file held open
  past the retry on Windows) or was cut short by a crash. Such an update is completed before
  the snapshot is read or changed again, which is what keeps the guarantee above true at all
  times:
  - a reader moves the remaining staged files into place under `.index.lock` before it reads
    (they were verified before the commit point, no newer update can have started since, and
    the reader verifies the result as always); if it cannot, it refuses to read;
  - recovery completes it, and if it cannot, raises: every mutation, and with it every newer
    index, is refused until the update is complete. (Letting the store go on would allow a
    newer index to be accepted in full and the older update to be completed over it later,
    putting an older rollback state under a newer index: an older index would then be accepted
    again.)
  Only files inside `index/` and `trust/` may be named by `commit.json` (at least two path
  components; never the directories themselves). A bundle export reads the index, signature and
  keysets under `.index.lock` too, and refuses an index refreshed since its contents were chosen.
- **Files in use on Windows.** Windows refuses to replace a file another process has open, and
  to open a file whose replacement is pending. `.index.lock` that cannot be opened because the
  store is read-only (`EACCES`, `EPERM`, `EROFS`) is skipped (no one can be writing); any other
  error opening it is raised. Every replacement and read of a store file retries
  such a sharing conflict for a bounded time (`aeroforge.project.fsutil.replace`, `read_shared`
  and `unlink_shared`, at most 2 s: the same rule as the project store, which also counts the
  bare `EACCES` that `open()` reports); on POSIX nothing is retried. A directory that holds an
  open file is retried for 0.5 s only, then reported as in use.
- **Decisions are made under the lock.** Every operation that acts on an install record reads
  it while holding the store lock: `remove` (VC-16), `install`'s returned record, and
  `lock_component`, which chooses the version to pin under the lock so a concurrent remove
  cannot leave a pin on a removed version (R2-S3). `verify` hashes trees and runs smoke tests
  without the lock (they can take minutes); a result other than `ok` is confirmed under the
  lock, and a component removed or replaced meanwhile is left out instead of being reported
  `failed`. File-system errors become `failed` results, never raw exceptions (R2-S4). "Replaced"
  is decided by the record's `install_id`, a random 128-bit value written by every install
  (and by `register-external`): a remove and reinstall of the same version within one second
  writes a record with the same version and the same mtime, but never the same `install_id`;
  the reinstalled component is verified again (at most three times) instead of being reported
  `failed` (R3-S2).
- **Recovery** runs under the lock whenever the store is opened for writing:
  - an install txn whose record exists is completed; one whose record does not exist is rolled
    back (its staging is deleted);
  - a remove txn whose record is gone is completed (its staged tree is deleted); one whose
    record still exists is rolled back: its staged tree is moved back into `objects/`;
  - an index txn with `commit.json` is completed (the staged files still there are moved into
    place under `.index.lock`); if that fails, recovery raises and no mutation runs until it
    succeeds. One without `commit.json` is rolled back. A `commit.json` naming anything but a
    file inside `index/` or `trust/` refuses the whole txn;
  - objects that no record references and that were created by a rolled-back txn are deleted
    (one still in use on Windows is kept and logged, for a later `gc`: recovery never fails
    because a program is running). If any record cannot be read, the object is kept;
  - a remove txn whose record is gone deletes the licence acceptance and moves its staged tree
    into `trash/` first;
  - `trash/` is emptied (what a running program still holds stays until a later recovery).
  Readers never take the store lock, because records appear and disappear atomically; they take
  `.index.lock` only to read the trust snapshot.
- **Concurrency**: two processes installing at the same time serialise on the lock. The second
  finds the component installed and reports it unchanged.

### 5.4 Safe extraction
Archives are untrusted until verified, and verified archives are still extracted defensively:
- refused entries:
  - absolute paths (POSIX `/`, Windows drive `C:`, UNC `\\`);
  - `..` components;
  - backslashes;
  - Windows-reserved names (`CON`, `NUL`, `COM1`, …) and trailing dots or spaces;
  - names that collide case-insensitively or after Unicode NFC normalisation;
  - a member below an earlier *file* member (`x` then `x/y`, also `X/y` when names fold
    together), refused as an unsafe archive (R2-S2);
  - symlinks, hard links, devices, FIFOs and sparse members;
- an entry count limit and a total-size limit equal to the signed `installed_size`;
- modes are reduced to `0o755` / `0o644`;
- the Python 3.12+ `tarfile` `data` filter runs in addition to these checks;
- metadata headers are bounded where `tarfile` reads them: a `TarInfo` subclass checks each pax
  or GNU long-name header's size (at most 1 MiB) and a run of at most 8 such headers before
  `tarfile` reads it whole, so `tarfile` itself decides where each header lies. (A first
  version walked raw ustar sizes beforehand; a pax `size` record could desynchronise that walk
  from `tarfile`, R2-S1.)
- pax *global* headers (`g`) are read by the extractor itself, not by `tarfile`: their record
  framing is checked, a global header that sets a member field (`path`, `linkpath`, `size`,
  `uid`, `gid`, `uname`, `gname`, `mtime`) or any `GNU.sparse.*` key is refused, and their
  content (a `git archive` commit id, for example) is discarded. Each member's `pax_headers`
  keeps only the fields `tarfile` applies, so metadata held in memory is bounded by the header
  limits above, whatever the number of headers (`tarfile` would otherwise copy every global
  header into every later member: 105 KB of xz reached 701 MiB, R3-S1);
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

## 6. Isolation

- **Binaries** are relocatable. XFOIL and AVL are linked with
  `-static-libgfortran -static-libgcc -static-libquadmath`, so they depend only on the OS C
  library. *(evidence: `otool -L` / `ldd` listing recorded in provenance at build time)*. They
  run from the store by absolute path, inside the adapter's per-run work directory.
- **Relocation rule** (every native payload, enforced by `scripts/components/binscan.py` in
  `build_solver.py` *and* in `check_release.py`, so a component built by any recipe is gated
  before it is signed). A Mach-O or ELF file in a payload may reference only:
  - OS libraries: `/usr/lib/…` and `/System/Library/…` on macOS; glibc's own libraries by
    soname on Linux (`libc.so.6`, `libm.so.6`, `libpthread.so.0`, `libdl.so.2`, `librt.so.1`,
    the loader, …);
  - files inside the payload, through `@rpath`/`@loader_path`/`@executable_path` or a
    `$ORIGIN` run path, which must resolve to a file that is present.
  Absolute `LC_RPATH`s, `RPATH`/`RUNPATH`s, absolute install names of bundled dylibs, and
  references to `/opt/homebrew`, `/usr/local` or the build directory fail. A recipe that links
  shared runtimes (Open MPI, `libgomp`, `libstdc++`) copies them into `lib/`, rewrites the
  references with `install_name_tool -change/-id/-add_rpath @loader_path/../lib` (macOS, then
  `codesign --force --sign -`) or links with `-Wl,-rpath,'$ORIGIN/../lib'` (Linux), and
  includes their licences. The scanner is pure Python, so a Linux payload is checked on a macOS
  host too, and nothing from the payload runs. Since the verification round (VC-03..VC-08):
  - **paths are compared lexically after normalisation**: a reference containing `..` or `.`
    segments, `//`, or one that leaves the payload (`@loader_path/../../..`,
    `$ORIGIN/../../x`) is refused; `/usr/lib/../../opt/x` is *not* an OS library;
  - **every architecture slice is read**: thin Mach-O, `FAT_MAGIC` and `FAT_MAGIC_64`
    universal files; the CPU type (Mach-O `cputype`, ELF `e_machine`, PE `Machine`) must match
    the artifact's declared platform;
  - **ELF is read from program headers** (`PT_LOAD`, `PT_DYNAMIC`, `PT_INTERP`; dynamic string
    table and `DT_VERNEED`/`DT_VERDEF` through their virtual addresses), with the section
    headers as a fallback only, so a stripped binary without section headers is still scanned.
    `PT_INTERP` must be the platform's system loader (`/lib/ld-linux-aarch64.so.1`,
    `/lib64/ld-linux-x86-64.so.2`, or the `/lib64`, `/usr/lib` forms of those);
  - **Windows PE** files get a minimal import scan (import and delay-import tables): each DLL
    must be a Windows system DLL or a file next to the importing binary, and an import by path
    must be a canonical `C:\Windows\System32\…` path (no `.`, `..` or empty segment, no
    forward slash; R2-P1);
  - **loader inputs beyond the load commands are checked like load paths (round 2)**: Mach-O
    `LC_DYLD_ENVIRONMENT` (dyld applies it to a main executable) may set only `DYLD_*_PATH`
    variables whose every entry stays inside the payload through `@loader_path` or
    `@executable_path`; any other variable or path is a problem (R2-B2). ELF
    `DT_AUXILIARY`/`DT_FILTER` filtees are loaded by ld.so like `DT_NEEDED` entries and follow
    the same rules (R2-B3), and so are the modules of ELF `DT_AUDIT`/`DT_DEPAUDIT`, which ld.so
    loads as auditors: each colon-separated entry is checked on its own (R3-B1).
    `@executable_path` in a payload without an executable is a problem, because dyld resolves
    it against the host program (R2-B4). The version-needs table is bounded in total (65 536
    entries), not only per loop (R2-B1). Anything not recognised as native is ignored; a file that looks native but
    cannot be parsed is a problem ("unreadable native file"), never a pass;
  - **the parser is bounded**: every offset, count and loop is checked against the file size
    and a fixed limit, and the only exception it raises is `ValueError`. A seeded fuzz of 4 000
    mutated Mach-O/ELF/PE files (and 40 000 more) gives 0 crashes and 0 hangs; on 358 ELF
    files of the `gcc:14` image the parsed `NEEDED`, run paths, `SONAME`, interpreter and
    version needs/definitions agree with `readelf` *(evidence E8)*.
- **OS floors are measured, declared and enforced.** The scanner measures the highest
  `LC_BUILD_VERSION` minimum over all Mach-O files and the highest `GLIBC_x.y` version needed by
  any ELF file; the artifact's declared `macos_min` / `libc_min` must be at least that (release
  check). The client refuses an artifact whose floor the host does not meet, with the guidance
  text (`PlatformError`, CLI exit 3; *evidence E6*). Recipes set
  `MACOSX_DEPLOYMENT_TARGET` to the policy's macOS floor (below); a static runtime archive with
  a newer deployment target raises the floor, and `build_solver.py` measures that too (§11
  notes). The PE subsystem version is measured as the Windows floor.
- **The floor is the measured maximum, and the policy holds it (D5).** The supported OS
  minimums are the maximum of the floors measured on everything shipped, with
  `packaging/components/platform-policy.json` as the single source of truth. Measured on the
  catalogue (`validation/scripts/measure_platform_floors.py`,
  `validation/reports/components-platform-floors.json`; §12 E10): **macOS 26.0**, set by the
  statically linked Homebrew GCC 16.2.0 runtime (every object in `libgfortran.a` and
  `libquadmath.a` has minos 26.0), and **glibc 2.38**, set by `__isoc23_strtol` in the `gcc:14`
  image's static `libgfortran.a` (and `fmod` in AVL). No Windows artifact exists, so the policy
  sets no Windows floor. This supersedes the earlier macOS 15.0 / glibc 2.35 baseline taken from
  T21's desktop settings.
  - A payload whose declared or measured floor is above the policy is refused by
    `build_solver.py` (unless `--allow-floor-above-policy`, which records
    `release_eligible: false`; `make_index.py` then leaves it out of every non-test index) and
    by `check_release.py`. Raising the floor is therefore a policy change with a new
    measurement, never a side effect of a build.
  - `tests/test_components_build.py::test_policy_equals_the_measured_catalogue_floor` reads every
    committed build fragment and fails both if a build needs more than the policy and if the
    policy is higher than anything shipped needs (exact equality with the measured maximum).
  - The desktop app's `minimumSystemVersion`, `MIN_MACOS` and Linux baseline must equal the
    policy; the matching test lives on `feat/desktop` (#36) once both branches merge.
  - Not yet components, measured for reference: T22-05's SU2, Open MPI and Construct2D macOS
    builds (on `feat/airfoil-cfd`) have minos 26.0 as rebuilt with a deployment target
    (re-measured in round 3; the first builds, without one, had 27.0–27.2); their own
    dependencies (macOS system libraries; Homebrew GCC 16.2.0 `libgomp`/`libstdc++`, minos
    26.0) allow 26.0, and the policy is not raised for them. Their Linux builds need glibc 2.38 (within the policy) and `GLIBCXX_3.4.32`/
    `CXXABI_1.3.9`, so `libstdc++` must be bundled with them or the requirement stated (D7).
- **C++ runtime versions are measured (D7).** Besides `GLIBC_*`, the scanner records every
  `GLIBCXX_*`, `CXXABI_*` and `GCC_*` version a binary needs (`version_needs` in provenance).
  When the needed file is bundled in the payload (`lib/libstdc++.so.6`), the bundled file must
  define each needed version (from its `DT_VERDEF`); otherwise the build fails. A component that
  links `libstdc++` from the OS instead is held to the OS floor like glibc.
- **Statically linked code is declared and noticed (D8).** Static linking leaves no reliable
  trace in a binary, so it is declared: the definition lists `build.static_libraries` (each with
  a link `flag` such as `-static-libgfortran` or an `archive` pattern such as
  `libPlt\w*\.a$`, its licence and the licence files shipped with it). Every compiler call
  goes through `scripts/components/ccwrap`, which logs it with its working directory and
  `LIBRARY_PATH`; `scripts/components/linkcheck.py` (called by `build_solver.py`) **fails if
  any static flag (`-static*`, `-Bstatic`) or any archive that reaches a link is undeclared**.
  Two independent layers decide, since there are many ways to spell an archive into a link
  (round 3 found 8 ld64 and 9 GNU ld spellings the first argument parser missed, R3-L1):
  - **the linker's own record.** For every link call, `ccwrap` adds `-Wl,-map,FILE` (ld64) or
    `-Wl,-Map=FILE` (GNU ld) and logs the map's path. The map lists every input the linker
    actually loaded, after response files, `-filelist`, `LIBRARY_PATH`, linker scripts and
    the driver's own directories have been applied; `linkcheck.map_archives` reads its object
    list (ld64 `# Object files:`, `[ n] path(member)`; GNU ld "Archive member included to
    satisfy reference"), and each archive named there must match a declared `archive`
    pattern. Builds call it with `require_maps=True`: a link without a readable, understood
    and complete map fails. An entry `ARCHIVE(MEMBER)` is split at the parenthesis that
    balances its last one, so a member `x(1).o` or a directory `build(1)/` keeps its archive;
    an entry that cannot be split exactly makes the map "not understood" (R4-L2). An ld64 map
    must carry its `# Sections:` and `# Symbols:` sections after the object list, and a GNU
    map its `Memory Configuration` after the archive list, so a cut map is refused (R4-L3).
    Each map has a random name (`mktemp`), no two links may name one map, and builds delete
    the maps once read (R4-L3). This is what found `libemutls_w.a` (macOS) and `libgcc_eh.a` (Linux), parts of
    the GCC runtime that `-static-libgcc` pulls in and the argument list never names; the
    libgcc entries now declare them;
  - **which calls are links (R4-L1).** `ccwrap` and `linkcheck.is_link` apply one rule (a test
    compares them on 1 981 argument lists). Option values are skipped (`-o`, `-MF`, `-MT`,
    `-MQ`, `-dumpdir`, `-dumpbase`, `-dumpbase-ext`, `-Xlinker`, `-Xassembler`, any other `-X*`
    option, `-specs`, `--config`, …), so `-Xlinker -S` is not `-S`. Only `-c`, `-E`, `-S`,
    `-M`, `-MM`, `-fsyntax-only` and the queries (`-dumpversion`, `-dumpmachine`,
    `-dumpspecs`, `-dumpfullversion`, `-print-*`, `--version`, `--help`, `-###`) stop a call
    before the link. Anything that names or may add an input (a non-option, `-l`, `-Wl,`, an
    `-X*` value, `@file`, `--config`, `-specs`) makes the call a link, so a call that cannot be
    classified is checked as one; `linkcheck` reads a driver response file and leaves out a
    call whose file holds a compile flag, and an unreadable one keeps the call a link;
  - **the argument list, judged by content.** The driver level expands `@file` response files,
    `-Wl,`, `-Xlinker` and `-B`/`LIBRARY_PATH` directories; the linker level expands linker
    `@file`s, `-filelist`, `--library`/`-l`, `-l:name`, ld64's `-force_load`/`-load_hidden`/
    `-needed-l`/`-reexport-l`/… forms, and GNU linker scripts (`INPUT`, `GROUP`, `AS_NEEDED`;
    any other script command is refused). Every input file is judged by its bytes
    (`!<arch>`, `!<thin>`, or a universal file with an archive slice), not its name: an
    archive called `vendor.o` or `libfoo.dylib` is an archive. Inputs the driver compiles
    itself (by suffix: `.c`, `.f90`, `.F`, `.cpp`, `.s`, …, or every file after `-x LANG` until
    `-x none`) are not linker inputs, so a recipe may compile and link in one call; their
    objects appear in the map like any other (R4-L4). `-lfoo` is resolved as the
    linker does (R2-L2) after all `-L` options are read: the `-L` directories in order, then
    `LIBRARY_PATH`, the first holding `libfoo` with one of the linker's suffixes wins, a shared
    library before the archive in that directory (ld64: `.tbd`, `.dylib`, `.so`, `.a`; GNU ld:
    `.so`, `.a`; `-Bstatic` forces the archive). A `-l` that no directory resolves is refused
    unless it names a C-library/libSystem library (`m`, `pthread`, …). An input that cannot be
    read (a missing response file, file list or script) fails closed. Third-party *source files* compiled into the program
  (no library at all, so no link flag shows them) are declared with `compiled_source`: the
  pinned upstream member and SHA-256, and symbols that must be defined in the binary; the build
  checks all three (R2-L1: AVL's LAPACK 3.10 routines in `src/matrix-lapacksubs.f`,
  BSD-3-Clause, with the LAPACK `LICENSE` in `licences/lapack/`). `NOTICES.json` must cover
  every licence of the component's expression except the program's own, which the definition
  names in `build.program_licence` and the build writes as `program_licence`. It must be a
  single licence id (with an optional `WITH` exception) that is a top-level operand of the
  expression (the expression itself or an operand of its top-level `AND`), so it can never
  name, `AND` in or `OR` in a third-party licence (R4-L5); nothing is decided by a term's
  position. Coverage compares
  SPDX licence ids exactly, never text (R3-L2): the expression is parsed (`AND` binds tighter
  than `OR`; `WITH` exceptions stay part of their id), each entry carries its ids in an `spdx`
  field when its `licence` text is prose, every `AND` operand needs an entry and one `OR`
  alternative is enough. `LGPL-3.0-or-later` does not cover `GPL-3.0-or-later`. A
  `NOTICES.json` without `program_licence`, or one naming a licence outside the expression,
  fails the release check. The payload carries `NOTICES.json` (`aeroforge-notices/1`): the component's
  licence and files, every statically linked library used with its licence and files, and every
  bundled shared library. The release check refuses a payload with native files and no
  `NOTICES.json`, a bundled library missing from it, or a listed licence file that is not in the
  payload. *(The check found AVL's `libeispack.a`, which the first declaration missed.)*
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

## 7. Licences

- At **build time**, `scripts/components/*` evaluate every artifact's licence with
  `scripts/license_audit.py` against `licenses/policy.toml`:
  - wheel sets: every wheel's METADATA and licence files, exactly as the environment audit does,
    with `distributed = True`;
  - binaries and datasets: an `[[override]]` with ecosystem `component` and its evidence.
  The verdict, reasons and the SHA-256 of `policy.toml` go into the manifest, which the
  maintainer signs.
- **Re-judged, not pinned** (`scripts/components/licence_recheck.py`). The policy SHA-256 is
  provenance only. Each fragment records its licence inputs: the definition's `[[override]]`
  key, or per wheel what the detector reads from its dist-info (`License-Expression`,
  `License`, classifiers, primary licence-file texts). The fragment gate
  (`test_fragments_match_the_sources_they_record`), `make_index.py` and `check_release.py`
  re-judge them under the current policy, and refuse any difference in verdict, expression or
  reasons with "rebuild the fragment". `check_release.py` re-reads the inputs from the shipped
  wheels themselves. An unrelated policy edit needs no rebuild. Rewording a component's own
  override evidence does, because the release shows it among the reasons. Test-policy builds
  record their accepted names and are re-judged under the current policy with those names
  accepted.
- **`bundling = "needs-review"`** (accepted for pip installation, not cleared for
  redistribution in a bundle): a wheel set is redistribution by AeroForge (the wheels are
  release assets), so such a wheel stays `needs-review` in the component, as under
  `license_audit.py --strict`.
- **Strict semantics**, because component distribution *is* redistribution: only `pass` and
  `accepted` are installable. `needs-review` and `violation` are refused at build time (the
  component is left out of the index unless `--allow-blocked` produces a non-installable entry
  for display) and refused again at install time.
- `requires_acceptance`: the terms are shown, and install needs an explicit human acceptance
  (`--accept-licence`). The acceptance record keeps the terms' SHA-256 and the time, locally only.
  **Acceptance is per component and only for terms actually displayed (VC-11).** The API takes
  `accept_licence=True` only together with a `display` callback, which the manager calls with
  each component's terms before recording that component's acceptance (`"displayed":
  "displayed-by-manager"`), or a mapping `{id: terms_sha256}` from a caller that displayed the
  terms itself (`"caller-displayed"`); a hash that does not match the current terms is refused.
  The CLI's `--accept-licence` prints each component's terms (dependencies first) before
  recording it. Accepting the dependant's terms never accepts a dependency's.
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
  - The build script removes these paths and rewrites the wheel's `RECORD`. Exception, found in
    the end-to-end run: `import aerosandbox` reads `atmosphere/isa_data/isa_table.csv`, the
    8-row layer table (base altitudes, lapse rates, base temperatures) that *defines* the
    standard atmosphere, i.e. facts of ISO 2533 / U.S. Standard Atmosphere 1976. It is kept;
    `isa_sample_values.csv` (copied from engineeringtoolbox.com, read only by AeroSandbox's
    tests) is removed. Recorded in `licenses/data-and-models.md` for the maintainer.
  - It **fails if an excluded path is not found**, so that a change in the upstream layout gets
    noticed.
  - It records the upstream wheel's PyPI SHA-256, the list of removed files with their hashes,
    and the filtered wheel's SHA-256.
  - A filtered wheel is labelled `modified: true` in provenance.
- **Policy state (2026-12-12, issue #60)**: `casadi` 3.8.2 is `resolved` and `matplotlib` 3.11.2
  is cleared for bundling. A wheel set may carry them only without the paths that the policy's
  `bundle_exclude` names (casadi: non-free METIS 4.0.3 and the solvers that need it;
  matplotlib: the AFM metrics without a licence text; docs/licensing-compliance.md §10).
  `build_wheelset.py` removes those paths with the policy's reason. The judgement checks that the
  filtered wheel holds none of them and that every path was checked; a path added later forces a
  rebuild. NeuralFoil is therefore **accepted** and installable.
- **Wheel facts are licence inputs**: each wheel is judged with its `WHEEL` tags and its `RECORD`
  digest, so an override's `wheels` pin applies to wheel sets as it does to environments.
- **Accepted with conditions.** An `accepted-with-conditions` override is accepted in a wheel set
  only when the definition states how the component meets the conditions
  (`build.licence_conditions_met`). Otherwise it is `needs-review`.
- **Notices and source for wheel sets.** A definition may ship a repository directory as
  `NOTICES/` inside the wheel set (`build.notices`). The client installs it next to
  `site-packages`, the signed tree digest covers it, and the manifest's `licence.notice_files`
  points to it. Pinned upstream archives (`build.sources`) are published as a `role: source`
  artifact. The `cad` component uses both.
- **GPL binaries ship with corresponding source**: every `solver-binary` artifact with a
  GPL/LGPL/AGPL licence must name a `role: source` artifact in the same manifest. That artifact
  holds the verified upstream tarball, the patches, the build script and the recipe. Index
  generation refuses a manifest without it, and `export-bundle` always includes it.
- **Toolchain runtime source**: the solver binaries link the GCC runtime statically
  (libgfortran, libgcc and, on macOS, libquadmath; measured, §12 E3). Their source is the GCC
  release tarball of the exact compiler version, checked against its GNU release signature at
  build time. It is published per platform as a second source artifact with `toolchain: true`
  (`gcc-16.2.0.tar.xz` for the macOS build, `gcc-14.4.0.tar.xz` for Linux). Install does not
  cache it (≈ 100 MB); `fetch-source`, hosting and `export-bundle` provide it next to the binary.
- **Licence election for Xplot11**: the plotlib files grant "version 2 of the Library GPL or any
  later version". The component overrides (`ecosystem = "component"`) record the binaries under
  LGPL-2.1-or-later for that part, which is on the allow-list; the shipped COPYING.LIB is the
  upstream LGPL-2.0 text.

## 8. Interfaces

### 8.1 Python API (`aeroforge.components`)
`ComponentManager(root=None, trust_root=None, ssl_context=None)` provides:
- `sources()`, `refresh(source=None)`, `available()`, `installed()`, `info(id)`;
- `install(id, version=None, *, accept_licence=False, from_upstream=False, expect_plan=None)`,
  `plan_update(id=None)`, `update(id=None, *, expect_plan=None)`,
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
aeroforge components sources [add ID URL | add-official | remove ID | updates on|off | refresh]
aeroforge components source ID[@VERSION] [--out DIR]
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
    these. `components_verify` re-hashes only; its detection smoke tests, which start the
    installed programs, run only with `smoke: true`.
  - **human** tier: `install`, `update`, `remove`, `import_bundle`, `export_bundle`, `lock`,
    `register_external`, `gc`.
- `agent_tools()` returns only the read tier. This follows AeroForge's human/agent split
  (`docs/modules/graph.md`): agents may list and inspect, and installing or removing needs the human.
- `build_router(require_human, *, confirmations=broker)` returns a FastAPI router. The read
  routes use the service's normal authentication; the human routes require the `require_human`
  dependency, which PR #31's session model provides when wired, **and a one-time confirmation**:
  1. the client posts the action and its arguments to `POST /components/confirm`;
  2. the service builds a summary (for `install` and `update`: the resolved plan and, for
     `install`, every licence text that would be accepted) and asks the `ConfirmationBroker`'s prompt, which runs on an interactive
     surface the HTTP client does not control: the desktop UI's dialog, or `tty_prompt`, which
     reads the controlling terminal (`/dev/tty`, `CONIN$` on Windows) and requires the action
     word to be typed;
  3. if the human confirms, the broker returns a token bound to the SHA-256 of the exact request
     (`request_digest(action, args)`) and, for `install` and `update`, to the digest of the plan displayed
     (`plan_digest`: each component's id, version, revision, artifact name and SHA-256, and
     terms SHA-256), valid once and for 300 s;
  4. the human route consumes the token against the digest of the request it receives. A
     missing, reused, expired or mismatched token is 403, and so is any human route when no
     broker is configured. `accept_licence` is replaced by the mapping of the terms that the
     prompt displayed, so licence acceptance through the service is also display-bound. An
     install runs with the displayed plan's digest: it resolves the version once, and refuses
     with 409 (`ConflictError`, "confirm again") when the plan it would execute differs, e.g.
     after a refresh between the prompt and the action (R2-F1). An update is bound the same
     way: the prompt shows `plan_update`'s steps, and `update(expect_plan=…)` does not refresh,
     recomputes the plan from the same index and refuses with 409 when it differs (round-3
     observation).
- **Threat model (F-1), stated plainly.** Processes running as the same OS user are *inside*
  the trust boundary: they can read the session token, write the store, or drive the desktop UI.
  "Human-only" is enforced against the **assistant and MCP tiers** (agent tools never include
  human actions, and an agent's HTTP call cannot answer the confirmation prompt, because the
  prompt is not on the HTTP channel). The confirmation step raises the bar for confused-deputy
  and prompt-injection paths, but it is **not** a security boundary against code running as the
  same user; nothing in this design claims that.
- Before PR #31 merges, the module is tested on its own and in a throwaway local merge with
  `origin/feat/service`. That merge is never pushed.

## 9. Offline operation and updates

### 9.1 Bundles
`aeroforge-components-bundle` is an uncompressed tar, because the artifacts are already
compressed:
```
bundle.json                       table of contents (unsigned, never trusted)
index.json, index.json.minisig    the signed index exactly as published
keysets/keyset-<N>.json(.minisig) transition records needed to reach the index keyset
artifacts/<name>                  artifacts (payload + source), by their signed index name
artifacts/<name>.minisig          their signatures
```
- **Authenticity comes from the maintainer signatures inside the bundle**, which are verified
  exactly as online (§4). So a user can export a bundle on a connected machine and carry it to an
  air-gapped one without any key.
- Import extracts the bundle into a fresh txn directory with the safe extractor (§5.4). It
  verifies the index, then installs through the same code path as a download, with the bundle as
  the source.
- `export-bundle` takes the listed ids, their dependencies, and the source artifacts of copyleft
  binaries (the platform-independent source and the toolchain source of every exported
  platform), from the artifact cache, or downloads them first when online. An artifact that
  several components share (the same GCC tarball) is stored once.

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
- `sources.json` lists HTTPS index URLs. The official index is a GitHub Releases asset
  (§10.1); `sources add-official` adds it as `aeroforge-official`. It is not configured
  by default while the repository is private and the production keyset is not committed;
  without a source `update` reports "no source configured" and exits 0.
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
| `build_solver.py --solver xfoil\|avl [--recipe-ref REF] [--docker IMAGE] [--macos-min V] [--allow-floor-above-policy]` (default `--macos-min`: the policy's macOS floor) | payload `tar.xz` (binary, COPYING, COPYING.LIB, NOTICE.txt, `NOTICES.json`, `licences/gcc/`), the platform-independent source `tar.xz` (upstream tarball, recipe, these scripts, BUILD.txt) and the GNU-signature-checked GCC tarball (toolchain source). Fails on an undeclared static library or an OS floor above the platform policy; `--allow-floor-above-policy` keeps such a payload for local tests only (`release_eligible: false`) |
| `build_wheelset.py --component neuralfoil [--allow-blocked] [--test-policy-ref REF --test-accept NAMES]` | `wheelset.tar` from `uv.lock`, licence verdict per wheel, excluded data removed |
| `build_dataset.py [--component aeroforge-benchmarks] [--source-ref REF]` | dataset `tar.xz` with `LICENCE-EVIDENCE.json` (per-case source licence) |
| `make_index.py --out DIR --version N [--expires DAYS] [--allow-blocked] [--test] [--urls github\|relative] [--keyset-version N]` | release directory: unsigned `index.json`, the artifacts it names and `release-plan.json` (§10.1); artifact URLs are GitHub release-asset URLs (default without `--test`) or names relative to the index (default with `--test`, for a local server); fragments with `release_eligible: false` are left out unless `--test` |
| `sign_test.py DIR` | signs with a throwaway key held in memory, for local end-to-end tests only; refuses directories outside `.tools/` and the temp dir |
| `check_release.py --keyset FILE DIR [--test] [--platform-policy FILE]` | verifies a signed release directory exactly as the client does, then unpacks each `tar.xz` payload with the client's extractor and runs `binscan` with the platform policy and the `NOTICES.json` check, and installs each wheel set with the client's wheel installer and scans it (CPU and floor problems always fail; relocation findings in the verbatim upstream wheels fail unless the definition declares them in `build.binscan_exceptions` with a reason); without `--test` the trust root must pass the release checks (`--test` accepts the throwaway root that `sign_test.py` writes), only the committed policy file may be used, the index source must be `aeroforge-official`, and every artifact URL must be the release-asset URL of its component's release with its `.minisig` next to it (§10.1) |
| `binscan.py TREE [--platform JSON]` | relocation, CPU, interpreter, OS-floor, policy and notices check of a payload tree (§6); used by `build_solver.py` and `check_release.py` |
| `ccwrap TOOL ARGS…` | compiler wrapper for every solver build: logs each call to `$AEROFORGE_ARGLOG` (one write per line, with the working directory and `LIBRARY_PATH`; arguments shell-quoted, `quoting=sh`, and a call with a tab or newline refused, issue #54 F2) for the static-link check, copies each response file the call names (`rsp=`, F3), adds a linker map to every link call and logs its path (§6, D8), and with `AEROFORGE_DROP_M64=1` (Docker builds) drops the x86-only `-m64` that Xplot11's `config.make.gfortranDP` passes |
| `linkcheck.py` | the static-link check (§6, D8): reads the `ccwrap` log and each link's map, judges every input by content, and fails on an undeclared static flag or archive |

How the builds work:
- **Solvers**: the recipe is extracted with `git archive` into a fresh directory; the upstream
  tarball is downloaded over HTTPS and verified against the pinned SHA-256 before the recipe
  sees it; the recipe runs with `LDFLAGS_EXTRA="-static-libgfortran -static-libgcc
  [-static-libquadmath]"`; the binary must start headless and print the expected version, and
  the build fails if any GCC runtime library is still linked dynamically. macOS builds run on
  the host (Homebrew GCC); Linux aarch64 builds run in the `gcc:14` image (GCC built from the GNU
  release). Facts recorded: `otool -L`/`ldd`, the binary's `minos` and the `minos` of each
  static runtime archive (the macOS floor is the highest), the glibc floor from the binary's
  versioned symbol references, GCC version, image id.
- **Wheel sets**: closure from `uv.lock` minus the runtime's own closure; wheels downloaded from
  the lock's URLs and verified against its hashes; the smoke test runs in a *clean* venv that
  holds only the locked base dependencies (the development venv has AeroSandbox installed
  through the oracle group and would mask a broken set; it did, §12 E4).
- **Test policies**: `--test-policy-ref`/`--test-accept` evaluate against a modified copy of the
  policy in the build directory. Such fragments carry `test_policy`, their artifact name ends in
  `-testpolicy`, and `make_index.py` ignores them unless `--test`.

Coordination with other branches:
- The XFOIL and AVL recipes are `scripts/build_xfoil.sh`, `scripts/build_avl.sh` and
  `patches/` on `feat/avl-xfoil`. `build_solver.py` takes them from a commit with `git archive`,
  so they are not duplicated. The default is the definition's `build.recipe_ref`, which must be a
  full commit id (e649fd1, the commit the fragments record; it is on main's history), so a
  branch that moves never changes what a build uses (issue #89). Moving to another recipe is a
  definition edit and a rebuild. Their blob hashes are recorded in provenance.
- The benchmark dataset is taken the same way, from `build.source_ref` (404d5b7).

Catalogue definitions (static metadata, licence evidence, guidance) live in
`packaging/components/<id>.json`. The measured outputs (sizes, hashes, platform facts) are
committed in `packaging/components/built/` so that the measurements are on record;
`tests/test_components_build.py` checks that they still assemble into valid manifests and that
the recorded licence verdicts still follow from `licenses/policy.toml`. The binaries themselves
are not committed; they are published as GitHub Releases assets (§10.1).

### 10.1 Release assembly
Official components are distributed through GitHub Releases on `bradwasf/aeroforge`. Nothing here
creates a release, a tag or a workflow run, and no agent publishes anything. Every asset is
addressed in the release-asset URL form
`https://github.com/bradwasf/aeroforge/releases/download/<tag>/<asset>`
(`aeroforge.components.distribution`). Asset names are single path segments
(`[A-Za-z0-9][A-Za-z0-9._-]*`), which is what GitHub keeps unchanged.

| Release tag | Kind | Assets |
|---|---|---|
| `components-index` | rolling: its assets are replaced at each publication | `index.json`, `index.json.minisig`, every keyset transition record `keyset-<N>.json` with its `.minisig` |
| `components-index-v<N>` | immutable copy of index version `N`, for audit | the same assets |
| `components-<id>-<version>-r<revision>` | immutable, one per component revision | every artifact of the manifest (payloads for each platform, the source artifact, the toolchain source a GPL binary needs) and each artifact's `.minisig` |

How a release is assembled (maintainer, on a build host; the production signing key is
generated and held offline by the maintainer, and never seen by AI agents):
1. Build the fragments (§10 table) and commit them.
2. `make_index.py --out DIR --version N --keyset-version K` writes `index.json` with
   release-asset URLs, copies the artifacts it names into `DIR`, and writes
   `release-plan.json` (`aeroforge-release-plan/1`): for each tag, the assets to upload and
   whether the release's assets are replaced (`components-index` only). An artifact's
   `signature` in the index is the name `<artifact>.minisig`, resolved relative to its URL, so
   it lies in the same release.
3. The maintainer signs `index.json` and every artifact with the components key
   (`minisign -S -s components.key -m <file>`; §4.5), producing the `.minisig` files the plan lists.
   A keyset transition adds `keyset-<N>.json` signed by the previous keyset's threshold.
4. `check_release.py --keyset python/aeroforge/components/trust/keyset.json DIR` verifies the
   directory exactly as a client does, refuses an index whose source is not
   `aeroforge-official`, and refuses any artifact URL other than its release-asset URL or a
   signature that is not `<name>.minisig`.
5. The maintainer creates the releases and uploads the assets as `release-plan.json` lists them
   (component releases first, then the `components-index-v<N>` copy, then the rolling
   `components-index` assets).

Hosting changes nothing about trust. The client reads only the public keyset from
configuration (the packaged `trust/keyset.json`, or `--trust-root`) and verifies the index's
threshold signature, the keyset chain and each artifact's size, SHA-256 and signature exactly
as for any other source (§4). GitHub answers a release-asset URL with a redirect to its asset
host; the fetcher follows only `https://` redirects (at most 5) and sends no credentials, so
the official source works only once the repository is public. `make_index.py --test` (or
`--urls relative`) keeps names relative to the index for local end-to-end tests.

## 11. Initial catalogue *(evidence)*

Built and measured on this branch on 2026-12-10 (§12 E3–E6). Sizes in bytes.

| Component | Kind | Artifact | Download | Installed | Licence (verdict) |
|---|---|---|---|---|---|
| `xfoil` 6.99.0 r1 | solver-binary | macos-aarch64 (macOS ≥ 26.0) | 403 232 | 1 207 212 | GPL-2.0-or-later AND LGPL-2.1-or-later AND GPL-3.0-or-later WITH GCC-exception-3.1 (**pass**) |
| | | linux-aarch64 (glibc ≥ 2.38) | 478 316 | 1 403 636 | |
| | | source (any) | 4 514 284 | — | |
| | | toolchain source: gcc-16.2.0 (macOS) / gcc-14.4.0 (Linux) | 107 200 820 / 91 586 872 | — | |
| `avl` 3.52.0 r1 | solver-binary | macos-aarch64 (macOS ≥ 26.0) | 408 028 | 1 228 048 | GPL-2.0-or-later AND LGPL-2.1-or-later AND BSD-3-Clause AND GPL-3.0-or-later WITH GCC-exception-3.1 (**pass**) |
| | | linux-aarch64 (glibc ≥ 2.38) | 482 024 | 1 408 016 | |
| | | source (any) | 1 793 312 | — | |
| | | toolchain source: shared with `xfoil` | (same files) | — | |
| `neuralfoil` 0.3.3 r1 | python-wheels | macos-aarch64 cp313: 18 wheels (rebuilt 2026-12-12 without the policy's casadi/matplotlib exclusions) | 78 745 600 | 235 715 413 | worst of 18 per-wheel verdicts: **accepted** |
| `cad` 8.0.1 r1 (cadquery-ocp 8.0.1.1.0, vtk 9.6.2) | python-wheels, resolved against the installer runtime | macos-aarch64 cp313 (macOS ≥ 11.1): 3 unmodified wheels + `NOTICES/` | 171 304 960 | 852 826 986 | Apache-2.0 AND BSD-3-Clause (**accepted**; cadquery-ocp and vtk accepted-with-conditions, met by the component) |
| | | source (any): OCCT, ocp-build-system, FreeImage, LibRaw, FreeType, VTK + conda-forge recipes | 113 133 584 | — | |
| `aeroforge-benchmarks` 0.1.0 r1 | dataset | any: 14 cases, 22 files | 33 316 | 586 222 | GPL-3.0-or-later for the compilation, NTRS public-use source data (**pass**; outbound licence decided 2026-12-13: GPL-3.0-or-later) |
| SU2, JSBSim | — | **not available** | | | not built or verified here (§13) |
| UIUC coordinates | — | **never bundled** | | | T22's user-initiated per-file fetch with provenance; not a component |

Notes:
- The NeuralFoil set was first installed end to end only from a **test-policy build**. That
  build is still kept, now with only matplotlib accepted (`--test-accept matplotlib`); it has the
  same wheels under a different artifact name and is never published. Since #60 the production
  build is accepted as well.
- The `cad` set passes `check_release.py` on the built artifacts, with 2 declared binscan
  exceptions: delocate's `/DLC/` install names, and the OCCT libraries' `@rpath` VTK references,
  which resolve through the OCP module's run path. `tests/test_cad_component_absent.py` C6
  installs it through the client and exports STEP with it.
- Windows and macOS x86_64 artifacts are not built on this host. Users there get the guided
  path (§8.3; `guidance` in the XFOIL and AVL definitions) until a release build produces them.
- The macOS floor 26.0 comes from Homebrew's GCC runtime archives (the binaries are now built
  with deployment target 26.0, the policy value, so the linker no longer warns about newer
  objects). The glibc floor 2.38 comes from the `gcc:14` image's static `libgfortran.a`, built
  against glibc 2.41. Both equal the platform policy (§6): all four payloads are
  `release_eligible: true` and pass `check_release.py` with the committed policy (§12 E10).
  An older toolchain would lower the floor (§13); that is a later rebuild, never a fidelity
  trade.

### 11.1 Pending components from T22-05 (sizes reported by T22, not measured here)

T22-05 built SU2 and Construct2D on `feat/airfoil-cfd` (report
`validation/reports/airfoil-cfd-builds.md` there). They enter the catalogue only through
definitions in `packaging/components/` and the manifest format; that branch is not merged here.

| Component (planned id) | Variant / dependency | Binary | Installed | Packaging work before release |
|---|---|---|---|---|
| `su2-serial` | `su2/serial` | 14–17 MB | 48–55 MB | set `MACOSX_DEPLOYMENT_TARGET` (the builds require macOS 27.2 now); relocation scan |
| `su2-omp` | `su2/omp` | — | 56–57 MB | bundle `libgomp`, `libstdc++` under `lib/` with their licences (GPL-3.0 WITH GCC-exception-3.1); rewrite to `@loader_path`/`$ORIGIN` |
| `su2-mpi` | `su2/mpi`, depends on `openmpi` | — | 49–57 MB | bundle the Open MPI client libraries SU2 links (`libmpi` and what it loads, from the `openmpi` build of the same release) under `lib/` with their licence; `$ORIGIN`/`@loader_path` run paths |
| `openmpi` 5.0.11 | dependency component | — | 119–128 MB | relocatable prefix (below); BSD-3-Clause-Open-MPI licence check |
| `construct2d` | — | ≈ 0.6 MB | — | relocation scan; GPL: corresponding source |

Corresponding source: each T22 build writes `.tools/dist/<name>-<version>[-variant]-source.tar`
(upstream archives, patches, recipe). That file becomes the component's `role: source` artifact,
and the GCC tarball becomes its toolchain source when a GCC runtime is linked or bundled (§7), so
`fetch-source` and bundle export work for them as for XFOIL and AVL. Never sacrifice fidelity or
parallel capability for size: all three SU2 variants are offered.

**Open MPI relocation (design; not built on this branch).** Open MPI hard-codes directory paths
from `configure` into its executables and libraries ("Open MPI hard-codes some directory paths in
its executables based on installation paths specified by the `configure` script",
docs.open-mpi.org v5.0.x, *Installation location* §4.12.3). The documented relocation
mechanism is the `OPAL_PREFIX` environment variable (same page, §4.12.3.1: "Set the
`OPAL_PREFIX` environment variable before launching Open MPI"), which works only when every
installation directory is relative to the configure prefix. The plan:
- **Compile-time prefix**: `configure --prefix=/aeroforge-build/openmpi-5.0.11` (a path that
  exists only in the build container and never on a user machine, so a missed relocation fails
  loudly instead of finding a stray system install), with *no* absolute `--libdir`,
  `--datadir` etc. (they default to `${prefix}/…`), and `--disable-wrapper-rpath
  --disable-wrapper-runpath` (wrappers are not shipped anyway). The prefix is recorded in
  provenance (`facts.compile_prefix`).
- **Run paths**: libtool links Open MPI's own libraries and programs with
  `RUNPATH [<prefix>/lib]` (documented example: `readelf -d` shows `RUNPATH [/opt/openmpi/lib]`
  for `libmpi.so`). The recipe replaces those with `$ORIGIN/../lib` (Linux) and turns install
  names into `@rpath/…` plus `@loader_path/../lib` (macOS, then `codesign --force --sign -`);
  `binscan` refuses any absolute or escaping run path that remains, so this is enforced, not
  hoped for.
- **`su2-mpi` bundles the MPI client libraries (round-2 correction, R2-D1).** An earlier text
  had `su2-mpi` load `libmpi` through a run path into the `openmpi` object; binscan refuses every
  run path that leaves a payload, and §6 copies shared runtimes into `lib/`, so that mechanism
  could never pass the scan. The design is therefore: the `su2-mpi` recipe copies the client
  libraries its binary needs (`libmpi`, `libopen-pal`, the PMIx, hwloc and libevent libraries
  Open MPI 5 builds, as measured by binscan's reference list) **from the `openmpi` build of the
  same release** into its own `lib/`, rewrites them as above, and lists them in `NOTICES.json`
  as bundled libraries (BSD-3-Clause-Open-MPI and the sub-projects' licences). There is no
  cross-component library reference and no new binscan rule. The `openmpi` component provides
  the launcher (`mpirun`, PRRTE and PMIx daemons); the exact dependency range keeps launcher and
  client libraries on one release, and the acceptance test below runs them together. Nothing
  uses `DYLD_*`/`LD_LIBRARY_PATH`, set globally or per process.
- **Run time**: the SU2 adapter resolves the `openmpi` component through the store API and starts
  `mpirun` by absolute path with `OPAL_PREFIX=<openmpi object dir>` in **the child's
  environment only** (nothing global, §6); the ranks it starts are `su2-mpi`'s own binary, which
  loads its bundled client libraries through its own run path. The Open MPI 5 docs pages read do not mention
  separate `PRTE_PREFIX`/`PMIX_PREFIX` variables for the bundled PRRTE and PMIx; whether they
  need them is **checked, not assumed**: the component's acceptance test runs
  `mpirun -n 2 <hello>` and `su2-mpi` on a two-rank case from a store in a fresh directory, in a
  container where `/aeroforge-build` does not exist, on both platforms. If PRRTE needs its own
  prefix variable, the adapter sets it the same way and the test pins it.
- **Not shipped**: `mpicc`/`mpifort` wrappers, their `*-wrapper-data.txt`, headers and
  `pkgconfig/` (end users run SU2; they do not compile MPI programs), which also removes the
  wrapper data files that embed the prefix.

## 12. Evidence log
- **E1, python-tuf**: `uv run --isolated --with tuf==7.0.1 --with cryptography python -I exp.py`.
  A fresh 1-key repository served through a custom `FetcherInterface` printed `fresh OK 8`. With
  the timestamp expired a day earlier it printed `expired-timestamp REFUSED ExpiredMetadataError
  timestamp.json is expired`. Installed size: tuf 192 575 B, securesystemslib 2 692 045 B,
  urllib3 450 637 B.
- **E2, NeuralFoil closure**: computed from `uv.lock` (neuralfoil 0.3.3 closure minus numpy and
  scipy, macOS arm64 cp313 wheels). 18 wheels, 98 108 709 bytes compressed, of which
  casadi-3.8.2-cp311-abi3-macosx_11_0_arm64 is 55 270 219 bytes. The built set: 96 935 850 bytes
  of wheels (after removing 2 189 files / 7 191 903 bytes from the AeroSandbox wheel).
- **E3, solver builds**: `uv run python scripts/components/build_solver.py --solver xfoil|avl
  [--docker gcc:14]`. macOS: `otool -L` lists only `/usr/lib/libSystem.B.dylib`; libquadmath
  symbols present (statically linked); `minos` 11.0 for the binary, 26.0 for Homebrew's
  `libgfortran.a`/`libquadmath.a`. Linux (`gcc:14`, GCC 14.4.0, Debian glibc 2.41): `ldd` lists
  only libm, libc and the loader; no libquadmath on aarch64; highest versioned glibc reference
  2.38. GCC tarballs: GNU signature `VALIDSIG 7F74F97C…A641` (16.2.0, also equal to the Homebrew
  bottle SBOM hash) and `D3A93CAD…FA62` (14.4.0). Build times 3–12 s.
- **E4, clean-runtime smoke test**: the first end-to-end run imported AeroSandbox from the
  development venv; in a clean runtime venv `import aerosandbox` failed with
  `FileNotFoundError … isa_data/isa_table.csv` because that file had been excluded. Fixed as in
  §7; the smoke test now runs in a clean venv and asserts that `neuralfoil` is imported from the
  component tree (`CL=0.8086` for NACA 2412, α = 5°, Re = 10⁶).
- **E5, end to end**: `validation/scripts/components_e2e.py` over HTTPS with a throwaway CA and
  key (`validation/reports/components-e2e.json` macOS; the Linux run in `python:3.13-slim`).
  Install, `verify` with smoke tests, real runs (XFOIL NACA 2412 α = 4° Re = 10⁶: converged
  CL = 0.7146 after 6 Newton iterations, final rms 1.56e-6, on both platforms; AVL rectangular
  wing AR 10 α = 4°: CLtot = 0.33720 on both), export, offline import with sockets refused,
  removal without residue. *Correction (VC-14)*: an earlier version of this entry gave
  CL = 0.7606, which is XFOIL's first Newton iteration; `components_e2e.py` took the first
  `CL =` line. It now takes the line after the last iteration and requires convergence
  (no "Convergence failed", final rms < 1e-4). The AVL and NeuralFoil figures were checked for
  the same mistake: AVL prints `CLtot` once per executed case (one case), and NeuralFoil is a
  single network evaluation, so neither was affected.
- **E6, platform gating**: in `python:3.13-slim-bookworm` (glibc 2.36) `install xfoil` is refused
  with `PlatformError` (exit 3) before any artifact request.
- **E7, relocation scan**: `binscan.py` on the first macOS XFOIL/AVL payloads reported three
  absolute `LC_RPATH`s into `/opt/homebrew/Cellar/gcc/16.2.0/lib/gcc/current…`, added by the
  gfortran driver (nothing was loaded through them; `otool -L` alone did not show them).
  `build_solver.py` now deletes absolute rpaths, re-signs ad hoc and gates on the scan; the
  rebuilt payloads scan clean (macOS: measured minimum 11.0 ≤ declared 26.0; Linux: measured
  glibc 2.38 = declared), and the e2e runs (E5) were repeated on them with the same results.
- **E8, parser robustness and agreement**: seeded fuzzing of `binscan.read_binary` (mutations
  and truncations of synthetic Mach-O thin/FAT/FAT64, ELF with and without section headers, and
  PE files; `tests/test_components_binscan_formats.py`): 4 000 cases (seed 20261210) → 1 969
  parsed, 40 not native, 1 991 refused with `ValueError`, **0 crashes, 0 hangs** (0.3 s);
  2 × 20 000 more (seeds 7, 11) → 0 crashes, 0 hangs. The verifier's campaign had found 7
  crashes and 3 hangs in 4 000. `validation/scripts/binscan_readelf_compare.py` in `gcc:14`
  (no network): 358 ELF files (`/usr/bin`, libc, libm, libstdc++, libgfortran, `cc1`, `f951`)
  → NEEDED, RUNPATH/RPATH, SONAME, PT_INTERP, version needs and definitions identical to
  `readelf -d -l -V -W` (0 disagreements; 354 files with NEEDED and version needs, 353 with an
  interpreter).
- **E9, policy, notices and static-link checks on the real builds**: all four rebuilt payloads
  carry `NOTICES.json` and `licences/gcc/`; the link-line check recorded the declared static
  libraries actually used (macOS: Xplot11, libgfortran, libgcc, libquadmath; Linux: no
  libquadmath; AVL also EISPACK) and **failed the first AVL build** on the undeclared
  `../eispack/libeispack.a`. Under the earlier 15.0/2.35 policy, `check_release.py` refused
  the four payloads ("declared macOS floor 26.0 is above the policy maximum 15.0", "measured
  glibc floor 2.38 is above the policy maximum 2.35"), which showed that the check works.
- **E10, measured floors and platform policy**: `measure_platform_floors.py` over the release
  artifacts (`validation/reports/components-platform-floors.json`): XFOIL/AVL macOS 26.0 (from
  the static GCC runtime; `otool -l`: 903 `libgfortran.a` and 114 `libquadmath.a` objects, all
  minos 26.0; Homebrew `libgomp`/`libstdc++`/`libgfortran` dylibs also 26.0), XFOIL/AVL Linux
  glibc 2.38 (`objdump -T`: `__isoc23_strtol@GLIBC_2.38`, plus `fmod@GLIBC_2.38` in AVL; the
  next highest is `_dl_find_object@GLIBC_2.35`), NeuralFoil wheels macOS 11.0 (tags and
  contents), benchmarks none. Policy set to macOS 26.0 / glibc 2.38. The four payloads were
  rebuilt with no override (deployment target 26.0, `release_eligible: true`);
  `make_index.py` without `--test` includes XFOIL and AVL; `check_release.py` with the committed
  policy verifies the release (exit 0); both e2e runs repeated (XFOIL CL 0.7146, AVL CLtot
  0.33720 on macOS and Linux); in `python:3.13-slim-bookworm` (glibc 2.36) install is still
  refused before any download.
- Further measurements are in `validation/reports/components.md`.

## 13. Open items
- **Production keys**: the maintainer generates the components key offline and commits
  `python/aeroforge/components/trust/keyset.json`. A 2-of-n keyset is recommended (§4.3).
- **Hosting**: GitHub Releases on `bradwasf/aeroforge` (§10.1). Until the repository is public and
  the first releases exist, the official
  source cannot be reached (the client never carries credentials, same as T21 R14). GitHub's
  per-asset limit (2 GiB) is above every artifact, including the toolchain source tarballs
  (≈ 200 MB per release).
- **T21 integration**: the pre-seed call (§9.2), CA trust in the bundled runtime, and the
  Components window in the desktop UI, which calls the service API.
- **Release toolchains**: a macOS GCC built for an older deployment target (the Homebrew bottle
  sets 26.0) and an older-glibc Linux image with an upstream GCC, to widen the platforms; Windows
  (MSYS2 UCRT64) and macOS x86_64 / Linux x86_64 builds.
- **Recipe portability** (for `feat/avl-xfoil`): Xplot11's `config.make.gfortranDP` passes
  `-m64`, which aarch64 Linux gcc rejects; `ccwrap` (`AEROFORGE_DROP_M64=1`) works around it here.
- **Supported OS range**: macOS ≥ 26.0 and glibc ≥ 2.38 follow from the current
  toolchains; macOS before 26, and Linux distributions with glibc < 2.38 (Ubuntu 22.04,
  Debian 12, RHEL 9), are unsupported. Widening it means rebuilding on older toolchains (above)
  and lowering the policy with a new measurement.
- **Cross-branch equality**: when #36 (`feat/desktop`) merges, a test must assert that the
  desktop app's `minimumSystemVersion`, `MIN_MACOS` and Linux baseline equal
  `platform-policy.json`.
- **Licence decisions for the maintainer**: casadi 3.8.2 and matplotlib 3.11.2 overrides (NeuralFoil
  stays blocked until both are `pass`/`accepted` *for redistribution*; the feat/service
  acceptance covers an optional dependency that AeroForge does not bundle); the kept
  `isa_table.csv`; the LGPL-2.1-or-later election for Xplot11. *(EISPACK in AVL and the routines whose comments cite Numerical Recipes,
  XFOIL `sort.f` HSORT and AVL `matrix.f` LUDCMP/BAKSUB, are resolved by the published-licence
  rule: XFOIL and AVL licensing follows their published licences, not comments in individual
  source files. LAPACK in AVL keeps its own BSD-3-Clause notice.)*
- **SU2, Open MPI, Construct2D** (§11.1): definitions and recipes with deployment target,
  relocation and bundled runtimes; the `openmpi` relocation design of §11.1 (compile prefix,
  run-path rewrite, `OPAL_PREFIX` in the child environment) and its relocated-tree `mpirun`
  acceptance test, including whether PRRTE/PMIx need their own prefix variables; licence
  overrides; then the same build → `check_release` → e2e path.
- **Windows payloads**: the PE import scan (§6) is minimal (imports and delay imports, system
  DLL list, no absolute paths); manifests/SxS assemblies and API-set forwarding are not
  modelled. It refuses what it cannot classify; Windows builds are not produced yet.
- **Adapter wiring**: when `feat/avl-xfoil` merges, `solvers.execution.find_executable` consults
  `aeroforge.components.find_executable` first (one call). Once the store holds the tool, the
  `.tools/bin` and PATH fallbacks become developer-only.
