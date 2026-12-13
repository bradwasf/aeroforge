# Component manager (`aeroforge.components`)

Status: **implemented** (T23, branch `feat/component-manager`). Tests and end-to-end evidence are
in `validation/reports/components.md`. Independently verified once (`validation/reports/components-verification.md`,
VC-01..VC-16); the fixes are in the same validation report, pending re-verification. Module status uses the
status classes in `README.md` ("Module status"). The design (component model, minisign threshold trust,
transactional store, licence gating, and interfaces) is in
`docs/design/component-manager.md`.

The manager installs, updates, verifies and removes optional solvers, Python packages and
datasets for the user, with no compilers, package managers or global changes. Everything it
installs is signed, licence-checked, platform-checked and isolated in one per-user store.

| Module | Contents |
|---|---|
| `model` | manifest, artifact and index parsers (all schema and cross-field rules) |
| `signing`, `keysets` | minisign-format Ed25519 signatures; threshold keysets with rotation records |
| `fetch` | HTTPS-only, size-capped, resumable downloads with SHA-256 checks |
| `archive` | defensive tar extraction; tree listing and digest |
| `store` | store layout, inter-process lock, journalled transactions, crash recovery |
| `wheels` | wheel sets installed with pypa `installer` (RECORD validation, no bytecode) |
| `manager` | `ComponentManager`: sources, refresh, install, update, verify, remove, gc, guided registration |
| `lockfile`, `runtime` | project locks and provenance; `find_executable`, `activate_python` |
| `bundle` | offline bundle export and import |
| `cli` | `aeroforge-components` / `python -m aeroforge.components` (exit codes 0–4) |
| `service_api` | tool table and FastAPI router for the service/MCP layer; agents get the read tier only |
| `publish` | deterministic artifacts, index assembly and test signing (build hosts and tests) |

## Using it

```sh
aeroforge-components list --available
aeroforge-components info xfoil
aeroforge-components install xfoil            # verifies signature, hash, licence, platform
aeroforge-components verify                   # re-hashes installed trees, runs smoke tests
aeroforge-components lock xfoil --project ./my-project
aeroforge-components export-bundle offline.tar xfoil avl
aeroforge-components import-bundle offline.tar  # on an air-gapped machine
aeroforge-components source xfoil --out ./src   # corresponding source of a GPL binary
```

From Python:

```python
from aeroforge.components import find_executable, activate_python, component_provenance
xfoil = find_executable("xfoil", project_dir=project)   # absolute path from the store, never PATH
activate_python("neuralfoil", project_dir=project)       # wheel set importable in this runtime
```

No production index or key exists yet (open items: production keys, hosting). Until then the
manager has no source configured, `update` says so and exits 0, and components arrive by bundle.

## Catalogue

`packaging/components/*.json` holds the definitions; measured builds are recorded in
`packaging/components/built/`. Summary (design §11 has the full table):

| Component | Platforms built | Download (B) | Licence verdict |
|---|---|---|---|
| xfoil 6.99.0 r1 | macos-aarch64 (≥ 26.0), linux-aarch64 (glibc ≥ 2.38); release-eligible | 403 232 / 478 316 | pass |
| avl 3.52.0 r1 | macos-aarch64 (≥ 26.0), linux-aarch64 (glibc ≥ 2.38); release-eligible | 408 028 / 482 024 | pass |
| neuralfoil 0.3.3 r1 | macos-aarch64 cp313 | 97 771 520 | needs-review (casadi, matplotlib) — not installable |
| aeroforge-benchmarks 0.1.0 r1 | any | 33 316 | pass |

SU2 and JSBSim are not available yet. SU2 (serial, OpenMP and MPI variants, with Open MPI as a
dependency component) and Construct2D are planned from the T22-05 builds (design §3.1, §11.1).
UIUC airfoil coordinates are never bundled.

Every native payload must be relocatable, built for its declared CPU, loaded by the system
loader, and declare an OS floor at least as high as the measured one and no higher than the
platform policy (`packaging/components/platform-policy.json`). That policy is the
maximum floor measured on everything shipped (macOS 26.0 from the static GCC runtime, glibc
2.38 from `gcc:14`'s `libgfortran.a`), and it is the single source of truth for the supported
OS minimums; a test keeps it equal to the measured catalogue. It carries `NOTICES.json` listing every statically linked or bundled
library with its licence texts, and static libraries must be declared in the definition (the
build fails on an undeclared one). `scripts/components/binscan.py` enforces all of this in the
build and again in `check_release.py` (design §6). The XFOIL and AVL builds pass it and are
release-eligible.

Installing a component installs its dependency closure; every member is licence-, platform-
and space-checked before anything is downloaded, and licence terms are accepted per component,
only after they were displayed. Through the service, human actions also need a one-time
confirmation from an interactive surface (desktop dialog or terminal prompt). This guards
against the assistant and MCP tiers; it is not a boundary against other programs running as
the same OS user (design §8.4).

## Limits

- Platforms without a built artifact (Windows, macOS x86_64, Linux x86_64, older macOS or glibc)
  get guidance instead: build from the published source and `register-external`.
- The wheel set targets the CPython 3.13 runtime and checks the exact numpy and scipy versions it
  was built against; a runtime upgrade needs a rebuilt set.
- The service layer's router is mounted in the AeroForge API under `/api/components`
  (`aeroforge.server.app`): behind the API token and the Host/Origin checks, every action that
  changes installed software human-only and confirmed by the broker's prompt (docs/api.md,
  "Components"). `aeroforge-server` in a terminal confirms on that terminal; the desktop app's
  sidecar has no prompt yet, so it refuses those actions and the desktop's Updates & Data window
  stays the place to see components. A web page for installing components is a follow-up.
- Settings → Advanced → Components changes the update-check switch and the sources (the same
  document as `aeroforge components sources`; docs/design/settings.md, "Component settings").
- The AVL and XFOIL adapters find their programs in the tools folder and on `PATH`; they do not
  consult external registrations yet, so registering a build changes what the component list
  shows, not which program an analysis runs.
