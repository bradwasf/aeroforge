# Sea-level linearization

The [central difference](../../docs/modules/dynamics.md) uses the US 1976
sea-level pressure scale height in the vertical position column. The
relative step and the decade step study are unchanged.

The [analytic regression](../../crates/aeroforge-dynamics/tests/linear.rs)
uses the academic GA fixture in level trim at 50 m/s and zero altitude with
acceleration derivatives removed. At fixed attitude and airspeed the vertical
aerodynamic acceleration scales with density. Hydrostatic balance and the
tropospheric temperature gradient give

    ∂ẇ/∂pD = −g₀ cos θ (g₀ M₀/R* + L₀)/T₀.

The relative tolerance of 2 × 10⁻⁹ allows accumulated error in evaluating
the atmosphere, summing forces and trimming above the O(ε²ᐟ³) differencing
scale. This limit was fixed before running either case.

| Method | ∂ẇ/∂pD (s⁻²) | Relative error |
|---|---:|---:|
| Analytic | −9.407304434238 × 10⁻⁴ | — |
| 1 m scale | −9.407300751558 × 10⁻⁴ | 3.915 × 10⁻⁷ |
| Pressure scale height | −9.407304435549 × 10⁻⁴ | 1.394 × 10⁻¹⁰ |

Reproduce with
`cargo test -p aeroforge-dynamics --test linear sea_level_altitude_column -- --nocapture`.
The case tests a smooth layer. It does not establish differentiability
across model breakpoints.
