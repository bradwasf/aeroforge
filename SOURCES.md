# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified (research worker, 2026-12-10): copy of the 3rd ed. dated 4 July 1997 incl. Amendment 1
  (3 Jan 2000), Internet Archive snapshot of
  http://earth-info.nga.mil/GandG/publications/tr8350.2/wgs84fin.pdf (sha256 df2004…3309; NGA site
  reset connections). a, 1/f, GM, ω match Table 3.1 (p.3-5); γe, γp, k match Table 3.4 (p.3-7);
  derived b, e² match Table 3.3 to 4.5e-5 m and 1.3e-15. No value discrepancy. Note: edition date is
  1997 (3rd ed.) + 2000 amendment, not "3rd ed., 2000".
- [NIST-SP811] A. Thompson, B. N. Taylor, *Guide for the Use of the International System of Units*,
  NIST SP 811, 2008. — Used for: exact conversion factors in `aeroforge_core::units`.

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md).

## Software (source code consulted)
- [SCIPY-RK] SciPy developers, `scipy/integrate/_ivp/rk.py` (class `RK45`, `RkDenseOutput`),
  BSD-3-Clause, main branch as fetched 2026-12-10.
  https://raw.githubusercontent.com/scipy/scipy/main/scipy/integrate/_ivp/rk.py
  — Used for: Dormand–Prince 5(4) coefficients C, A, B, E and the quartic dense-output matrix P
  (the file cites Dormand & Prince 1980 and Shampine 1986) in `aeroforge_core::integrate`;
  step-ratio bounds 0.2 / 10 and safety factor 0.9.
  — Verified: rational values transcribed into `DP_*` constants. A test independently checks
  all order conditions up to order 5 for b, order 4 for b̂, and the continuous order-4
  conditions for P.
- [QUADPACK-QK15] R. Piessens, E. de Doncker, QUADPACK `qk15.f` (15-point Gauss–Kronrod rule),
  netlib. https://www.netlib.org/quadpack/qk15.f
  — Used for: G7/K15 abscissae XGK and weights WGK, WG in `aeroforge_core::quadrature`.
  — Verified: 16-digit DATA values transcribed. A test independently checks exactness of K15
  to degree 22 and of G7 to degree 13 (worst relative error 6.4e-16).

## Reference-aircraft sources (research worker, accessed 2026-12-10)
- [SUIT-TND6643] W. T. Suit, *Aerodynamic Parameters of the Navion Airplane Extracted from Flight
  Data*, NASA TN D-6643 (L-7910), 1972. https://ntrs.nasa.gov/citations/19720011369
  — Used for: Navion geometry, mass, inertia (Table I), flight conditions (Table II), flight-extracted
  derivatives (Tables VII, IX, XII, XIII). — Verified: each value read from rendered page image and
  PDF text layer (PDF sha256 330fae…8a70); see data/reference/navion/source-data.json.
- [TEPER-CR96008] G. L. Teper, *Aircraft Stability and Control Data*, STI TR-176-1, NASA CR-96008,
  1969. https://ntrs.nasa.gov/citations/19690022405 — Used for: Navion nominal condition, estimated
  nondimensional/dimensional derivatives, transfer-function/mode factors (Section X, Tables X-A…X-H);
  control-sign definitions (App. A p.A-4). — Verified: image + text layer; three OCR errors found and
  resolved from the image (Iz, Mach, CYδr).
- [SHIVERS-TND5857] J. P. Shivers, M. P. Fink, G. M. Ware, *Full-Scale Wind-Tunnel Investigation of
  the Static Longitudinal and Lateral Characteristics of a Light Single-Engine Low-Wing Airplane*,
  NASA TN D-5857, 1970. https://ntrs.nasa.gov/citations/19700022370 — Used for: tunnel-airplane
  dimensions (pp.2–4). — Verified: text layer read; aircraft identity (Navion) inferred via Suit ref. 9.
- [HEFFLEY-CR2144] R. K. Heffley, W. F. Jewell, *Aircraft Handling Qualities Data*, NASA CR-2144,
  1972. https://ntrs.nasa.gov/citations/19730003312 — Used for: candidate screening only (no Navion
  section found in text layer). — Verified: text search only.
- [RATVASKY-TM105977] T. P. Ratvasky, R. J. Ranaudo, *Icing Effects on Aircraft Stability and Control
  Determined from Flight Data: Preliminary Results*, NASA TM-105977 / AIAA 93-0398, 1993.
  https://ntrs.nasa.gov/citations/19930005642 — Used for: DHC-6 candidate ranking (Table 1 physical
  characteristics). — Verified: text layer of Table 1 only.
