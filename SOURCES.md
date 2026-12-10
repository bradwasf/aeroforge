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

## Experimental benchmark sources (T17 benchmarks worker, accessed 2026-12-10)
Licence evidence for every entry: NTRS API `copyright.determinationType = GOV_PUBLIC_USE_PERMITTED`,
`distribution = PUBLIC` (US Government work). PDFs were retrieved from the NTRS API and are not
committed; their SHA-256 is recorded in each case file under `validation/benchmarks/cases/`.
- [LADSON-TM4074] C. L. Ladson, *Effects of Independent Variation of Mach and Reynolds Numbers on
  the Low-Speed Aerodynamic Characteristics of the NACA 0012 Airfoil Section*, NASA TM-4074, 1988.
  https://ntrs.nasa.gov/citations/19880019495 — Used for: tabulated c_d, c_l, c_m, l/d vs α,
  Tables I (M 0.15, free transition, 6 Reynolds numbers) and IX (M 0.15, No. 80 grit at 0.05c).
  — Verified: every cell read from page images, cross-checked against tesseract OCR and the printed
  l/d column; 30 % blind second read (validation/reports/benchmarks.md).
- [JACOBS-SHERMAN-R586] E. N. Jacobs, A. Sherman, *Airfoil Section Characteristics as Affected by
  Variations of the Reynolds Number*, NACA Report 586, 1937. https://ntrs.nasa.gov/citations/19930091662
  — Used for: Table I (printed p.39) section characteristics of NACA 0012, 2412, 23012, 4412 at
  effective Reynolds numbers 0.11-8.45 million; method text pp.2, 4, 20. — Verified: page images,
  30 % blind second read.
- [JACOBS-WARD-PINKERTON-R460] E. N. Jacobs, K. E. Ward, R. M. Pinkerton, *The Characteristics of 78
  Related Airfoil Sections from Tests in the Variable-Density Wind Tunnel*, NACA Report 460, 1933.
  https://ntrs.nasa.gov/citations/19930091108 (NTRS 19930091108; PDF sha256 ed7f7a0c…7d41, 61 pages,
  recorded in full as `related_sources` of the four `jacobs1937.*.vdt` cases). Licence: US Government
  work; NTRS API copyright.determinationType GOV_PUBLIC_USE_PERMITTED, distribution PUBLIC,
  containsThirdPartyMaterial false (checked 2026-12-10). It is the reference 2 to which Report 586
  p.4 refers the accuracy of its highest-Reynolds-number data. — Used for: the PRECISION section
  only: accidental-error limits α ±0.15°, C_m,c/4 ±0.003 (printed p.45, PDF p.47) and
  support-interference limits α ±0.05°, C_m,c/4 ±0.001 (printed p.46, PDF p.48), summed linearly
  into the `stated` uncertainties of the scored Report 586 α_L0 (±0.20°) and c_m,ac (±0.004).
  — Verified: read from 200–250 dpi page renders and the text layer by the re-checker, the
  orchestrator and the implementer (benchmarks-verification.md, re-check R4c and the implementer
  resolution). No other values used.
- [ABBOTT-R824] I. H. Abbott, A. E. von Doenhoff, L. S. Stivers, *Summary of Airfoil Data*, NACA
  Report 824, 1945. https://ntrs.nasa.gov/citations/19930090976 — Consulted: its tables are Table I
  (thickness forms/mean lines) and Table II (maximum lift of 3-D models, 19-ft pressure tunnel); the
  section characteristics are presented only as plots, which were NOT digitised. No values used.
- [LOFTIN-SMITH-TN1945] L. K. Loftin, H. A. Smith, *Aerodynamic Characteristics of 15 NACA Airfoil
  Sections at Seven Reynolds Numbers from 0.7 x 10^6 to 9.0 x 10^6*, NACA TN 1945, 1949.
  https://ntrs.nasa.gov/citations/19930082618 — Consulted: tables are ordinates only; aerodynamic
  data are plots. No values used.
- [NEELY-TN1270] R. H. Neely, T. V. Bollech, G. C. Westrick, R. R. Graham, *Experimental and Calculated
  Characteristics of Several NACA 44-Series Wings with Aspect Ratios of 8, 10, and 12 and Taper Ratios
  of 2.5 and 3.5*, NACA TN 1270, 1947. https://ntrs.nasa.gov/citations/19930081871 — Used for: Table I
  (wing geometry) and the experimental columns of Table II (smooth leading edge) for 7 wings; Fig. 1
  (planform, twist reference, tips); methods text pp.4-5. — Verified: page images; 30 % blind second
  read. Twist distribution and spanwise thickness variation are not stated in the report.
