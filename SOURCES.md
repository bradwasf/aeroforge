# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified: values are the published defining parameters (Table 3.1) and normal-gravity constants (Table 3.4).
  — Verified (T03, aeroforge-atmos): read a copy of TR8350.2 3rd ed. incl. Amendment 1 (3 Jan 2000)
  obtained from gis-lab.info/docs/nima-tr8350.2-wgs84fin.pdf (mirror; not an NGA URL). Checked Table 3.1
  (a, 1/f, ω, GM), Table 3.3 (e² = 6.69437999014e-3), Table 3.4 (γe, γp, k, m = 0.00344978650684), and the
  equations used by `aeroforge_atmos::gravity`: eq. 4-1 (Somigliana) and eq. 4-3 (second-order height
  expansion), p. 4-1/4-2. The values in `aeroforge_core::constants` match the document.
- [US76] NOAA, NASA, USAF, *U.S. Standard Atmosphere, 1976*, NASA-TM-X-74335 (NOAA-S/T 76-1562),
  1976. https://ntrs.nasa.gov/citations/19770009539 (scanned PDF, no usable text layer).
  — Used for: `aeroforge_atmos::isa` and `gravity::inverse_square`. Defining constants (Table 2:
  R*, g0, P0, r0, T0, β, γ; S = 110.4 K from §1.3.11, printed as "110 K" in Table 2B), M0 (§1.2.4),
  layer table (Table 4), M/M0 for 80–86 km (Table 8, p. 9), eqs. 17–19, 22, 23, 33a, 33b, 42, 50,
  51, 52, and the §1.2.4 note that the main tables omit M/M0 for 80–86 km.
  — Verified: equations and constants read from page images of Part 1 (pp. 2–3, 8–12, 15, 18–19).
  Main-table values were transcribed from Part 4 Tables I, II and III (geometric-altitude pages
  pp. 51–68, 77–91, 99–115) and Table 8 into `validation/reference/us1976_table.csv`, with page
  references; 163 comparisons (all within 1 printed ulp) are in `validation/reports/atmosphere.md`. Found one discrepancy in the
  source: Table 8 H at Z = 81.5 km (80468.2 printed vs 80468.32 from eq. 18).
  — Verified (re-check of atmos fixes, verify/atmos-fixes): §1.3.11 (p. 19) read from the page image:
  eq. 51 "fails for conditions of very high and very low temperatures"; no numeric range is given.
  Fig. 25 (p. 25), the range of systematic variability of temperature, read as a graph: the 1 % cold
  extreme is about 123 K near 80 km. Used for the ISA+ΔT temperature-bound recommendation.
- [MIL-F-8785C] Department of Defense, *Military Specification: Flying Qualities of Piloted
  Airplanes*, MIL-F-8785C, 5 November 1980 (distribution unlimited). Copy from everyspec.com
  (MIL-F-8785C.028392.pdf, scanned).
  — Used for: `aeroforge_atmos::turbulence` (Dryden spectra §3.7.1.2; p, q, r spectra and the
  correlations in §3.7.5; scale length 1750 ft in §3.7.2.1; low-altitude σw = 0.1 u20 in §3.7.3.4,
  with Fig. 10 for Lu = Lv = h/(0.177 + 0.000823h)^1.2 and Lw = h, and Fig. 11 for
  σu/σw = σv/σw = (0.177 + 0.000823h)^−0.4, 10–1000 ft) and `wind::LogWind::mil_f_8785c`
  (§3.7.3.2, z0 = 0.15 ft for Category C and 2.0 ft otherwise).
  — Verified: read from page images (pp. 45–60). Not used: the Fig. 7 exceedance curves and the
  Fig. 9 wind probabilities (graphs only), the von Kármán form, discrete gusts, and carrier
  airwake. MIL-HDBK-1797 was NOT consulted (no official full-text copy found).
  — Verified (research worker, 2026-12-10): copy of the 3rd ed. dated 4 July 1997 incl. Amendment 1
  (3 Jan 2000), Internet Archive snapshot of
  http://earth-info.nga.mil/GandG/publications/tr8350.2/wgs84fin.pdf (sha256 df2004…3309; NGA site
  reset connections). a, 1/f, GM, ω match Table 3.1 (p.3-5); γe, γp, k match Table 3.4 (p.3-7);
  derived b, e² match Table 3.3 to 4.5e-5 m and 1.3e-15. No value discrepancy. Note: edition date is
  1997 (3rd ed.) + 2000 amendment, not "3rd ed., 2000".
