# Slow modes in the continuous Riccati solver

The [CAREX and DAREX verifier](../../tests/verify_control_est_control.py)
uses the closed-form solutions in the Abels and Benner SLICOT working
notes 1999-14 and 1999-16. Its limit for both P and the feedback gain K
is max(10⁻¹², 100 × 2⁻⁵³ × the tabulated condition bound). For CAREX 2.4
at ε = 10⁻⁷, the tabulated bound is 3800 and the limit is 4.219 × 10⁻¹¹.
The [reference file](../reference/control_est/riccati_closed_forms.json)
is unchanged. The solution is now checked as an ordinary regression.

On macOS arm64 on 2026-12-15 the [additional correction](../../docs/modules/control.md#riccati-accuracy-lqr-lqi-are_residual)
accepted a half step. The full step reduced the exact residual but increased
the binary64 residual reported by the API.

| Quantity | Schur solve | Accepted result |
|---|---:|---:|
| Relative error of P | 5.41113 × 10⁻¹¹ | 2.70763 × 10⁻¹¹ |
| Relative error of K | 5.41113 × 10⁻¹¹ | 2.70763 × 10⁻¹¹ |
| Scaled binary64 residual | 8.37196 × 10⁻¹⁷ | 2.90860 × 10⁻¹⁷ |
| Frobenius norm of the exact residual | 2.51495 × 10⁻¹⁵ | 1.66927 × 10⁻¹⁵ |

B and R are identity matrices and N is zero, so K = P. The closed-loop
poles were −2.00000010 and −1.41529662 × 10⁻⁷ s⁻¹. The original case and
seven one-ulp perturbations all passed the verifier's separate factor-of-two
forward error check. Results depend on the LAPACK build.

The [analytic tests](../../tests/test_care_polish.py) also require exact
rational equality for a two-input cross term and agreement to two ulps
with the scalar square-root Newton formula for a slow diagonal mode.
All 166 tests in the following run passed. SciPy warned about the
ill-conditioned solve on DAREX 2.3 at δ = 10⁶. The discrete path is unchanged.

```sh
uv run --no-sync pytest -q -s -o addopts="" tests/test_care_polish.py tests/verify_control_est_control.py tests/verify_control_recheck_riccati.py tests/test_control_fixes.py tests/verify_control_lqr.py
```