- [MATT-GAMMA2025] J. J. Matt, G. V. Altamirano, *System Identification of an Octocopter in Hover
  using Full-Harmonic Orthogonal Multisine Inputs*, NTRS 20250006234 (conference submission draft
  v3), 2025. https://ntrs.nasa.gov/citations/20250006234 — Used for: multirotor reference
  recommendation (Table 1, p.4). — Verified: born-digital text layer, single read.
- [CORRIGAN-TM20240013453] P. E. Corrigan, J. J. Matt, G. D. Asper, *Design and Testing of an
  Octocopter for Aerodynamic and Power Consumption Modeling*, NASA/TM-20240013453.
  https://ntrs.nasa.gov/citations/20240013453 — Used for: GAMMA vehicle description. — Verified: text
  layer pp.9–10.

## Solver sources (accessed 2026-12-10)
- [AVL-3.52] M. Drela, H. Youngren, AVL 3.52 source, https://web.mit.edu/drela/Public/web/avl/
  (avl3.52.tgz sha256 0b588e…849b). — Used for: capability list, licence (GPL-2.0-or-later headers),
  build system and X11 dependency analysis. — Verified: web page + unpacked source (not built).
- [XFOIL-6.99] M. Drela, H. Youngren, XFOIL 6.99 source, https://web.mit.edu/drela/Public/web/xfoil/
  (xfoil6.99.tgz sha256 5c0250…be40). — Used for: as AVL. — Verified: web page + unpacked source.
- [GH-META] GitHub REST API (`gh api repos/<owner>/<repo>`, `/license`, `/releases/latest`,
  `/commits?per_page=1`) and PyPI JSON API (`https://pypi.org/pypi/<name>/json`) for licence,
  release and wheel data of every tool in docs/research/landscape.md. — Verified: raw API responses
  on 2026-12-10; `uv pip compile --python-platform aarch64-apple-darwin --python-version 3.13
  --only-binary :all:` resolved aerosandbox, neuralfoil, jsbsim, control, optvl, openmdao, aviary,
  openaerostruct, gmsh, cadquery, casadi.

## Licensing sources (accessed 2026-12-10)
- [FSF-LICENSE-LIST] Free Software Foundation, *Various Licenses and Comments about Them*,
  https://www.gnu.org/licenses/license-list.html (read via Internet Archive snapshot
  20261209225212). — Used for: NOSA 1.3 (non-free, not GPL-compatible), Apache-2.0/GPLv3, MPL-2.0
  §3.3, GPLv2/GPLv3, LGPLv3, AGPLv3 entries.
- [FSF-GPL-FAQ] Free Software Foundation, *Frequently Asked Questions about the GNU Licenses*,
  https://www.gnu.org/licenses/gpl-faq.html (snapshot 20261209192039). — Used for: #MereAggregation,
  #LGPLStaticVsDynamic, #AGPLGPL, #GPLOutput.
- [ASF-GPL] Apache Software Foundation, *Apache License v2.0 and GPL Compatibility*,
  https://www.apache.org/licenses/GPL-compatibility.html. — Used for: Apache-2.0 → GPLv3 one-way.
- [OSI-NASA13] Open Source Initiative, *NASA Open Source Agreement 1.3*,
  https://opensource.org/license/nasa1-3-php — Used for: OSI-approved status (SPDX NASA-1.3).

## Landscape validation and metadata sources (sub-survey, accessed 2026-12-10)
- [LANDSCAPE-VV] Sources opened by the research sub-survey. Each is used only for the claim stated in
  docs/research/landscape.md (validation table and non-GitHub metadata). — Verified: opened
  2026-12-10. Full text not opened (metadata or abstract only) where the table says "partial".
  Sharpe MIT PhD thesis 2024 (github.com/peterdsharpe/AeroSandbox, tutorial/); arXiv 2503.16323;
  NTRS 20210017397, 20150001263, 20220000003, 20140006172; su2code.github.io/vandv/Flat_Plate;
  su2code.github.io/tutorials/Inviscid_Wedge; Ashton & Skaperdas, J. Aircraft 2019 (ora.ox.ac.uk);
  suave.stanford.edu/publications/2022_SUAVE_V&V.pdf; openmdao.github.io/Aviary/theory_guide/
  comparison_to_flops.html; umich.edu/~mdolaboratory/pdf/{Chauhan2018b,Brelje2018a,Gray2019a}.pdf;
  mdpi.com/2226-4310/6/8/87; mdpi.com/2076-3417/11/8/3385; mdpi.com/2226-4310/11/5/359;
  flow.byu.edu/FLOWUnsteady/theory/validation; fzt.haw-hamburg.de (Budziak 2015);
  flow5.tech/xflr5/docs; seamplex.com/feenox/tests/nafems/le10; calculix.de; dhondt.de;
  gitlab.com/codeaster/src; spdx.org/licenses/Gmsh-exception.html; openfoam.org/release/14;
  openfoam.com/download; flightgear.org/download; sourceforge.net/projects/xflr5;
  tornado.redhammer.se; openvsp.org/download.php; github.com/MIT-LAE/pyna; github.com/RCAIDE/RCAIDE;
  dust.polimi.it; docs.px4.io; ardupilot.org/dev/docs; pdas.com/panair.html;
  software.nasa.gov/software/ARC-14275-1 and ARC-15819-1.
