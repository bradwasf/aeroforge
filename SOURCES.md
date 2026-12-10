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
  ±90°) and an independent grid evaluation are checked in tests/test_control_lti.py.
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
  (method 'best') found to return spurious crossovers on one discrete loop (documented).
