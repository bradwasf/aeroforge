# Data, model-weight and documentation licence registry

Code licences are audited automatically (`cargo deny check licenses`,
`scripts/license_audit.py`). Data files, trained model weights, fonts, 3-D assets and
documentation are **not** covered by those tools and are tracked here (DECISIONS.md D-011).

Rules:
- One row per data asset that AeroForge uses, ships, or that arrives inside a dependency and
  could be used by AeroForge code.
- *Evidence* states what was actually read (file path inside the installed package, URL, date).
  Never infer a licence from the fact that data is "publicly available".
- Status vocabulary: **verified** (licence text read and compatible), **needs-review** (licence
  not established or compatibility open — do not use for essential functionality until
  resolved), **not-used** (present in a dependency, AeroForge does not use it; listed so nobody
  starts using it unknowingly), **pending-owner** (AeroForge's own material; licence decision
  pending).
- Facts and physical constants are not copyrightable as such, but tables, compilations and
  documents can be; record the source of every reference table used in tests in `SOURCES.md`
  as well.

Last reviewed: 2026-12-10 against the locked environment (`uv.lock`), AeroSandbox 4.2.10,
NeuralFoil 0.3.3.

## Model weights

| Asset | Where | Used by AeroForge | Licence | Evidence | Status |
|---|---|---|---|---|---|
| NeuralFoil trained network weights (`nn-*.npz`, `scaled_input_distribution.npz`) | `neuralfoil/nn_weights_and_biases/` in the NeuralFoil 0.3.3 wheel | Planned (aero adapter, `aero` extra) | MIT (package licence) | `neuralfoil-0.3.3.dist-info/licenses/LICENSE.txt`: MIT, "Copyright (c) 2023-2023 Peter Sharpe". No separate licence or notice file exists in `nn_weights_and_biases/`; the weights are distributed as package data under the package licence. | verified (weights); **needs-review** (training-data provenance: the airfoil set and solver used to generate training data were not reviewed — affects only claims about the model, not the right to redistribute the weights) |

## Datasets shipped inside dependencies

| Asset | Where | Used by AeroForge | Licence | Evidence | Status |
|---|---|---|---|---|---|
| Airfoil coordinate database (~2 170 `*.dat` files) | `aerosandbox/geometry/airfoil/airfoil_database/` (AeroSandbox 4.2.10) | Possibly, via `asb.Airfoil(name)` | Unknown for the data | AeroSandbox is MIT (`aerosandbox-4.2.10.dist-info/licenses/LICENSE.txt`), but `aerosandbox/geometry/airfoil/airfoil.py` describes the files as the "UIUC airfoil database"; the directory has no licence or provenance file. The UIUC Applied Aerodynamics Group's terms for the coordinate data were not read. | **needs-review** — establish the UIUC database terms before shipping coordinates or relying on them for essential functionality; prefer analytically generated sections (NACA 4/5-digit, Kulfan/CST) meanwhile |
| ISA sample tables (`isa_data/`) | `aerosandbox/atmosphere/isa_data/` | No (AeroForge implements its own atmosphere) | Unknown | `isa_data/CITATION.md`: layer table "pulled from" Wikipedia, sample values from engineeringtoolbox.com, retrieved 2021-01-31. No licence file. | not-used — do not use as test references; cite the primary standard instead |
| Turbine engine dataset (`data.xlsx`) | `aerosandbox/library/datasets/turbine_engines/` | No | Unknown | `README.md`: "All data compiled from Nathan Meier at jet-engine.net"; also contains military engines. No licence file. | not-used / **needs-review** if ever considered |
| Wind / tropopause statistics (`*.npy`, `strat-height-monthly.csv`) | `aerosandbox/library/datasets/winds_*` | No | Unknown | `aerosandbox/library/winds.py` docstring: "aggregate of data from 1972 to 2019"; no source dataset or licence named. | not-used |
| 3-D visualisation assets (`yf23`, `talon`) | `aerosandbox/dynamics/visualization/default_assets/` | No | Unknown | `README.md`: both models "from" thingiverse.com items 3322220 and 4726493, modified; Thingiverse licences vary per item (often CC-BY-NC) and were not read. | not-used — stripped from the desktop installer (below) |
| Matplotlib bundled fonts (DejaVu/STIX/Computer Modern/LastResort) | `matplotlib/mpl-data/fonts/` | Only via plotting in notebooks/oracle tests | OFL-1.1, BaKoMa Fonts Licence, Bitstream-Charter (test font) | `matplotlib-3.11.2.dist-info/LICENSE` sections (see the `matplotlib` override in `licenses/policy.toml`) | needs-review if matplotlib becomes a runtime dependency |

### Desktop installer: every non-code file of the AeroSandbox and NeuralFoil wheels

Inventory of AeroSandbox 4.2.10 and NeuralFoil 0.3.3 as installed from `uv.lock` (2026-12-10;
`.py`/`.pyc` excluded). The rule (`desktop/scripts/build_runtime.py` `STRIP_PACKAGE_DATA`): the
installer ships a data file only if its licence permits redistribution **and** an API AeroForge
calls needs it. Everything stripped is listed in the runtime's `RUNTIME.json` and the installer
notices as a modification of the MIT package. Evidence that AeroForge never reads a stripped file:
`tests/test_desktop_runtime_policy.py` R5 strips a copy of the installed wheels with the same
rules, runs every AeroSandbox/NeuralFoil call the aero adapters make (`Atmosphere(method="isa")`,
`Airfoil("nacaXXXX")`, `Airfoil(coordinates=…)`, `get_aero_from_neuralfoil`, `Airplane`, `Wing`,
`WingXSec`, `ControlSurface`, `Fuselage`, `VortexLatticeMethod`, `AeroBuildup`, `LiftingLine`) on
it with an audit hook on `open`, and requires that they succeed and open no stripped path; R1/R2
check AeroForge's own sources and start-up for the airfoil database; R6 checks that each rule
stops the build if upstream moves its data (a sentinel file found elsewhere in the package).

