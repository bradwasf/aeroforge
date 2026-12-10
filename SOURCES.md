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
- [ASTROM-MURRAY2021] K. J. Åström, R. M. Murray, *Feedback Systems: An Introduction for Scientists
  and Engineers*, 2nd ed., Princeton University Press, 2021. — Used for: attribution of the PID
  anti-windup structures (back-calculation, conditional integration) in `aeroforge.control.pid`.
  — Verified: not re-read during this work; no numerical values are taken from it. The PID
  recursion is derived in docs/modules/control.md and checked by hand-computed steps and its
  closed-form transfer function in tests/test_control_pid.py.
- [LJUNG1999] L. Ljung, *System Identification: Theory for the User*, 2nd ed., Prentice Hall, 1999.
  — Used for: ARX/output-error prediction-error formulation, asymptotic covariance and residual
  analysis in `aeroforge.control.sysid`. — Verified: not re-read during this work; method
  attribution only. Estimators and covariances are checked by exact recovery and seeded
  confidence-interval coverage (tests/test_control_sysid.py).

## Papers
- [SEILER2020] P. Seiler, A. Packard, P. Gahinet, "An Introduction to Disk Margins", *IEEE Control
  Systems Magazine* 40(5), 78–95, 2020. — Used for: disk-margin definition (skew σ,
  α = 1/‖S + (σ−1)/2‖∞, balanced-disk gain/phase ranges). — Verified: definition and conversion
  as implemented in python-control 0.10.2 `disk_margins` (source read); the k/s case (α = 2,
  ±90°) and an independent grid evaluation are checked in tests/test_control_lti.py. The
  gain/phase conversion is now AeroForge's own `lti.disk_gain_phase`, checked against the
  closed form for σ = 0 and against a brute-force sampled disk for σ ≠ 0
  (tests/test_control_margins_robust.py).
- [BBK1989] S. Boyd, V. Balakrishnan, P. Kabamba, "A bisection method for computing the H∞ norm
  of a transfer matrix and related problems", *Mathematics of Control, Signals, and Systems*
  2(3), 207–219, 1989, doi:10.1007/BF02551385. — Used for: the connection between the singular
  values of a transfer matrix on the imaginary axis and the imaginary eigenvalues of a related
  Hamiltonian matrix, i.e. `|G(jw)| = γ` as imaginary-axis eigenvalues. In
  `aeroforge.control.frequency` this is the SISO pencil of `1 − G(−s)G(s)/γ²` behind the
  gain-crossover seeds and the level-set test of `hinf_norm`. **Not** used for the phase-crossing
  pencil `G(s) − G(−s)`, which is a direct construction derived in the module docstring.
  — Verified: title, authors, journal, volume, issue, pages, year and DOI against the Crossref
  record and the author's publication page (stanford.edu/~boyd/papers/bisection_hinfty.html,
  whose abstract states that connection) on 2026-12-10; paper body not re-read. The SISO pencil
  form is derived in the module docstring, and its use is checked against the exact rational
  oracle (tests/control_recheck_oracle.py) and analytic loops.
- [BRUINSMA-STEINBUCH1990] N. A. Bruinsma, M. Steinbuch, "A fast algorithm to compute the
  H∞-norm of a transfer function matrix", *Systems & Control Letters* 14(4), 287–293, 1990,
  doi:10.1016/0167-6911(90)90049-Z. — Used for: the idea of the level-set (midpoint) iteration
  in `frequency.hinf_norm` (Ms, Mt, disk margin). The implemented variant differs (it also
  evaluates the level-set frequencies themselves and the interval `[0, ν₁]`, and maps discrete
  systems by the Cayley transform), and **no convergence-rate property of the paper is claimed
  for it**. — Verified: authors, journal, volume, issue, pages, year and DOI against the Crossref
  record on 2026-12-10 (the record has no abstract, so the paper's convergence claims were not
  checked); paper not re-read. The results do not rest on the paper's analysis. For loops of at
  most 20 states (D-041) the iteration is carried out in exact arithmetic (`exact.exact_peak`),
  and `value <= peak <= upper` is proven by that computation itself, not by the paper. Above 20
  states it runs in floating point, and neither bound is proven (results flagged `unverified`).
  Both paths are checked against the exact peaks of the round-3 rational oracle.