- [NIST-SP811] A. Thompson, B. N. Taylor, *Guide for the Use of the International System of Units*,
  NIST SP 811, 2008. — Used for: exact conversion factors in `aeroforge_core::units`.
- [NBS-C564] J. Hilsenrath et al., *Tables of Thermal Properties of Gases*, NBS Circular 564, 1955.
  https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular564.pdf
  — Used for: the sourced lower temperature bound recommended for ISA+ΔT (re-check of atmos fixes,
  defect R1 test `delta_t_below_sourced_minimum_is_rejected`).
  — Verified (re-check of atmos fixes): text layer read. Table 1-B (printed p. 10) gives air viscosity
  as A·T^{3/2}/(T + B) with A = 145.8 and B = 110.4, i.e. US76's β and S. Table 2-8 tabulates
  100–1900 K. Printed p. 18: "the reliability of the viscosities can be assessed as being within
  2 percent".
- [NACA-R1135] Ames Research Staff, *Equations, Tables, and Charts for Compressible Flow*, NACA
  Report 1135, 1953. https://ntrs.nasa.gov/citations/19930091059
  — Used for: the γ(T) deviation from 1.40 behind the recommended ISA+ΔT upper bound (re-check of atmos fixes).
  — Verified (re-check of atmos fixes): table "Variation of ratio of specific heats with
  temperature" (printed p. 627), read from the page image. γ = 1.400, 1.399, 1.396, 1.392, 1.387 and
  1.381 at 500, 600, 700, 800, 900 and 1000 °R (thermally perfect air, Θ = 5500 °R).
- [NASA-TND6945] E. J. Hopkins, *Charts for Predicting Turbulent Skin Friction from the Van Driest
  Method (II)*, NASA TN D-6945, October 1972. https://ntrs.nasa.gov/citations/19730001588
  — Used for: the low-temperature limit of Sutherland's law (re-check of atmos fixes).
  — Verified (re-check of atmos fixes): text layer, PDF p. 8: the Keyes formula "should give more
  accurate values than the Sutherland formula at low temperatures … At temperatures above about
  111° K (200° R), these two formulas give values of viscosity that agree within 3 percent."