## Software (consulted as source code / package data)
- [ASB-4.2.10] P. D. Sharpe, *AeroSandbox* 4.2.10 (MIT), PyPI wheel as locked in uv.lock.
  — Used for: semantics of `VortexLatticeMethod`, `AeroBuildup`, `LiftingLine`, `OperatingPoint`,
  `ControlSurface`, `Atmosphere` (axes, reference points, deflection sign, wind-axis CY/CD,
  geopotential altitude input) as documented in docs/modules/aero-adapters.md.
  — Verified: read in the installed source; every convention used is pinned by a test in
  tests/test_solvers_asb3d.py (sign mapping, plumbing vs ASB output keys at 1e-12). Two upstream
  behaviours (AeroBuildup induced drag acting at the reference; mirrored-half sweep under
  sideslip) were found in the source and characterised by exact tests, not fixed.
- [NF-0.3.3] P. Sharpe, *NeuralFoil* 0.3.3 (MIT), PyPI wheel: package README/METADATA,
  `main.py`, `nn_weights_and_biases/scaled_input_distribution.npz`.
  — Used for: inputs/outputs, `analysis_confidence`, training-input distribution (Re domain
  ±2σ of input 21) in `aeroforge.solvers.aero.neuralfoil`.
  — Verified: domain constant recomputed from the shipped npz in
  tests/test_solvers_neuralfoil.py.
- [SH2025] P. Sharpe, R. J. Hansman, *NeuralFoil: An Airfoil Aerodynamics Analysis Tool Using
  Physics-Informed Machine Learning*, arXiv:2503.16323, 2025. — Cited by [NF-0.3.3] as the
  method description. — Verified: **not read**; only the citation from the package metadata is
  used. Statements about the method in AeroForge docs come from [NF-0.3.3] itself.

## Analytic results used as verification oracles (T05)
Thin-airfoil theory, Prandtl–Glauert, Prandtl lifting line for the elliptic wing and Helmbold's
formula are standard textbook results; they are stated with derivations in
docs/modules/aero-adapters.md, but **no specific textbook edition was consulted in this task** —
to be attached to a verified reference by the research worker. Helmbold's formula is used only
as an approximate band (its accuracy is not verified). The US 1976 effective Earth radius
r0 = 6 356 766 m (`R0_US1976`, geometric ↔ geopotential altitude) should be cross-checked
against the atmosphere module/reference of T03.

## Analyses sources (T08, accessed 2026-12-10)
- [HEPPERLE-2012] M. Hepperle, *Electric Flight – Potential and Limitations*, NATO
  STO-MP-AVT-209, paper 9, 2012. https://elib.dlr.de/78726/1/MP-AVT-209-09.pdf
  — Used for: battery-electric range and endurance, eqs. (1)–(8), p. 9-14
  (`analyses/propulsion/electric.py`). — Verified: equations read in the PDF; the implementation
  matches eq. 8 against independent mission integration (validation/reports/analyses.md §1).
- [SUAVE] SUAVE, `trunk/SUAVE/Components/Energy/Converters/Internal_Combustion_Engine.py`
  (LGPL-2.1), https://github.com/suavecode/SUAVE (master branch).
  — Used for: the Gagg–Ferrar lapse `P = P_SL(σ − 0.117)/0.883`, cited there as "S. Gudmundsson,
  2014 - eq. 7-16". — Verified: read in source; it is identical to [RCAIDE].
- [RCAIDE] RCAIDE (LEADS), `RCAIDE/Library/Methods/Powertrain/Converters/Engine/compute_power_from_throttle.py`
  (AGPL-3.0), https://github.com/leadsgroup/RCAIDE_LEADS (master branch).
  — Used for: the second independent transcription of the Gagg–Ferrar lapse. — Verified: read in
  source. Only the published correlation is used; no code was copied.
