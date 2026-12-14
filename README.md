# AeroForge

Open aerospace engineering computational platform (Rust core + Python API + web workspace).

Status: early development (version 0.1.0; nothing has been released yet). Verification evidence
for each module is in [`validation/reports/`](validation/reports/). Nothing in this README
describes functionality that is not implemented.

## Scope

AeroForge is for engineering **analysis**, design, simulation and education of air vehicles.
The current scope is airplanes (civil and military; military airframes are analysed as aircraft)
and quadcopters. Other vehicle types (helicopters, tiltrotors, eVTOL, lighter-than-air) are
planned extension points, not implemented. Excluded without exception: weapon guidance,
targeting, interception, fire control, engagement and weapons-effects functionality. Only public,
non-proprietary information is used. This is the project's scope and contribution policy; it is
not a condition of the licence, which adds no field-of-use restrictions.

## Module status

Every module is classed in one of four status classes, defined in
[CONTRIBUTING.md](CONTRIBUTING.md#status-claims): **experimental**, **implemented**,
**numerically verified** and **benchmark validated**. The table gives the status recorded in each
module's verification report. Where parts of a module differ, it gives the **lowest** part's
status and names the exceptions. "Not classified" means no report has assigned a status class
yet.

| Module | Status | Notes | Evidence |
|---|---|---|---|
| Atmosphere (ISA, gravity, wind, turbulence, uncertainty) | numerically verified | `isa` alone is benchmark validated. Dryden turbulence is not benchmark validated. | [report](validation/reports/atmosphere-verification.md) |
| Core numerics (rotations, frames, integration, quadrature, roots, interpolation, differentiation, units, constants) | implemented | Most parts are numerically verified. `constants` is implemented (primary-source check outstanding). `integrate` and `interp` were last classed as implemented overall pending edge-case fixes. | [report](validation/reports/core-verification.md) |
| Flight dynamics (6-DOF, trim, linearisation, rotor elements) | implemented | The rotor element is implemented. Most other parts, trim and linearisation included, are numerically verified. Linearisation agrees with published model results (Navion). | [report](validation/reports/dynamics-verification.md) |
| Control (python-control based design and margins) | numerically verified | | [report](validation/reports/control-verification.md) |
| Estimation (filters, declared-error bounds) | numerically verified | The filter components and the declared-error check are numerically verified (report §23 for the check). Not benchmark validated. | [report](validation/reports/estimation-verification.md) |
| Geometry (wing lofting, bodies, meshes) | numerically verified | Within the validity domain in the report. Some open items for extreme inputs are listed there. | [report](validation/reports/geometry-verification.md) |
| Geometry import (OpenVSP, AVL, XFLR5, CPACS; STEP/IGES/STL/OBJ/glTF as reference geometry) | implemented | | [report](validation/reports/geometry-import.md), [verification](validation/reports/geometry-import-verification.md) |
| Airfoil families (NACA series) | not classified | Each family has been verified, but no status class has been assigned. | [report](validation/reports/airfoil-families-verification.md) |
| Airfoil import (coordinate files with diagnostics) | implemented | | [report](validation/reports/airfoil-import-verification.md) |
| Airfoil CFD builds (Construct2D, SU2) | experimental | The builds are numerically verified. SU2 RANS for airfoils as a user-facing capability is experimental. | [report](validation/reports/airfoil-cfd-verification.md) |
| AeroSandbox adapters (VLM, AeroBuildup, lifting line) | implemented | The VLM adapter is numerically verified. AeroBuildup and lifting line are implemented, with open items. | [report](validation/reports/aero-adapters-verification.md) |
| AVL and XFOIL adapters | numerically verified | XFOIL alone is benchmark validated, for the NACA 0012 at Re 2e6–1.9e7 and M 0.15 only, and results outside that regime are flagged. AVL is not benchmark validated. | [report](validation/reports/avl-xfoil-verification.md) |
| Fixed-wing analyses | numerically verified | No analysis node is benchmark validated. | [report](validation/reports/analyses-verification.md) |
| Structures (section properties, cantilever beam, wing-box sizing) | numerically verified | The section is numerically verified in the report; the beam and wing box are numerically verified after the SV-3, SV-5 and SV-6 fixes ([fix round](validation/reports/structures.md)). The wing-box tip-deflection error estimate is indicative, not a bound. Not benchmark validated: no measured structure has been compared. | [report](validation/reports/structures-verification.md) |
| F-16-class reference airplane (NASA TP 1538, analysis only) | implemented | The aero build-up is numerically verified and the deep-stall trims are benchmark validated (agreement with TP 1538's reading of its own wind-tunnel tables, not an independent measurement). The 1g trims, lateral modes and static margin are implemented, with open findings in the report. | [report](validation/reports/f16-verification.md) |
| Benchmark dataset and scorer | implemented | | [report](validation/reports/benchmarks-verification.md) |
| Canonical aircraft model | numerically verified | | [report](validation/reports/model-graph-verification.md) |
| Analysis graph | implemented | | [report](validation/reports/model-graph-verification.md) |
| Execution layer (per-node CPU and memory limits, checkpoint and resume, portable locks) | implemented | The Windows paths (Job Objects, `msvcrt` locks) are tested on Windows x64 and arm64; the end of node processes when the service itself is killed is untested there ([docs/platforms.md](docs/platforms.md)). Per-node CPU time is a measured lower bound. | [report](validation/reports/execution.md) |
| Monte Carlo statistics and optimisation workspace (t and order-statistic intervals, LHS/Sobol replicates, SciPy drivers through the graph) | implemented | Analytic and oracle cases by the implementer (Sellar cross-checked with OpenMDAO); trust-constr's KKT check fails one pre-registered case. No web panel yet. | [report](validation/reports/mc-optimisation.md) |
| Remote compute worker | experimental | | [report](validation/reports/execution.md), [docs](docs/execution/worker.md) |
| Project store (revisions, event log) | numerically verified | The Windows lock path (`msvcrt`) is tested on Windows x64 and arm64: exclusion between processes in the lock module, and the project-store tests, which take the project lock through it ([docs/platforms.md](docs/platforms.md)). | [report](validation/reports/model-graph-verification.md) |
| Service (HTTP API, MCP server) | numerically verified | | [report](validation/reports/service-verification.md) |
| Web IDE | implemented | | [report](validation/reports/web-verification.md) |
| Desktop app | implemented | | [report](validation/reports/desktop-verification.md) |
| Component manager | implemented | | [report](validation/reports/components-verification.md) |
| AI agent integration | experimental | | [report](validation/reports/ai-agents-verification.md) |

## Supported platforms

The desktop app's minimum operating systems are whatever its shipped components need, measured
on the binaries ([docs/design/desktop-updater.md](docs/design/desktop-updater.md), §3.15):

- **macOS 26.0 or later** (Apple silicon, or one of the Intel Macs that run macOS 26);
- **Windows 10 or later** (x64; XFOIL and AVL are not bundled on Windows yet,
  see [docs/install/solvers.md](docs/install/solvers.md));
- **Linux with glibc 2.38 or later** (x64 and arm64).

No desktop release has been published yet. From source, development and the local gate run on
macOS on Apple silicon. Linux arm64 is exercised in containers for the solver and component
builds. Windows x64 and arm64 are tested from source on GitHub-hosted runners: the locked
install and the Python test suite, without AVL or XFOIL and without the desktop shell
([docs/platforms.md](docs/platforms.md)). Linux x86_64 is not yet tested from source.

## Install from source

Prerequisites:
- git;
- [rustup](https://rustup.rs) (it installs the toolchain pinned in `rust-toolchain.toml`);
- [uv](https://docs.astral.sh/uv/) (Python 3.12 or newer; the repository pins 3.13);
- Node.js 22 or newer with npm, for the web UI;
- `cargo-deny`, for the full quality gate;
- optionally gfortran and make, to build XFOIL and AVL.

```sh
git clone https://github.com/bradwasf/aeroforge.git
cd aeroforge
uv sync --all-extras --all-groups        # creates .venv and builds the Rust extension
(cd web && npm ci && npm run build)      # optional: the web UI, served by aeroforge-server
bash scripts/build_xfoil.sh              # optional: XFOIL and AVL from pinned, checksummed
bash scripts/build_avl.sh                #   sources, into .tools/
```

The extras are optional. A plain `uv sync` installs the core. `--all-extras` adds the server,
AI, MCP, report, I/O, CAD, aerodynamics and control extras (see `pyproject.toml`).

## Quick start

Run the full local quality gate. There is no hosted CI, by design, and the gate must pass
before anything is merged:

```sh
scripts/check.sh          # full gate: Rust, Python, web, licences, advisories, notices
scripts/check.sh --fast   # quicker subset while iterating
```

Use the CLI (`uv run aeroforge --help` lists every command). Projects live in the AeroForge
home, by default `<repo>/.aeroforge` (`--home DIR` chooses another). Every setting is in
Settings in the app, or `uv run aeroforge settings get` / `set KEY VALUE` on the command line;
no file needs editing.

```sh
uv run aeroforge airfoil import tests/data/geometry_import/avl/af4415.dat   # import with diagnostics
uv run aeroforge import tests/data/geometry_import/avl/trainer.avl -o trainer.json
uv run aeroforge init "Trainer" --model trainer.json                        # create a project
uv run aeroforge list
```

Start the local service and open the web IDE:

```sh
uv run aeroforge-server     # API on 127.0.0.1 only; serves web/dist if built
uv run aeroforge ui         # in a second terminal: opens the IDE, signed in
```

More documentation:
- the HTTP API: [docs/api.md](docs/api.md);
- the MCP server for AI agents: [docs/mcp.md](docs/mcp.md);
- each module: [docs/modules/](docs/modules/);
- architecture: [ARCHITECTURE.md](ARCHITECTURE.md);
- conventions (units, frames, signs): [docs/conventions.md](docs/conventions.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) (GPL-3.0-or-later, DCO sign-off, local gate, cited sources,
pre-registered tolerances) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report vulnerabilities
privately, as described in [SECURITY.md](SECURITY.md).

## Licence
GPL-3.0-or-later — see [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
The documentation is under the same licence. The benchmark case compilation
(`validation/benchmarks/`) is GPL-3.0-or-later; its measured values are U.S. Government works,
as recorded per case. The examples in [`examples/`](examples/) are CC0-1.0, so you can copy them
into your own projects ([examples/LICENSE](examples/LICENSE)). Data and documentation licences:
[licenses/data-and-models.md](licenses/data-and-models.md).
Rationale and evidence: [docs/research/licensing.md](docs/research/licensing.md).