- [NIST-WEBBOOK-N2O2] NIST Chemistry WebBook, SRD 69, phase-change data for nitrogen
  (https://webbook.nist.gov/cgi/cbook.cgi?ID=C7727379&Mask=4) and oxygen
  (https://webbook.nist.gov/cgi/cbook.cgi?ID=C7782447&Mask=4), accessed 2026-12-10.
  — Used for: the condensation argument for the ISA+ΔT lower bound (re-check of atmos fixes).
  — Verified (the verifier's fetch sub-agent read the pages): N2 Tboil 77.34 K and Ttriple 63.14 K;
  O2 Tboil 90.2 K and Ttriple 54.33 K.

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md).

## Independent software oracles
- [AMBIANCE] A. Dettmann, *ambiance* 1.3.1 (PyPI, Apache-2.0), ICAO Standard Atmosphere 1993.
  — Used for: oracle cross-check of `aeroforge_atmos::isa` to 80 km
  (`validation/scripts/verify_atmos_ambiance.py`, run with `uv run --no-project --with ambiance==1.3.1`;
  not a project dependency).
  — Verified (independent review, verify/atmos): constants read from its source (`_CONST`): R = 287.05287,
  M0 = 28.964420e-3, R* = 8314.32e-3, r = 6356766, beta_s = 1.458e-6, S = 110.4, hard-coded 6-digit ICAO
  base pressures. These differ from US76 and explain the ≈1e-5 agreement envelope
  (validation/reports/atmosphere-verification.md §1.5).
- [MPMATH] F. Johansson et al., *mpmath* 1.3.0 (PyPI, BSD-3-Clause), arbitrary-precision arithmetic.
  — Used for: the high-precision oracle of the Dryden re-check
  (`validation/scripts/recheck_dryden_oracle.py`, run with `uv run --no-project --with mpmath==1.3.0`;
  not a project dependency). It computes expm, the Lyapunov solve and quadrature.
  — Verified: every reference is computed at 150 and 200 digits and must agree to 1e-30. Qd is
  computed by two identities (P − ΦPΦᵀ and the block exponential) and σ by two quadrature routes.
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

## Airfoil workspace design (T22, accessed 2026-12-10)
Sources consulted for `docs/design/airfoil-workspace.md`. NACA-R460, NACA-R537 and NACA-R824 are
registered on feat/geometry, and LADSON-TM4074 and JACOBS-SHERMAN-R586 on feat/benchmarks. The
design cites them under those keys and they are not repeated here. NTRS reports were downloaded as
full-text PDFs (records marked `GOV_PUBLIC_USE_PERMITTED`) and read from rendered page images
because the OCR text is poor.

### Airfoil geometry
- [NASA-TM4741] Ladson, Brooks, Hill, Sproles, *Computer Program To Obtain Ordinates for NACA
  Airfoils*, NASA TM-4741 (L-17509), Dec 1996. NTRS 19970008124,
  https://ntrs.nasa.gov/citations/19970008124. — Used for: family definitions, 16-series ≡
  4-digit-modified (I = 4, m = 0.5), 6-series procedure (pp. 4–6) and a-series mean-line equation
  (p. 8). — Verified: all 27 pages read. Errata found: p. 8 prints log₂ where the natural log is
  correct; the a = 1 mean line is misprinted; the reflexed 5-digit k₂/k₁ formula is misprinted.
  Each was checked against R537, R824 tables or the program listings.
- [NASA-TMX3069] Ladson, Brooks, *Development of a Computer Program To Obtain Ordinates for NACA
  6- and 6A-Series Airfoils*, NASA TM X-3069 (L-9558), Sept 1974. NTRS 19740025318. — Used for:
  6/6A conformal-mapping algorithm, ψ/ε data, and the stated accuracy (5×10⁻⁵ c; 3.5×10⁻⁴ c near
  the LE for 6A). — Verified: listing appendix from printed p. 11 spot-read (pp. 16–18, 40).
- [NASA-TMX3284] Ladson, Brooks, *Development of a Computer Program To Obtain Ordinates for NACA
  4-Digit, 4-Digit Modified, 5-Digit, and 16-Series Airfoils*, NASA TM X-3284 (L-10375), Nov 1975.
  NTRS 19760003945. — Used for: closed forms of the 4-digit-modified constants (listing lines
  A790–A910), the 6A a = 0.8 (modified) mean line (A3270–A3420), and the reflexed-camber
  denominator (A2360). — Verified: listing PDF pp. 18–26 read; constants checked numerically. The
  report text on p. 9 drops the cube that the code keeps.
- [NACA-R492] Stack, von Doenhoff, *Tests of 16 Related Airfoils at High Speed*, NACA Report 492
  (NTRS record date 1935). NTRS 19930091566. — Used for: 4-digit-modified equations 1–2, LE-index table, d₁(m)
  table. — Verified: printed pp. 341–342 read.
- [NACA-R411] Theodorsen, *Theory of Wing Sections of Arbitrary Shape*, NACA Report 411 (NTRS
  record date 1933). NTRS 19930091485. — Used for: conformal-mapping basis (eqs. I–IV). — Verified: printed
  pp. 230–231 read.
- [NACA-R452] Theodorsen, Garrick, *General Potential Theory of Arbitrary Wing Sections*, NACA
  Report 452 (NTRS record date 1934). NTRS 19930091527. — Used for: eqs. 13–14 (ε–ψ conjugate integrals). —
  Verified: printed pp. 8–9 and the errata page read.
- [NACA-R903] L. K. Loftin Jr., *Theoretical and Experimental Data for a Number of NACA
  6A-Series Airfoil Sections*, NACA Report 903, 1948. NTRS 19930091970. — Used for: confirming that the report gives tables only for the modified mean
  line. — Verified: tables located; equations come from [NASA-TMX3284].
- [PDAS-NACA456] R. Carmichael, *naca456* (Public Domain Aeronautical Software, 2001; AIAA
  2001-5235), https://www.pdas.com/naca456.html. — Used for: proposed project-local test oracle
  (D-031). — Verified: zip listing and readme read as text, not built. Readme: "All of the source
  code is public domain and open source". pdas.com/legal.html: individual programs are
  "specifically NOT copyrighted and are public domain".
- [KULFAN-2008] B. M. Kulfan, *Universal Parametric Geometry Representation Method*, J. Aircraft
  45(1):142–158, 2008, doi:10.2514/1.29958. Author's posted copy via
  https://www.brendakulfan.com/research. — Used for: CST eqs. 1, 4–9. — Verified: read. The paper
  is © Boeing/AIAA, so it is cited and linked, not redistributed. Eq. 2 typesets ξ_T for ζ_T.
- [KULFAN-2006] B. M. Kulfan, J. E. Bussoletti, *"Fundamental" Parametric Geometry
  Representations for Aircraft Component Shapes*, AIAA 2006-6948. Author's posted copy via
  https://www.brendakulfan.com/research. — Used for: background citation only. — Verified: title
  checked only.
- [GREY-CONSTANTINE-2017] Z. J. Grey, P. G. Constantine, *Active Subspaces of Airfoil Shape
  Parameterizations*, arXiv:1702.02909. — Used for: PARSEC form (eq. 8, Table 1, App. A), as a
  secondary source because Sobieczky 1999 (doi:10.1007/978-3-322-89952-1_4) is paywalled and was
  not read. — Verified: read.
- [SAMAREH-1999] J. A. Samareh, *A Survey of Shape Parameterization Techniques*,
  CEAS/AIAA/ICASE/NASA Langley Int. Forum on Aeroelasticity and Structural Dynamics, June 1999.
  NTRS 19990050940. — Used for: B-spline/NURBS forms (eqs. 5–6, p. 337). — Verified: read.
- [LI-PADULA-2003] W. Li, S. Padula, *Robust Airfoil Optimization in High Resolution Design
  Space*, 5th WCSMO, 2003. NTRS 20030066156. — Used for: applied B-spline example. — Verified:
  read.
- [UIUC-ADS] M. Selig, UIUC Applied Aerodynamics Group, *UIUC Airfoil Data Site* and *Coordinates
  Database*, https://m-selig.ae.illinois.edu/ads.html, …/ads/coord_database.html,
  …/ads_faq.html. — Used for: Selig/Lednicer formats; licence verdict (no licence found for the
  coordinates). — Verified: pages read as text. Zip listing only (1 673 `.dat` entries); no file
  was used as data.
- [UIUC-LSAT] UIUC Low-Speed Airfoil Tests data terms, https://m-selig.ae.illinois.edu/pd.html and
  https://m-selig.ae.illinois.edu/pd/pub/lsat/GPL.TXT. — Used for: licence verdict (GPL v2 text
  plus credit and manifest conditions, no "or later"). — Verified: read.

### Solvers, meshers and validation
- [XFOIL-DOC] M. Drela, H. Youngren, `xfoil_doc.txt` (6.9 User Primer) and `version_notes.txt`,
  https://web.mit.edu/drela/Public/web/xfoil/. Source files from [XFOIL-6.99]: `src/xfoil.f`
  (COMSET, CPCALC, GETPAN), `src/xoper.f` (DUMP, VPAR), `src/xmdes.f`, `src/xgeom.f`. — Used for:
  polar types, DUMP columns, failure messages, Kármán–Tsien and Cp*, Tu–Ncrit, paneling
  parameters. — Verified: read as text from the hash-verified tarball. Behaviour cross-checked by
  probes (design App. A.2).
- [MSES-3.05] M. Drela, *A User's Guide to MSES 3.05*, July 2007,
  https://web.mit.edu/drela/Public/web/mses/mses.pdf. — Used for: capability comparison and licence
  status ("licensed for commercial use by the MIT Technology Licensing Office"). — Verified: read.
- [XFLR5-GUIDE] A. Deperrois, *XFLR5 v6.02 Guidelines* (copy hosted by a third party:
  https://amslaurea.unibo.it/id/eprint/29062/3/ALLEGATO_1-TESI-GIACOMO-_PIERINI-Guidelines_XFLR5.pdf),
  http://www.flow5.tech/xflr5/xflr5.html, https://flow5.tech/xflr5/ReleaseNotes.htm,
  https://github.com/techwinder/flow5. — Used for: capability comparison; project status (closed
  2026-06-30, succeeded by flow5); licence. — Verified: read. The guide copy is not from the author.
- [NF-PAPER] P. Sharpe, R. J. Hansman, *NeuralFoil: An Airfoil Aerodynamics Analysis Tool Using
  Physics-Informed Machine Learning*, arXiv:2503.16323v1, 20 Mar 2025, with
  the README and `training/training_data/generate_xfoil_data.py` at
  https://github.com/peterdsharpe/NeuralFoil. — Used for: training domain, `analysis_confidence`
  semantics, accuracy table. — Verified: read. Complements [NF-0.3.3] (feat/adapters-aero).
- [SU2-8.6.0] SU2 v8.6.0 source, https://github.com/su2code/SU2 (`LICENSE.md`, `meson.build`,
  `meson_options.txt`, `preconfigure.py`, `SU2_CFD/src/SU2_CFD.cpp`), TestCases repository commit
  4d2b372 (`rans/naca0012/n0012_*.su2`), Tutorials (Langtry–Menter transitional airfoil). — Used
  for: capabilities, licence (LGPL-2.1-or-later), build and run probes. — Verified: built and run
  project-locally (design App. A.4). Grid hashes are recorded there.
