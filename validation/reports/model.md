# Validation report: `aeroforge.model` (units and derived geometry)

Implementer's report (T04). Not yet independently reviewed. All values copied from test runs
on 2026-12-10 (`uv run pytest tests/test_units.py tests/test_geometry_derived.py`).

| Check | Reference | Tolerance (set before running) | Result |
|---|---|---|---|
| 18 conversion factors vs `aeroforge-core/src/units.rs` | Rust source evaluated in the test (same IEEE expressions) | bit-exact (`==`) | pass, all equal |
| `lbf*s^2/ft` compound parse = slug | definition slug = lbf·s²/ft | bit-exact | pass |
| String vs object quantity input (hypothesis, all units) | identity | exact | pass |
| Trapezoid S, c̄, ȳ_MAC, x_LE,MAC, AR (hypothesis: sweep, taper 0.05–1.5, z offset) | closed forms derived in test docstring | rel 1e-12 (round-off) | pass |
| Panel-split invariance (hypothesis) | exactness of linear-loft integrals | rel 1e-12 | pass |
| Dihedral-rotation invariance of b, S, c̄ (hypothesis, 0–1.4 rad) | y–z arc-length definition | rel 1e-12 | pass |
| Elliptic planform area, n = 50/100/200 sections | S = π c0 b / 4; leading truncation error −π²/(24 n²) (derivation in test) | −1/n² ≤ ΔS/S < 0 | ΔS/S = −1.644853e-04 / −4.112284e-05 / −1.028081e-05 (predicted −1.644934e-04 / −4.112335e-05 / −1.028084e-05) |
| Elliptic MAC, n = 50/100/200 | c̄ = 8 c0 / (3π) | \|Δc̄/c̄\| ≤ 1/n² | −8.224806e-05 / −2.056176e-05 / −5.140424e-06 |
| Area error ratio n = 100 → 200 | second order ⇒ 4 | 3.6–4.4 | 3.99996 |
| Body volume: elliptic frustum (hypothesis, centre shift), cone, cylinder, box, superellipse n=2 | closed forms in test docstrings | rel 1e-12 | pass |

Limitations: derived quantities are verified for the piecewise-linear loft only; they are
geometric definitions, not aerodynamic reference values chosen by any particular solver.