- [GUDMUNDSSON-2014] S. Gudmundsson, *General Aviation Aircraft Design: Applied Methods and
  Procedures*, Butterworth-Heinemann, 2014, eq. 7-16. — Cited by [SUAVE]/[RCAIDE] as the origin of
  the Gagg–Ferrar lapse. — Verified: **not read**. The correlation's data range is therefore
  unverified.
- [ASB-4.2.10] (see Software above) is also used by the analyses for:
  `library/weights/raymer_general_aviation_weights.py` (Raymer GA component weights, transcribed);
  `library/field_lengths.py` `field_length_analysis_torenbeek` (airborne segments and landing roll,
  transcribed); `library/propulsion_propeller.py` `propeller_shaft_power_from_thrust` (oracle and
  the default loss factor 0.8); `Atmosphere(method="isa")` (oracle for the ISA stand-in);
  `Atmosphere.dynamic_viscosity` (Sutherland constants β = 1.458e-6 kg/(m·s·K^½), S = 110.4 K,
  read in the source, used by `_atmosphere.dynamic_viscosity` for Reynolds-number domain checks,
  and its oracle). — Verified: oracle tests against each function (validation/reports/analyses.md §4, §6, §7).
  Note: AeroSandbox defines slug = 14.59390 kg, so its psf and psi are about 2e-7 low; the tests
  account for this.
- [RAYMER-2012] D. P. Raymer, *Aircraft Design: A Conceptual Approach*, 5th ed., AIAA, 2012,
  §15.3.3. — Cited by [ASB-4.2.10] for the GA weights. — Verified: **not read**. The equations come
  only from AeroSandbox, and their statistical scatter is not available (outputs are
  "unquantified"). Exception: the vertical-tail exponent comes from [RAYMER-VT-PUBLIC].
- [RAYMER-VT-PUBLIC] Public reproductions of Raymer eq. 15.48 (GA vertical-tail weight):
  (a) CODE Lab, *Aircraft Design* online text, "Weights" page,
  https://computationaldesignlab.github.io/aircraft-design/weight_and_balance/weight.html
  (accessed 2026-12-10). Its Python code has `Svt**0.873` and the page attributes its tail
  weights to "Raymer equation 15.47 and 15.48". — Verified: read by the implementer.
  (b) A CEST-2018 conference paper hosted at books.aijr.org, found by the analyses verifier
  (validation/reports/analyses-verification.md, D1), with S_vt^0.873. — Verified: the
  implementer's fetch was refused (HTTP 403); only a search-result excerpt showing 0.873 was
  seen. — Used for: `S_vt^0.873` in `mass_ga.vertical_tail` instead of AeroSandbox's 0.876.
- [LEISHMAN-2006] J. G. Leishman, *Principles of Helicopter Aerodynamics*, 2nd ed., Cambridge
  University Press, 2006, ch. 2 (momentum theory, hover and axial flight) and ch. 3 (blade-element analysis).
  — Cited for: the momentum-theory climb relations and the figure-of-merit definition behind
  `rotorcraft.momentum.axial_climb_power`. — Verified: **not read** in these tasks. The function's
  derivation is self-contained algebra from FM = P_ideal/P (hover) and the stated
  constant-profile-power assumption.
- [TORENBEEK-1976] E. Torenbeek, *Synthesis of Subsonic Airplane Design*, Delft University Press,
  1976, §5.4.5–5.4.6. — Cited by [ASB-4.2.10] for field lengths. — Verified: **not read**.
- [JSBSIM-AEROMATIC] JSBSim aeromatic++, `utils/aeromatic++/Aircraft.cpp` and the class files
  (e.g. `AeroLightGA.cpp`) (LGPL-2.1-or-later), https://github.com/JSBSim-Team/jsbsim (master
  branch). — Used for: radius-of-gyration inertia constants, "use Roskam's formulae"
  (`analyses/mass_properties.py`). — Verified: read in source. The original Roskam tables were not
  read. Against Navion flight data the method overpredicts Ixx by 44–66 %
  (validation/reports/analyses.md §8).
- [US1976] *U.S. Standard Atmosphere, 1976*, NOAA-S/T 76-1562. — Used for: the layer structure and
  constants of the 0–32 km stand-in (`analyses/_atmosphere.py`). — Verified: the document was
  **not opened in this task**. Values are checked against AeroSandbox's ISA to 1e-10 relative and
  against the defining sea-level and tropopause values. To be cross-checked against the T03
  atmosphere reference.
- Navion values ([SUIT-TND6643], [TEPER-CR96008]) are used only through
  data/reference/navion/source-data.json. The analyses do not use the aileron sign.
