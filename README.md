# AeroForge

Open aerospace engineering computational platform (Rust core + Python API + web workspace).

Status: early development (version 0.1.0; nothing has been released yet).

> **Notice.** AeroForge is early-stage research software. Its results have not been validated
> for engineering use and must be checked independently before being relied on.

## Scope

AeroForge is for engineering **analysis**, design, simulation and education of air vehicles.
The current scope is airplanes (civil and military; military airframes are analysed as aircraft)
and quadcopters. Other vehicle types (helicopters, tiltrotors, eVTOL, lighter-than-air) are
planned extension points, not implemented. Excluded without exception: weapon guidance,
targeting, interception, fire control, engagement and weapons-effects functionality. Only public,
non-proprietary information is used. This is the project's scope and contribution policy; it is
not a condition of the licence, which adds no field-of-use restrictions.

## Modules

- **Atmosphere**: ISA, gravity, wind, turbulence and atmospheric uncertainty.
- **Core numerics**: rotations, frames, integration, quadrature, roots, interpolation,
  differentiation, units and constants.
- **Flight dynamics**: 6-DOF equations of motion, trim, linearisation and rotor elements.
- **Control**: control design and stability margins, built on python-control.
- **Estimation**: state-estimation filters and declared-error checks.
- **Geometry**: wing lofting, bodies and meshes.
- **Geometry import**: OpenVSP, AVL, XFLR5 and CPACS models; STEP/IGES/STL/OBJ/glTF as reference
  geometry.
- **Airfoil families**: NACA series and other parametric airfoil families.
- **Airfoil import**: coordinate files, with diagnostics.
- **Airfoil CFD builds**: project-local Construct2D and SU2 builds for airfoil meshing and RANS.
- **AeroSandbox adapters**: vortex lattice, AeroBuildup and lifting line.
- **AVL and XFOIL adapters**: vortex-lattice and airfoil-panel analysis through the external
  programs.
- **Fixed-wing analyses**: mass, performance, mission, sizing and stability analysis nodes.
- **Structures**: section properties, cantilever beam and wing-box sizing.
- **F-16-class reference airplane**: the NASA TP 1538 model, for analysis only.
- **Benchmark dataset and scorer**: transcribed wind-tunnel and flight-test data, and a scorer
  that compares solver results with them.
- **Canonical aircraft model**: the single JSON description of an aircraft.
- **Analysis graph**: dependency-tracked analyses with caching and invalidation.
- **Execution layer**: per-node CPU and memory limits, checkpoint and resume, portable locks.
- **Monte Carlo statistics and optimisation**: confidence intervals, LHS/Sobol sampling and SciPy
  optimisers run through the analysis graph.
- **Remote compute worker**: runs analysis jobs on another machine.
- **Project store**: revisions and an event log per project.
- **Service**: the HTTP API and the MCP server.
- **Web IDE**: the browser workspace.
- **Desktop app**: the packaged application with its bundled runtime and updater.
- **Component manager**: on-demand, signed optional components (solvers, datasets, wheel sets).
- **AI agent integration**: AI assistants that work through the service's tools.

## Supported platforms

The desktop app's minimum operating systems are whatever its shipped components need, measured
on the binaries ([docs/design/desktop-updater.md](docs/design/desktop-updater.md), §3.15):

- **macOS 26.0 or later** (Apple silicon, or one of the Intel Macs that run macOS 26);
- **Windows 10 or later** (x64; XFOIL and AVL are not bundled on Windows yet,
  see [docs/install/solvers.md](docs/install/solvers.md));
- **Linux with glibc 2.38 or later** (x64 and arm64).

No desktop release has been published yet. Platform notes for running from source, including
Windows: [docs/platforms.md](docs/platforms.md).

### Desktop downloads

Release builds include a small [online setup ZIP](docs/modules/desktop.md#online-setup)
for each native installer. It downloads the full package after confirmation and verifies it
before opening it. Choose the full installer directly for the lowest total transfer.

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

### Try the bundled Navion

In **New project**, enter a name and select **Navion · NASA reference aircraft**.
The wind-tunnel option uses Shivers’ measured aileron response for the clean wing at
low power. Clear it to compute aileron yaw with AVL alone. The model, measurements
and source citations are available offline. Running the full example requires the
`aero` extra and [AVL 3.52](docs/install/solvers.md).

```sh
aeroforge init navion --example navion
aeroforge run navion
aeroforge init independent --example navion-unassisted
aeroforge run independent
```

This [experimental correction](docs/modules/yaw-transfer.md) is specific to the
reference wing. Its [reading uncertainty](validation/reports/yaw-transfer.md)
can change whether the yaw result falls within the reference band.

### Open the web IDE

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
pre-registered tolerances) and the [Code of Conduct](CODE_OF_CONDUCT.md).

Contact: the project publishes no e-mail address; every contact goes through GitHub.
- **security vulnerabilities**: privately, through GitHub private vulnerability reporting
  (the repository's Security tab → "Report a vulnerability"), as described in
  [SECURITY.md](SECURITY.md); never in a public issue;
- **source code requests** under the written offer in an installer's third-party notices, and
  any other question: an issue at <https://github.com/bradwasf/aeroforge/issues>.

## Licence
GPL-3.0-or-later — see [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
The documentation is under the same licence. The benchmark case compilation
(`validation/benchmarks/`) is GPL-3.0-or-later; its measured values are U.S. Government works,
as recorded per case. The examples in [`examples/`](examples/) are CC0-1.0, so you can copy them
into your own projects ([examples/LICENSE](examples/LICENSE)). Data and documentation licences:
[licenses/data-and-models.md](licenses/data-and-models.md).
Rationale and evidence: [docs/research/licensing.md](docs/research/licensing.md).
