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

- [WOODMAN2007] O. J. Woodman, *An introduction to inertial navigation*, University of Cambridge
  Computer Laboratory Technical Report UCAM-CL-TR-696, 2007.
  https://www.cl.cam.ac.uk/techreports/UCAM-CL-TR-696.pdf
  — Used for: white-noise density ↔ ARW relation and units (estimation sensor models), Allan
  variance definition and the −½ slope / τ = 1 s reading (estimation consistency tools).
  — Verified (text extracted from the PDF): §3.2.2 eqs. 2–6 (σ_θ(t) = σ√(δt·t), ARW = σ_θ(1),
  units °/√h); §3.2.3 bias random walk; §5.1 eq. 19 (AVAR(t) = 1/(2(n−1)) Σ(a_{i+1} − a_i)²),
  eq. 20, "white noise appears … as a slope with gradient −0.5 … reading its value at t = 1".
- [RILEY2008] W. J. Riley, *Handbook of Frequency Stability Analysis*, NIST Special Publication
  1065, 2008. https://tf.nist.gov/general/pdf/2220.pdf
  — Used for: background on Allan-variance confidence intervals (χ² with equivalent degrees of
  freedom). The tolerance used in the estimation tests is derived independently in
  docs/modules/estimation.md §4. — Verified: §5.3.1 (simple ±σ/√N interval), §5.3.2 eqs. 44–45.

## Papers
- [SOLA2017] J. Solà, *Quaternion kinematics for the error-state Kalman filter*, arXiv:1711.02508,
  2017. https://arxiv.org/abs/1711.02508
  — Used for: 15-state error-state formulation of the GNSS/INS filter (`aeroforge.estimation.ins`).
  — Verified (text extracted from the PDF): Hamilton, scalar-first, local-to-global quaternion
  (§3.1.4, eqs. 151, 154); Exp of a rotation vector (eq. 101); Table 3 compositions
  (q_t = q ⊗ δq, δq = e^{δθ/2}); IMU model eqs. 231–232 and footnote 23 (Earth rate usually
  neglected); error-state kinematics eq. 238a–f; random-impulse covariances eqs. 262–265;
  injection eq. 283; reset eqs. 284–288 (G = blockdiag(I, I − [½δθ̂]×, I)).
- [WAN2000] E. A. Wan, R. van der Merwe, *The Unscented Kalman Filter for Nonlinear Estimation*,
  Proc. IEEE Adaptive Systems for Signal Processing, Communications and Control Symposium
  (AS-SPCC), 2000. Copy read: https://groups.seas.harvard.edu/courses/cs281/papers/unscented.pdf
  — Used for: scaled sigma-point parameterisation of the UKF and its default α, β, κ.
  — Verified: §3 prose — α "determines the spread … usually set to a small positive value
  (e.g., 1e-3)", κ "secondary scaling parameter which is usually set to 0", β "used to
  incorporate prior knowledge of the distribution … (for Gaussian distributions, [β] is optimal)".
  Eq. 15 (weights and λ) is an embedded image in this copy and could not be machine-read; the
  implemented weights are instead verified analytically (moment matching; β = 2 exact for x²
  under a Gaussian prior) in tests/test_estimation_filters.py.
- [HIGHAMMARY2019] N. J. Higham, T. Mary, *A New Approach to Probabilistic Rounding Error
  Analysis*, SIAM J. Sci. Comput. 41(5):A2815–A2835, 2019. Copy read (accessed 2026-12-10):
  https://eprints.maths.manchester.ac.uk/2731/1/paper.pdf (MIMS EPrint)
  — Used for: the floating-point model and the deterministic rounding bounds behind
  `congruence_bound`, `noise_cov_rtol` and the bounded discretisations
  (`aeroforge.estimation._linalg`, `discretize`).
  — Verified (text extracted from the PDF): eq. (1.1) γ_n = nu/(1 − nu); model (1.2)
  fl(a op b) = (a op b)(1 + δ), |δ| ≤ u; Lemma 2.2 (deterministic: ∏(1 + δᵢ)^{±1} = 1 + θ_n,
  |θ_n| ≤ γ_n, attributed to Higham 2002 Lem. 3.1); eq. (3.5) (a computed inner product is
  Σ aᵢbᵢ(1 + ψᵢ), each 1 + ψᵢ a product of at most n such factors, for any order of
  evaluation); the remark after Theorem 3.4 that the matrix-product bounds hold for every loop
  ordering, "as for standard error analysis [Higham 2002, sec. 3.5]". The deterministic
  matrix-product bound |C − Ĉ| ≤ γ_n|A||B| follows from (3.5) and Lemma 2.2; Higham 2002 itself
  (the cited textbook) was not consulted.
- [ARULAMPALAM2002] M. S. Arulampalam, S. Maskell, N. Gordon, T. Clapp, *A Tutorial on Particle
  Filters for Online Nonlinear/Non-Gaussian Bayesian Tracking*, IEEE Trans. Signal Processing
  50(2):174–188, 2002. Copy read (accessed 2026-12-10):
  https://www.csd.uoc.gr/~hy475/resources/particleFilterTutorial.pdf
  — Used for: the univariate nonstationary growth model (UNGM) benchmark of the UKF α study
  (`validation/scripts/ukf_alpha_study3.py`).
  — Verified (page image of §VI, p. 183): eqs. (79)–(83), x_k = x_{k−1}/2 + 25x_{k−1}/(1 +
  x²_{k−1}) + 8cos(1.2k) + v_{k−1}, z_k = x_k²/20 + n_k, "Q_{k−1} = 10 and R_k = 1"; the
  exemplar run spans k = 0…100 (Figs. 1–2); Table I RMSE values are averages over 100 Monte Carlo
  runs; the text says the model "has been analyzed before in many publications [5], [17], [25]"
  (Carlin et al.; Gordon, Salmond & Smith 1993; Kitagawa 1996, not consulted) and that the EKF
  fails on its bimodal posterior (§VI-A). The initial-state prior is not stated in the paper.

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