| Path (in the wheel) | Files, size | What reads it | Decision | Why |
|---|---|---|---|---|
| `aerosandbox/geometry/airfoil/airfoil_database/` | 2 174 `.dat`, 4.2 MiB | `asb.Airfoil(name)` for non-NACA names | **strip** | UIUC coordinates, no licence (row above; D-025) |
| `aerosandbox/dynamics/visualization/default_assets/` | `talon.stl`, `yf23.stl`, README; 2.1 MiB | default of `draw()` only | **strip** | Thingiverse models, licence not stated |
| `aerosandbox/library/datasets/turbine_engines/` | `data.xlsx`, README; 300 KiB | nothing (named in docstrings; fits are precomputed) | **strip** | jet-engine.net compilation, no licence |
| `aerosandbox/library/datasets/winds_and_tropopause_global/` | 3 `.npy`, 1 `.csv`; 321 KiB | `aerosandbox.library.winds` only | **strip** | source and licence not documented; AeroForge does not use it |
| `aerosandbox/library/datasets/winds_conus_summer/` | 3 `.npy`; 28 KiB | nothing | **strip** | as above |
| `aerosandbox/tools/statistics/raw_data.npz` | 42 KiB | nothing (named in a comment) | **strip** | provenance not documented |
| `aerosandbox/aerodynamics/aero_3D/test_aero_3D/…/test_low_ar_wings_validation/data/` | NASA TN D-3767 figure (`.jpg`), WebPlotDigitizer project (`.tar`), `.csv`; 2.8 MiB | upstream tests only | **strip** | test data, not needed at run time |
| `…/test_low_ar_wings_validation/cache/`, `…/test_vlm/cache/`, `geometry/airfoil/test_airfoil/naca0012.json` | 4 `.json`; 77 KiB | upstream tests only | **strip** | test caches |
| `aerosandbox/structures/ignore/cq.bat` | 37 B | nothing | **strip** | unused Windows batch file |
| `aerosandbox/atmosphere/isa_data/` | `isa_table.csv`, `isa_sample_values.csv`, `CITATION.md`; 3 KiB | **`import aerosandbox`** (module-level `pd.read_csv` in `_isa_atmo_functions.py`) | **keep** | required to import the package at all; the table holds the ISA layer constants (a published standard's values, retrieved from Wikipedia per `CITATION.md`); the sample values are read by upstream tests only and are kept with the table |
| `neuralfoil/nn_weights_and_biases/` | 9 `.npz`; 7.2 MiB | `get_aero_from_neuralfoil` | **keep** | the NeuralFoil model itself; MIT (row in "Model weights") |
| `README.md` files (11) | 12 KiB | nothing | keep | MIT documentation of the packages |

Re-run the inventory when AeroSandbox or NeuralFoil changes version: R5 fails if a rule no longer
matches the installed wheel, so a new data file is noticed at the next gate.

## Reference aircraft and validation data

| Asset | Source | Licence | Evidence | Status |
|---|---|---|---|---|
| Vertical-slice reference aircraft (D-009) | Not yet selected | — | — | pending — when chosen, record each document/table used (publisher, report number, URL, licence or public-domain basis, e.g. U.S. Government work under 17 U.S.C. §105) here and in `SOURCES.md`; proprietary manufacturer data and data under NDA or non-commercial terms are excluded (D-011) |
| WGS 84 constants (NIMA TR8350.2) | `SOURCES.md` [NIMA-TR8350.2] | Defining constants are facts; document is a U.S. DoD (NIMA) publication | `SOURCES.md` entry; the licence/public-domain status of the document itself was not checked | needs-review (document status only; constants are used as facts) |
| SI conversion factors (NIST SP 811) | `SOURCES.md` [NIST-SP811] | NIST publications are U.S. Government works | `SOURCES.md` entry; NIST copyright statement not read in this review | needs-review (document status only; exact factors are definitions) |

## AeroForge's own non-code material

| Asset | Licence | Status |
|---|---|---|
| Documentation (`docs/`, `*.md`) | Not yet chosen. Options: same licence as code (GPL-3.0-or-later) or CC-BY-SA-4.0 (one-way compatible with GPLv3). | pending-owner (D-008/D-011) |
| Example notebooks and example aircraft definitions | Not yet chosen; examples are usually best under a permissive licence (e.g. CC0-1.0 or MIT) so users can copy them into their own projects. | pending-owner |
| Generated artefacts (tables, plots, validation reports) | Inherit the licences of their inputs (data above) and of AeroForge. | track per artefact |

## Adding an entry

1. Locate the asset's licence text or statement (inside the package, the upstream repository,
   or the publisher's site). Save nothing proprietary into the repository.
2. Add a row with the exact evidence (path/URL, what it says, date read).
3. If the licence is unclear, mark **needs-review**; do not use the asset for essential
   functionality until resolved.