- [KLEINMAN1968] D. L. Kleinman, "On an iterative technique for Riccati equation computations",
  *IEEE Trans. Automatic Control* 13(1), 114–115, 1968, doi:10.1109/TAC.1968.1098829. — Used
  for: Newton iteration on the CARE (refinement in `lti.lqr`). — Verified: title, author,
  journal, volume, issue, pages, year and DOI against the Crossref record on 2026-12-10; paper
  not re-read. The Newton step is derived in docs/modules/control.md (Fréchet derivative of the
  Riccati map), and its effect is measured against an exact Newton reference in
  tests/verify_control_recheck_riccati.py.
- [HEWER1971] G. A. Hewer, "An iterative technique for the computation of the steady state gains
  for the discrete optimal regulator", *IEEE Trans. Automatic Control* 16(4), 382–384, 1971,
  doi:10.1109/TAC.1971.1099755. — Used for: Newton iteration on the DARE. — Verified:
  bibliographic data against the Crossref record on 2026-12-10; paper not re-read. Effect
  measured against an exact Newton reference in tests/verify_control_recheck_riccati.py.
- [HIGHAM2002] N. J. Higham, *Accuracy and Stability of Numerical Algorithms*, 2nd ed., SIAM,
  2002, doi:10.1137/1.9780898718027. — Used for: the rounding-error model behind
  `frequency.evaluate_with_error`: backward stability of LU with partial pivoting
  (`(A + ΔA) x̂ = b`, `|ΔA| ≤ γ₃ₙ |L̂||Û|`, Thm 9.4) and first-order componentwise perturbation
  of a linear system (ch. 7), applied to `C (pI − A)⁻¹ B` through an adjoint solve. These are
  standard textbook results. — Verified: bibliographic data against the Crossref record on
  2026-12-10; the theorem number is cited from the implementer's knowledge of the book and was
  not re-read. The model is a first-order estimate, not a bound: the round-3 re-check measured
  actual/estimate ratios up to 26.7 (companion form) and 1.1e14 (all-pass) (R3-D4). Since D-041
  it is used only for loops of more than 20 states, whose results are flagged `unverified`.
  Below that, `evaluate_with_error` returns the actual error against an exact evaluation.
- [BERKOWITZ1984] S. J. Berkowitz, "On computing the determinant in small parallel time using a
  small number of processors", *Information Processing Letters* 18(3), 147–150, 1984,
  doi:10.1016/0020-0190(84)90018-8. — Used for: the division-free characteristic-polynomial
  algorithm in `exact.charpoly` (integer arithmetic). — Verified: title, author, journal, volume,
  issue, pages, year and DOI against the Crossref record on 2026-12-10; paper not re-read (the
  algorithm was implemented from its standard textbook form). Its output is checked against
  NumPy on small integer matrices, where NumPy is exact after rounding
  (tests/test_control_exact_margins.py), and end to end against two independent exact oracles.