- [CONSTRUCT2D-2.1.4] D. Prosser, *Construct2D* 2.1.4,
  https://sourceforge.net/projects/construct2d/. — Used for: grid-generation capability, licence
  (GPL-3.0-or-later headers). — Verified: source zip (sha256 9926dd6c…3159) built from `src/`, one
  grid generated (design App. A.4).
- [TMR] NASA Turbulence Modeling Resource, now at https://tmbwg.github.io/turbmodels/
  (`naca0012_val.html`, `naca0012numerics_val.html`); repository
  https://github.com/TMBWG/turbmodels (CC0-1.0); relocation notice
  https://www.nasa.gov/nasa-turbulence-modeling-resource/. — Used for: NACA 0012 SA reference values
  (CFL3D, FUN3D), code-to-code agreement statement, grid family, licence. — Verified: pages read.
  The old turbmodels.larc.nasa.gov host failed TLS on 2026-12-10.
- [MCGHEE-TM4062] McGhee, Walker, Millard, *Experimental Results for the Eppler 387 Airfoil at Low
  Reynolds Numbers in the Langley Low-Turbulence Pressure Tunnel*, NASA TM-4062, 1988. NTRS
  19890001471. — Used for: candidate low-Re validation set. — Verified: NTRS record (copyright
  field) only. Tables not yet read.
