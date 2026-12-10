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
