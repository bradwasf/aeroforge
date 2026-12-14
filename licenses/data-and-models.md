# Data, model-weight and documentation licence registry

Code licences are audited automatically (`cargo deny check licenses`,
`scripts/license_audit.py`). Data files, trained model weights, fonts, 3-D assets and
documentation are **not** covered by those tools and are tracked here under AeroForge's open-source licence compliance policy.

Rules:
- One row per data asset that AeroForge uses, ships, or that arrives inside a dependency and
  could be used by AeroForge code.
- *Evidence* states what was actually read (file path inside the installed package, URL, date).
  Never infer a licence from the fact that data is "publicly available".
- Status vocabulary: **verified** (licence text read and compatible), **needs-review** (licence
  not established or compatibility open — do not use for essential functionality until
  resolved), **not-used** (present in a dependency, AeroForge does not use it; listed so nobody
  starts using it unknowingly), **pending-decision** (AeroForge's own material; licence decision
  pending), **decided** (AeroForge's own material; licence chosen by the maintainer, date given),
  **resolved** (a needs-review question settled by the project's written assessment in the row;
  this is the project's assessment, not legal advice).
- Facts and physical constants are not copyrightable as such, but tables, compilations and
  documents can be; record the source of every reference table used in tests in `SOURCES.md`
  as well.

Last reviewed: 2026-12-10 against the locked environment (`uv.lock`), AeroSandbox 4.2.10,
NeuralFoil 0.3.3. Licences of AeroForge's own non-code material, the Förster 2015 row and the
reference-aircraft row updated 2026-12-13.

## Model weights

| Asset | Where | Used by AeroForge | Licence | Evidence | Status |
|---|---|---|---|---|---|
| NeuralFoil trained network weights (`nn-*.npz`, `scaled_input_distribution.npz`) | `neuralfoil/nn_weights_and_biases/` in the NeuralFoil 0.3.3 wheel | Planned (aero adapter, `aero` extra) | MIT (package licence) | `neuralfoil-0.3.3.dist-info/licenses/LICENSE.txt`: MIT, "Copyright (c) 2023-2023 Peter Sharpe". No separate licence or notice file exists in `nn_weights_and_biases/`; the weights are distributed as package data under the package licence. | verified (weights); **needs-review** (training-data provenance: the airfoil set and solver used to generate training data were not reviewed — affects only claims about the model, not the right to redistribute the weights) |

## Datasets shipped inside dependencies

| Asset | Where | Used by AeroForge | Licence | Evidence | Status |
|---|---|---|---|---|---|
| Airfoil coordinate database (~2 170 `*.dat` files) | `aerosandbox/geometry/airfoil/airfoil_database/` (AeroSandbox 4.2.10) | Possibly, via `asb.Airfoil(name)` | Unknown for the data | AeroSandbox is MIT (`aerosandbox-4.2.10.dist-info/licenses/LICENSE.txt`), but `aerosandbox/geometry/airfoil/airfoil.py` describes the files as the "UIUC airfoil database"; the directory has no licence or provenance file. UIUC terms read 2026-12-10 (T22 design §3.2): **no licence** is stated for the coordinates on `ads.html`, `ads_faq.html`, `coord_database.html` or in the database zip; only a site footer "© 1994 - 2026 UIUC Applied Aerodynamics Group" (the GPL text on `ads.html` concerns XFOIL; UIUC's GPL-2.0 terms cover the separate LSAT test data). | **needs-review / not-used** — AeroForge does not use or ship these files (third-party airfoil databases are never bundled; user-initiated fetch with provenance is used instead); analytically generated sections (NACA, CST) meanwhile |
| ISA sample tables (`isa_data/`) | `aerosandbox/atmosphere/isa_data/` | No (AeroForge implements its own atmosphere) | Unknown | `isa_data/CITATION.md`: layer table "pulled from" Wikipedia, sample values from engineeringtoolbox.com, retrieved 2021-01-31. No licence file. | not-used — do not use as test references; cite the primary standard instead |
| Turbine engine dataset (`data.xlsx`) | `aerosandbox/library/datasets/turbine_engines/` | No | Unknown | `README.md`: "All data compiled from Nathan Meier at jet-engine.net"; also contains military engines. No licence file. | not-used / **needs-review** if ever considered |
| Wind / tropopause statistics (`*.npy`, `strat-height-monthly.csv`) | `aerosandbox/library/datasets/winds_*` | No | Unknown | `aerosandbox/library/winds.py` docstring: "aggregate of data from 1972 to 2019"; no source dataset or licence named. | not-used |
| 3-D visualisation assets (`yf23`, `talon`) | `aerosandbox/dynamics/visualization/default_assets/` | No | Unknown | `README.md`: both models "from" thingiverse.com items 3322220 and 4726493, modified; Thingiverse licences vary per item (often CC-BY-NC) and were not read. | not-used — **must not** be shipped by AeroForge; stripped from the desktop installer (below) |
| Matplotlib bundled fonts and AFM metrics (DejaVu/STIX/Computer Modern/LastResort; `fonts/afm`, `fonts/pdfcorefonts`) | `matplotlib/mpl-data/fonts/` | Not by AeroForge code; matplotlib is installed with the `control` extra (python-control requires it) and used in notebooks/oracle tests | OFL-1.1, BaKoMa Fonts Licence, Bitstream-Charter (test font) | `matplotlib-3.11.2.dist-info/LICENSE` sections (see the `matplotlib` override in `licenses/policy.toml`) | pip installation accepted under GPL-3.0-or-later as part of the optional `control` extra; **needs-review for redistribution in a bundle** (2026-12-10 component-catalogue review: the wheel's LICENSE does not cover DejaVu, and 41 Adobe AFM files say "All Rights Reserved"). `bundling = "needs-review"` in the policy makes `license_audit.py --strict` fail for a bundled matplotlib |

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
| `aerosandbox/geometry/airfoil/airfoil_database/` | 2 174 `.dat`, 4.2 MiB | `asb.Airfoil(name)` for non-NACA names | **strip** | UIUC coordinates, no licence (row above; third-party airfoil databases are never bundled) |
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
| Vertical-slice reference aircraft: Ryan/North American Navion (`data/reference/navion/`: `source-data.json`, `navion.aircraft.json`, `drawing-measurements.json`; benchmark case `validation/benchmarks/cases/suit1972.navion.flight-derivatives.json`) | `SOURCES.md` [SUIT-TND6643] NASA TN D-6643 (NTRS 19720011369), [TEPER-CR96008] NASA CR-96008 / STI TR-176-1 (NTRS 19690022405), [SHIVERS-TND5857] NASA TN D-5857 (NTRS 19700022370) | TN D-6643: U.S. Government work (NASA, 17 U.S.C. §105). CR-96008 is a contractor report (Systems Technology Inc.) and TN D-5857 a NASA technical note; no copyright determination for either is recorded in the repository. The values used are numeric facts | TN D-6643: NTRS API record, `copyright.determinationType` GOV_PUBLIC_USE_PERMITTED, `distribution` PUBLIC, read 2026-12-10 (recorded in the benchmark case's `source.licence`). All three: citation, URL and PDF SHA-256 in `source-data.json` `sources`, accessed 2026-12-10. Only tabulated values and positions measured from Teper's Fig. X-1 three-view are used (`measure_fig_x1.py`); no text, figure or PDF is committed | verified (TN D-6643); **needs-review** (document status of CR-96008 and TN D-5857: read their NTRS copyright determinations; the values are used as cited facts) |
| F-16-class reference airplane data: NASA TP 1538 Table I, Table III, Appendices A–B, Fig. 15 (`validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json`, `data/reference/f16-tp1538/`) | `SOURCES.md` [NGUYEN-TP1538], NTRS 19800005879 | U.S. Government work (NASA, 17 U.S.C. §105); the tabulated values are facts | NTRS API citation 19800005879, read 2026-12-11: `copyright.determinationType` GOV_PUBLIC_USE_PERMITTED, `distribution` PUBLIC; PDF SHA-256 in the case file. The PDF is not committed | verified. Only flight-dynamics data are used; the report's air-combat tracking task is not used |
| WGS 84 constants (NIMA TR8350.2) | `SOURCES.md` [NIMA-TR8350.2] | Defining constants are facts; document is a U.S. DoD (NIMA) publication | `SOURCES.md` entry; the licence/public-domain status of the document itself was not checked | needs-review (document status only; constants are used as facts) |
| SI conversion factors (NIST SP 811) | `SOURCES.md` [NIST-SP811] | NIST publications are U.S. Government works | `SOURCES.md` entry; NIST copyright statement not read in this review | needs-review (document status only; exact factors are definitions) |
| NASA TMR NACA 0012 grid 113×33 (`validation/reference/tmr/n0012_113-33.p2dfmt.gz`) | TMBWG/turbmodels commit 20a39f5, `NACA0012_grids/` (`SOURCES.md` [TMR-GRID-113]) | CC0-1.0 | repository `LICENSE` (CC0 1.0 Universal), read 2026-12-10; hash and provenance in `validation/reference/tmr/PROVENANCE.json` | verified — committed (61 kB gzip) for the SU2 smoke test |
| Crazyflie 2.0 reference quadcopter: identified mass, inertia, thrust/ω/torque maps, motor transfer function and rotor drag (`analyses/multirotor/crazyflie2_source_data.json`) | Förster 2015, ETH Zurich bachelor thesis (`SOURCES.md` [FOERSTER2015]) | document: In Copyright – Non-Commercial Use Permitted (rightsstatements.org InC-NC/1.0, ETH Research Collection record) | record read 2026-12-11. Only numeric results (published fits) are used, as cited facts. No text, figures or tables are reproduced beyond the numbers and their locations | **resolved 2026-12-13, kept** (the project's assessment, not legal advice): the InC-NC/1.0 statement covers the thesis as a document. AeroForge uses only its published numeric identification results, cited with their locations, and reproduces no text, figures or tables beyond those numbers. Numeric measurement results are facts, not protected expression, so the policy's exclusion of non-commercial data is not taken to apply to them. Re-assess if more than numbers is ever taken from the thesis |
| Crazyflie firmware constants, mixer layout, PID gains and the 2015 thrust-stand table | Bitcraze crazyflie-firmware commit 7adfec60 (`SOURCES.md` [BITCRAZE-FW]) | GPL-3.0 | repository licence and file headers read 2026-12-11. Numbers and published equations only, no code copied | verified |
| Crazyflie 2.0 and 250 mAh battery datasheet values | Bitcraze datasheets (`SOURCES.md` [BITCRAZE-DS-CF20], [BITCRAZE-DS-250MAH]) | manufacturer datasheets, no licence stated | specification values used as cited facts | needs-review (document status only) |
| Crazyflie propeller geometry and isolated static C_T/C_P | UIUC Propeller Database Vol. 2 (`SOURCES.md` [UIUC-PROPDB-V2]) | no licence stated on the site | data files read 2026-12-11. The values are transcribed into the source-data JSON | needs-review |

## AeroForge's own non-code material

| Asset | Licence | Status |
|---|---|---|
| Documentation (`docs/`, `*.md` written by the project) | GPL-3.0-or-later, the same as the code (`LICENSE`). | decided 2026-12-13 |
| Benchmark case data (`validation/benchmarks/cases/*.json`, the schema, the transcription records; the `aeroforge-benchmarks` component) | The compilation (selection, arrangement, notes, transcription records) is under GPL-3.0-or-later. The underlying measured data are U.S. Government works, as recorded per case in `source.licence`. | decided 2026-12-13 |
| Examples (`examples/`; at present `examples/navion_slice.py`; there are no example notebooks or separate example aircraft files yet) | CC0-1.0 (`examples/LICENSE`, legal text `licenses/texts/CC0-1.0-legalcode.txt`), so users can copy them into their own projects. Data the examples read from elsewhere in the repository (e.g. `data/reference/navion/`) keep their own rows above. Test fixtures such as `aeroforge.testing.example_aircraft_dict` are part of the `aeroforge` package and stay GPL-3.0-or-later. | decided 2026-12-13 |
| Generated artefacts (tables, plots, validation reports) | Inherit the licences of their inputs (data above) and of AeroForge. | track per artefact |

## Data in redistributed components (T23 component manager)

What the signed components (`packaging/components/`, design `docs/design/component-manager.md` §7)
carry or deliberately leave out. Component distribution is redistribution.

| Asset | Component | Shipped | Licence | Evidence | Status |
|---|---|---|---|---|---|
| NeuralFoil weights (row above) | `neuralfoil` 0.3.3 wheel set | yes, unmodified inside the NeuralFoil wheel | MIT | as above; wheel SHA-256 equals the `uv.lock` hash | verified (weights) |
| UIUC-derived airfoil coordinates (`airfoil_database/`, 2 170+ files) | `neuralfoil` (AeroSandbox wheel) | **no**: removed at build, RECORD rewritten; build fails if the path disappears upstream | none found | per-path counts and listing hash in `packaging/components/built/neuralfoil-*.json`; full list inside the signed `wheelset.json` | needs-review / never bundled (T22: user-initiated fetch only) |
| ISA sample values (`isa_data/isa_sample_values.csv`) | `neuralfoil` (AeroSandbox wheel) | **no** (removed) | unknown (engineeringtoolbox.com copy) | `isa_data/CITATION.md` | not-used |
| ISA layer table (`isa_data/isa_table.csv`, 8 rows) | `neuralfoil` (AeroSandbox wheel) | **yes** | facts: base altitudes, lapse rates and base temperatures that define the standard atmosphere (ISO 2533 / [US76] Table 4); CITATION.md says copied from Wikipedia | `import aerosandbox` reads it at import time (`atmosphere/_isa_atmo_functions.py`, measured: import fails without it); rows 1–7 equal [US76] Table 4 (Hb, LM,b, TM,b); the 84.852 km row gives −86.28 °C (186.87 K) where [US76] gives 186.946 K (checked 2026-12-10 against `crates/aeroforge-atmos/src/isa.rs`) | shipped as facts; **flagged for maintainer review** |
| Turbine engine data, wind statistics, Thingiverse 3-D assets | `neuralfoil` (AeroSandbox wheel) | **no** (removed) | unknown / per-item | rows above | not-used / must not ship |
| Benchmark case files (15 cases from 0.2.0, with NASA TP 1538 Table III as reference-only data), schema, transcription records | `aeroforge-benchmarks` 0.2.0 | yes | compilation: GPL-3.0-or-later; data: U.S. Government works, NTRS `GOV_PUBLIC_USE_PERMITTED` / distribution PUBLIC per case | `LICENCE-EVIDENCE.json` in the artifact; build refuses a case without the NTRS determination | verified (sources); decided 2026-12-13 (outbound: GPL-3.0-or-later for the compilation; row in "AeroForge's own non-code material") |
| GNU GPL v2 text, Xplot11 LGPL v2 text | `xfoil`, `avl` | yes (COPYING, COPYING.LIB) | licence texts | hashes pinned in the definitions | verified |

## Adding an entry

1. Locate the asset's licence text or statement (inside the package, the upstream repository,
   or the publisher's site). Save nothing proprietary into the repository.
2. Add a row with the exact evidence (path/URL, what it says, date read).
3. If the licence is unclear, mark **needs-review**; do not use the asset for essential
   functionality until resolved.

## Airfoil geometry used by the AVL/XFOIL adapters and cross-validation

| Asset | Where | Used by AeroForge | Licence | Evidence | Status |
|---|---|---|---|---|---|
| NACA 4-/5-digit ordinates generated by XFOIL's `NACA` command | produced at run time by `aeroforge.solvers.aero.xfoil.naca_coordinates` (XFOIL 6.99 `naca.f`) into a temporary directory; never stored in the repository | Yes: AVL `AFILE` sections for 5-digit airfoils; both codes in tests/test_cross_xfoil_neuralfoil.py | Output of a GPL-2.0-or-later program (the program's licence does not extend to its output); the NACA section equations are published analytic definitions | `naca.f` header (GPL-2.0-or-later); equations per Abbott & von Doenhoff via XFOIL | verified — used instead of the UIUC-database copy of NACA 23012 that `asb.Airfoil("naca23012")` would load (see the needs-review row above) |
| AVL and XFOIL example inputs (`runs/`, sample sessions) | inside the downloaded source tarballs under `.tools/build/` (git-ignored) | No (read as format documentation only) | GPL-2.0-or-later (part of the source distributions) | tarball contents, read 2026-12-10 | not-used — not copied into the repository |