- [SOMERS-TP1861] D. M. Somers, *Design and Experimental Results for a Natural-Laminar-Flow
  Airfoil for General Aviation Applications*, NASA TP-1861, 1981. NTRS 19810015487. — Used for:
  candidate NLF validation set. — Verified: NTRS record only.
- [NTRS-TERMS] NASA STI, *Disclaimers*, https://sti.nasa.gov/disclaimers/, and the NTRS citation API
  (`https://ntrs.nasa.gov/api/citations/<id>`). — Used for: copyright status of NASA/NACA reports.
  — Verified: read; per-record `copyright` fields checked for the records cited in the design.

### Survey and licence evidence (capability inventory, §3.4 of the design)
- [AIRFOILTOOLS] Airfoil Tools, http://airfoiltools.com/ (footer: "No content or images on this
  web site should be reproduced without permission"). — Used for: capability comparison and
  licence verdict (not usable as a data source).
- [JAVAFOIL] M. Hepperle, JavaFoil, https://www.mh-aerotools.de/airfoils/javafoil.htm and
  …/jf_about.htm. — Used for: capability comparison. No software licence found.
- [MFOIL] K. Fidkowski, mfoil, https://websites.umich.edu/~kfid/codes.html (Wayback capture
  2025-03-18: "distributed under the open-source MIT license"). — Used for: F2′ cross-check
  candidate and licence.
- [XOPTFOIL2] jxjo (GitHub author), Xoptfoil2, https://github.com/jxjo/Xoptfoil2 (MIT `LICENSE`; bundled
  XFOIL-derived files GPL-3.0-or-later); montagdude/Xoptfoil (GPL-3.0). — Used for: optimiser
  survey.
- [QBLADE-LIC] QBlade licence page, https://qblade.org/qblade-license-information/. — Used for:
  licence verdict (CE: non-commercial).
- [OPENFOAM-LIC] https://openfoam.org/licence/,
  https://github.com/OpenFOAM/OpenFOAM-dev/blob/master/COPYING,
  https://www.openfoam.com/documentation/licencing. — Used for: licence (GPL-3.0-or-later).
- [GMSH-LIC] https://gmsh.info/ and https://gmsh.info/LICENSE.txt (read via Wayback captures
  2026-12-09 and 2026-07-12). — Used for: licence (GPL-2.0-or-later with linking exception).