- [COLLINS-AKRITAS1976] G. E. Collins, A. G. Akritas, "Polynomial real root isolation using
  Descarte's rule of signs", *Proc. 3rd ACM Symposium on Symbolic and Algebraic Computation
  (SYMSAC '76)*, 272–275, 1976, doi:10.1145/800205.806346. — Used for: real-root isolation by
  Descartes' rule of signs with interval bisection in `exact.isolate_positive`. — Verified:
  title, authors, proceedings, pages, year and DOI against the Crossref record on 2026-12-10;
  paper not re-read. Completeness does not rest on the paper: each interval with one sign
  variation holds exactly one root by Descartes' rule, an interval with none holds no root, and
  the bisection covers `(0, B)` with `B` a Cauchy root bound.
- [YUN1976] D. Y. Y. Yun, "On square-free decomposition algorithms", *Proc. 3rd ACM Symposium
  on Symbolic and Algebraic Computation (SYMSAC '76)*, 26–35, 1976, doi:10.1145/800205.806320.
  — Used for: square-free decomposition (multiplicity parity of crossing roots) in `exact._sqf`.
  — Verified: title, author, proceedings, pages, year and DOI against the Crossref record on
  2026-12-10; paper not re-read; checked on a constructed polynomial with known multiplicities.
- [MAHLER1964] K. Mahler, "An inequality for the discriminant of a polynomial", *Michigan
  Mathematical Journal* 11(3), 257–262, 1964, doi:10.1307/mmj/1028999140. — Used for: the
  root-separation bound that caps bisection loops in `exact._sep_bits` (R4-D3). It is a stopping
  rule only: exhausting the cap triggers the flagged floating-point fallback, never a result.
  — Verified: title, author, journal, volume, issue, pages, year and DOI against the Crossref
  record on 2026-12-10; paper not re-read. The bound is quoted as commonly stated
  (`sep > sqrt(3) d^-(d+2)/2 ||f||_2^-(d-1)` for square-free integer `f`).
- [HURWITZ1895] A. Hurwitz, "Ueber die Bedingungen, unter welchen eine Gleichung nur Wurzeln mit
  negativen reellen Theilen besitzt", *Mathematische Annalen* 46(2), 273–284, 1895,
  doi:10.1007/BF01446812. — Used for: the stability criterion behind the exact Routh-array test
  `exact._hurwitz` (closed-loop stability; discrete loops after the bilinear map). The Routh
  array is the standard equivalent form of Hurwitz's determinant conditions. — Verified: title,
  author, journal, volume, issue, pages, year and DOI against the Crossref record on 2026-12-10;
  paper not re-read. The implementation is checked against NumPy roots on 300 random integer
  polynomials whose roots are far from the boundary (tests/test_control_exact_margins.py).
- [BOX-PIERCE1970] G. E. P. Box, D. A. Pierce, "Distribution of Residual Autocorrelations in
  Autoregressive-Integrated Moving Average Time Series Models", *J. American Statistical
  Association* 65(332), 1509–1526, 1970. — Used for: portmanteau whiteness statistic.
  — Verified: not re-read; attribution only. Test size/power measured over seeded trials.
- [WELCH1967] P. D. Welch, "The use of fast Fourier transform for the estimation of power spectra:
  A method based on time averaging over short, modified periodograms", *IEEE Trans. Audio and
  Electroacoustics* 15(2), 70–73, 1967. — Used for: averaged-periodogram spectra behind the H1
  FRF estimate (implemented by SciPy `welch`/`csd`). — Verified: attribution only; exactness for
  periodic excitation checked in tests/test_control_sysid.py.
- [VANLOAN1978] C. F. Van Loan, "Computing integrals involving the matrix exponential", *IEEE
  Trans. Automatic Control* 23(3), 395–404, 1978. — Used for: block-exponential ZOH reference in
  tests. — Verified: the identity expm([[A,B],[0,0]]t) = [[e^{At}, ∫e^{Aτ}dτ B],[0,I]] is derived
  from the block-triangular ODE; cross-checked against quadrature in tests/test_control_lti.py.

## Software
- [PYCONTROL] python-control 0.10.2 (BSD-3-Clause), https://python-control.org; S. Fuller et al.,
  "The Python Control Systems Library (python-control)", IEEE CDC 2021. — Used for: LTI
  tooling in `aeroforge.control` (D-009). — Verified: functions used and their conventions
  checked by the tests listed in validation/reports/control.md; `stability_margins`
  (method 'best') found to return spurious crossovers on one discrete loop. This is
  KNOWN-FAULTY: the reproducer is in docs/modules/control.md, and AeroForge never uses the
  function for a reported margin.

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
