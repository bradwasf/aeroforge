# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified: values are the published defining parameters (Table 3.1) and normal-gravity
  constants (Table 3.4); to be re-checked against the document by the research worker.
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

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md).