- [OPT-LIBS-LIC] `LICENSE` files read through the GitHub API on 2026-12-10: mdolab/pyhyp
  (Apache-2.0), mdolab/pyoptsparse (LGPL-3.0), OpenMDAO/OpenMDAO (Apache-2.0),
  the-dual-space/pymoo (Apache-2.0), CMA-ES/pycma (BSD-3-Clause), facebookresearch/nevergrad (MIT),
  stevengj/nlopt (LGPL-2.1-or-later by default; MIT without luksan), scipy/scipy (BSD-3-Clause),
  scikit-optimize/scikit-optimize (BSD-3-Clause), meta-pytorch/botorch (MIT), mdolab/dafoam
  (GPL-3.0). — Used for: design §3.4.
- [NLR-DISCLAIMER] National Laboratory of the Rockies (formerly NREL) disclaimer,
  https://www.nlr.gov/disclaimer, and OSTI record 437668 (Somers, S809, NREL/SR-440-6918). — Used
  for: S809 data-terms question (design §3.2).
- [CDPA-163] UK Copyright, Designs and Patents Act 1988 s.163,
  https://www.legislation.gov.uk/ukpga/1988/48/section/163. — Used for: Crown-copyright duration
  question for R&M 3726 (unresolved).

## Project-local CFD builds (T22-05, accessed 2026-12-10)
- [SU2-8.6.0-SRC] SU2 v8.6.0 release source, https://github.com/su2code/SU2/archive/refs/tags/v8.6.0.tar.gz
  (sha256 75c06a95…45c1; `git get-tar-commit-id` 7048fd3 = tag object target per the GitHub API).
  — Used for: `scripts/build_su2.sh`; licence scan of every compiled file (licenses/policy.toml
  `su2`); `meson.build`/`meson_options.txt` (options, METIS/ParMETIS block, TecIO);
  `Common/src/geometry/CPhysicalGeometry.cpp` (`HAVE_PARMETIS` guards; `SetColorGrid_Parallel`
  is the only place point colours change, the basis of patches/su2/mpi/0002) and the mesh
  readers (`numberOfLocalPoints = pointPartitioner.GetSizeOnRank(rank)`: linear block load);
  `.github/workflows/release-management.yml` (upstream cross-builds win64-omp/win64-mpi with
  MinGW cross files; macos64 with `-Dcpu-arch=`). — Verified: read in the extracted tarball;
  built and run (validation/reports/airfoil-cfd-builds.md).
- [SU2-SUBMODULES] SU2 v8.6.0 submodule gitlinks and licence files at those commits via the
  GitHub contents API (CoDiPack, MeDiPack, OpDiLib, MEL, FADO, meson, ninja, Mutation++, CoolProp,
  Cantera, MLPCpp) and the Eigen archive from gitlab.com at d71c30c. — Used for: licence records.
  — Verified: LICENSE/COPYING files read; Eigen and MEL file headers read in the archives.
- [SU2-WIN-DOC] SU2 documentation "Build SU2 on Windows" (`_docs_v7/Build-SU2-Windows.md`,
  su2code.github.io repository commit 67d0f94): MinGW-w64 + Microsoft MPI build route. — Used for:
  the documented Windows route. — Verified: page source read.
- [PARMETIS-LIC] KarypisLab/ParMETIS `LICENSE` (GitHub, main branch) and KarypisLab/METIS
  `LICENSE` (master). — Used for: ParMETIS non-commercial/evaluation-only terms (excluded under
  D-011); METIS Apache-2.0. — Verified: files read 2026-12-10.
- [OPENMPI-5.0.11] Open MPI 5.0.11, https://download.open-mpi.org/release/open-mpi/v5.0/openmpi-5.0.11.tar.bz2;
  checksums from https://www.open-mpi.org/software/ompi/v5.0/ (SHA256 e668a3c4…8003). — Used
  for: project-local MPI of the SU2 MPI variant; `LICENSE`, `3rd-party/` licences. — Verified:
  hash matched the published value; built from source.
- [CONSTRUCT2D-2.1.4-SF] SourceForge file listing for Construct2D (published SHA-256 of
  Construct2D_2.1.4.zip 9926dd6c…3159), https://sourceforge.net/projects/construct2d/files/. —
  Used for: the pinned hash. — Verified: equals the hash of the downloaded zip and of the T22
  probe's copy.
