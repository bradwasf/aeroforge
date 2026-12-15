# Wing yaw due to roll

**Experimental.** Set `roll_yaw` on `aero.derivatives` together with
[the lateral buildup](navion-lateral.md) to replace the isolated wing's
yaw response to a roll rate. The calculation uses a third AVL solution
at the same Mach, incidence, reference geometry and CG, with both tails
removed. It requires no Fortran installation. The general template leaves
this option off.

## Derivation

[The implementation](../../python/aeroforge/analyses/nodes/_roll_yaw.py)
uses the small-sweep, ideal-polar limit of SUBRYW from [DIGITAL-DATCOM]
in [the registry](../../SOURCES.md). All angles are in radians, and
dimensions are in metres. Let S and b be the aircraft's reference area
and span. For one straight tapered wing with projected span B, root and
tip chords cᵣ and cₜ, define

    Sw = (cᵣ + cₜ) B/2
    A  = B²/Sw
    λ  = cₜ / [cᵣ + (cₜ − cᵣ) D/B]
    β  = √(1 − M²)

D is the fuselage width at the root quarter chord, linearly interpolated
between body stations. The source uses exposed taper λ and total aspect
ratio A. Let T(λ,A) be the increment in Cn_p per radian of tip-minus-root
geometric twist θ. We interpolate Fig. 7.1.2.3-12 bilinearly and multiply
the tabulated per-degree increments by 180/π.

For lift and drag coefficients on Sw, define F = CL tan(α − α₀), where
α₀ is zero-lift incidence. The source multiplies the lift-dependent
term by K and adds (K − 1) Cl_p tan(α − α₀), with

    K = [F′ − CD′] / [F′ − (CL²/(πA))′].

Primes denote incidence derivatives. The assumption of a constant drag
offset plus induced drag CL²/(πA) gives K = 1, including the continuous
limit at zero lift. This removes sensitivity to sampled polar derivatives
and the need for a wing zero-lift fit. It neglects any lift dependence
of profile drag and any change in span efficiency.

Setting quarter-chord sweep to zero in SUBRYW gives
CNPCLO = −A/[6(A + 4)]. The compressibility factor is
β(A + 4)/(βA + 4), hence CNPCLM = −βA/[6(βA + 4)].
For isolated wing lift Lw and dynamic pressure q, the result on aircraft
references in stability axes is

    Cn_p,wing = (B/b)² [CNPCLM Lw/(q S) + T(λ,A) θ Sw/S].

One span ratio accounts for the moment normalization and the other for
the independent variable p b/(2V). The full-aircraft result is

    Cn_p = Cn_p,AVL full − Cn_p,AVL isolated + Cn_p,wing.

Only this stability-axis derivative changes. The inverse rotation to
body axes mixes roll and yaw for **both** the applied rate and moment.
The difference between the full and isolated lattices preserves AVL's
tail and interaction response, including wing wake at the fin. No
aileron derivative, reference flight measurement or comparison band
enters the wing roll-rate model.

## Limits

Use only within the low-speed conventional geometry range of the
[lateral buildup](navion-lateral.md). The calculation requires Mach ≤ 0.3,
absolute quarter-chord sweep ≤ 5°, 0 < D/B ≤ 0.30, 2.02 ≤ A ≤ 12 and
0 ≤ λ ≤ 1. Outside the chart range the calculation fails. The 5° limit
is a guard on the approximation. [Component checks](../../validation/reports/roll-yaw.md)
cover one nearly unswept wing. Accuracy at the guard is unknown.
Separation, propeller interaction, unsteady wakes and off-design changes
in viscous drag are outside this calculation.