- [TMR-GRID-113] TMBWG/turbmodels commit 20a39f5, `NACA0012_grids/n0012_113-33.p2dfmt` and
  `.nmf` (CC0-1.0). — Used for: the SU2 smoke case (validation/reference/tmr/). — Verified:
  converted grid is point-for-point identical to SU2 TestCases `n0012_113-33.su2` used by the
  probe (max coordinate difference 0.0, 3 704 points, 3 584 cells).
- [TMR-SA-VAL-897] TMR SA validation page for the 2-D NACA 0012
  (https://tmbwg.github.io/turbmodels/naca0012_val_sa.html) and the CFL3D data file
  `n0012clcd_cfl3d_sa.dat`. At M 0.15, Re 6×10⁶, α 10° on the 897×257 grid: CFL3D cl 1.0909146672,
  cd 0.012310544747; FUN3D cl 1.0983, cd 0.01242; seven SA codes agree within "1 % lift, 4 %
  drag". — Used for: the external SU2 comparison (validation/reports/airfoil-cfd-builds.md §3.5;
  verification report B4a), and for the finding that TMR tabulates no SA result on 113×33. —
  Verified: by the independent verifier (airfoil-cfd-verification.md B4/A8); values copied from
  that report.
- [SU2-TESTCASES-897] SU2 TestCases commit 4d2b372, `rans/naca0012/n0012_897-257.su2` (sha256
  2588fe11…337e, the design's record). — Used for: the 897×257 force-converged run (report
  §3.5). — Verified: hash of the copy used equals the record.
- [HDF5-LBNL-1.12.1] HDFGroup/hdf5 `COPYING_LBNL_HDF5` at tag hdf5-1_12_1 (lightweight tag ->
  commit 820695a78e3a277daea1bdcbb8ad54b8ee6650a5), via raw.githubusercontent.com at that commit,
  sha256 d4137959…15d9. — Used for: the LBNL licence text that SU2's bundled HDF5 1.12.1 COPYING
  refers to but does not contain (verification D12). — Verified: `git ls-remote`; downloaded by
  tag and by commit with identical hashes; text read (BSD-3-Clause-LBNL terms).
- [GCC-LIBQUADMATH-LIC] gcc-mirror/gcc `libquadmath/COPYING.LIB` at the releases/gcc-16.2.0
  commit 78d4ac73dd391005b895a6148cd9831e28e1208b (identical at releases/gcc-13.3.0, b71f1de),
  sha256 32434afc…2f2b. — Used for: the LGPL-2.1 text shipped with Construct2D binaries that
  statically link libquadmath (verification D8). — Verified: `git ls-remote` for both tags; both
  files hashed.
- [GCC-RUNTIME-EXCEPTION] gcc-mirror/gcc `COPYING.RUNTIME` (GCC Runtime Library Exception 3.1)
  at the releases/gcc-16.2.0 commit 78d4ac73dd391005b895a6148cd9831e28e1208b, sha256
  9d6b43ce…0f74. The file at releases/gcc-13.3.0 has the same hash. — Used for: the exception
  text installed with the Linux SU2 builds that bundle libstdc++/libgcc_s/libgomp (D-045). —
  Verified: both files downloaded and hashed (2026-12-10).
- [CONSTRUCT2D-SRC-DEFAULTS] Construct2D 2.1.4 sources in the pinned zip: `src/menu.f90`
  defaults (radi 15, ypls 0.9, recd 1e6, cfrc 0.5, nsrf 250, jmax 100); `src/surface_util.f90`
  `wall_distance`; `src/hyperbolic_surface_grid.f90` (`lenscale = 1.2`); `doc/user_manual.pdf`
  (RADI: "for the hyperbolic grid generator, the location of the outer boundary can only be
  approximately specified"). — Used for: the Construct2D smoke-test references (verification
  D10). — Verified: read in the extracted archive (manual text extracted with pypdf).
- [UBUNTU-SNAPSHOT] snapshot.ubuntu.com, checked 2026-12-10: `ubuntu/20261201T000000Z/dists/
  noble/InRelease` HTTP 200; `ubuntu-ports/…` HTTP 401. — Used for: the reason the arm64 apt
  toolchain cannot be snapshot-pinned (verification D13). — Verified: HTTP status codes.
