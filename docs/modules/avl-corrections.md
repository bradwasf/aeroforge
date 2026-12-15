# Low-speed AVL corrections

These options are **experimental**. The standard fixed-wing template keeps the original
AVL settings. The [Navion example](../../examples/navion_slice.py) sets the four corrections
on both AVL nodes so that the stability sweep, trim, derivatives and subsequent simulation
use the same assumptions. Run it with `--baseline` for an unmodified template.
The [original comparison](../../validation/reports/avl-corrections.md) covers the
four corrections in isolation. See [lateral stability](navion-lateral.md) for
the additional settings in the current example and the
[latest comparison](../../validation/reports/navion-lateral.md).

## Two ways to use section lift data

`smooth_naca_claf(t)` returns the smooth-section slope ratio
`f = a₀/(2π)`, where a₀ is per radian. Linear interpolation follows the solid curve
in [NACA Report 824, Fig. 38(a)](https://ntrs.nasa.gov/citations/19930090976).

| Thickness / chord | .06 | .09 | .12 | .15 | .18 | .21 | .24 |
|---|---|---|---|---|---|---|---|
| Approximate slope per degree | .109 | .1085 | .107 | .1055 | .104 | .1025 | .099 |

The plot covers smooth NACA four- and five-digit sections near design lift at Re = 6 million.
The report found little systematic variation with camber up to 4% and Re from 3 to 9 million.
The Navion's substitute 6410 tip exceeds that camber range. Some Neely sections fall below
that Re range. The chart estimates do not resolve Reynolds number, transition or roughness.
The tests use the original geometry, Mach settings and measurement bands.

### Coupled lattice

The Navion example sets `options["claf_by_airfoil"] = "smooth_naca"`. Each translation
reads the current four- or five-digit NACA designation, including after airfoil edits.
A coordinate-only airfoil or thickness outside the chart raises an input error.
Alternatively, pass a mapping from airfoil id to dimensionless factor.
Unspecified sections retain 1. Factors must be strictly between 0 and 1.5 to keep the
collocation point downstream of the vortex and within the panel for uniform spacing.
The adapter interpolates factors linearly at generated section breaks. AVL interpolates
between deck sections with chord weighting. The reconstructed lattice uses the same rule.
CLAF moves each collocation point and changes where AVL samples camber. This can shift
the aerodynamic center and zero-lift angle, including on the Navion. The adapter checks
that collocation points remain inside their panels after serialization. Explicit mappings
remain fixed until the caller edits them. Baseline uncertainty envelopes do not apply.

For a tapered section interval with chord c and factor f, the target is linear in
span fraction t. AVL uses a chord-weighted average. Subtracting the target and
dividing by it gives an absolute relative difference

    t(1 − t) |Δc Δf| / [c(t) f(t)].

With u = t/(1 − t), the denominator after division by t(1 − t) is
c₀f₀/u + c₀f₁ + c₁f₀ + u c₁f₁. Its minimum is (√(c₀f₁) + √(c₁f₀))².
If the resulting maximum relative difference exceeds 1%, the default AVL
lift-slope refinement tolerance, the adapter inserts sections at existing
strip edges. It reports the residual maximum per surface in
`section_interpolation` and warns if too few strips are available.
This check concerns the local section input only.

### Isolated wing, slope only

For an unswept, linearly tapered wing with linear variation of thickness ratio,
`isolated_wing_slope(a, M, taper, t_root, t_tip)` takes the **uncorrected** AVL wing slope
a in rad⁻¹, Mach 0–0.3 and tip/root chord ratio. It returns a separate linear lift-slope
estimate in rad⁻¹. Do not combine it with CLAF.

Derivation for attached flow. Write the incremental incidence per unit lift as the sum
of the section contribution and an induced contribution. Retain AVL's induced contribution.
Assume the incremental local lift coefficient equals the wing increment across the span.
With Prandtl–Glauert factor β = √(1 − M²), the thin-section incidence per unit lift is
β/(2π). Replacing this by β/(2πf) and averaging with area gives

    1/a_new = 1/a + β/(2π) · ∫ c(η) [1/f(t(η)) − 1] dη / ∫ c(η) dη

where η runs from root to tip. Eight-point Gauss–Legendre integration on each smooth
interval splits at the chart knots. This approximation changes only the slope about zero
lift. The baseline zero crossing and moment relation versus lift are inherited. It does
not solve a new loading distribution or predict controls, drag or stall. Its use here is
exploratory, following the observed CLAF changes on these same wings.

## Sealed plain flaps

`options["sealed_plain_flaps"] = True` scales each signed AVL control gain before solving.
[NACA Report 721](https://ntrs.nasa.gov/citations/19930091799), Fig. 1(b), supplies the
experimental effectiveness τ = −∂α/∂δ at fixed section normal force. For flap fraction r,
the hinge at x/c = 1 − r corresponds to θ = acos(2r − 1) under x/c = (1 − cos θ)/2.
Thin-airfoil theory weights an incidence change by (1 − cos θ)/π. Integrating over the
deflected part gives τ_ideal = (π − θ + sin θ)/π. Use the ratio τ/τ_ideal because AVL
already models ideal flap response. The sign and mirror parity stay unchanged.

The `"section_force"` option in the original Navion comparison transfers the
measured section response to deflection directly. R721 Eq. (1) gives
∂cₙ/∂δ = a₇₂₁ τ at fixed incidence. Its NACA 0009 tests give a₇₂₁ = 0.095/degree
(p. 6). Apply the extra ratio a₇₂₁ / (2π f̄) with both slopes converted to rad⁻¹.
This assumes AVL's ideal response scales with section lift slope. It preserves
the R824 incidence response and uses the same rule on every channel. AVL solves
for induced incidence. No second aspect-ratio correction is applied.

For constant flap fraction the control-area mean f̄ is ∫cf ds / ∫c ds over its
span in the structural yz plane. On a linear interval of length L the numerator
is L [c₁(2f₁ + f₂) + c₂(f₁ + 2f₂)] / 6 and the denominator is L(c₁ + c₂) / 2.
Use physical stations and control boundaries, excluding mesh-only refinements.

The solid curve is read at fractions 0.10–0.80 and interpolated linearly. Application
of NACA 0009 data to other sections and 3-D moments is approximate. The Navion example
assumes sealed plain controls. Use only at small deflections. Hinge outputs are generalized
loads conjugate to the scaled commands and cannot size an actuator from this model.

### Finite chord lattice

Set `options["sealed_plain_flaps"] = "lattice_section_force"` to normalise the
control's force response on each study deck. A finite lattice does not generally
produce the continuum slope 2π f̄ τ_ideal. In AVL 3.52, `sgutil.f` CSPACER gives the
panel edges eᵢ, bound vortices vᵢ and collocation points pᵢ on a unit chord at
CLAF = f̄. In `amake.f`, the local control input is proportional to the fraction
of the panel aft of the hinge h = 1 − r.

    dᵢ = clip((eᵢ₊₁ − h)/(eᵢ₊₁ − eᵢ), 0, 1)

On an incompressible flat section at unit speed, each infinite bound vortex
induces a downwash of Γⱼ/[2π(pᵢ − vⱼ)]. Thus Aᵢⱼ = 1/(pᵢ − vⱼ), A Γ = 2π d
per radian of deflection. The lift slope is 2∑Γⱼ by Kutta–Joukowski. To avoid a
dense solve, choose weights such that Aᵀ w = 1. The rational function

    ∑ᵢ wᵢ/(pᵢ − z) = 1 − ∏ⱼ (z − vⱼ)/(z − pⱼ)

takes value one at every vⱼ. Matching the residues at pᵢ gives

    wᵢ = (pᵢ − vᵢ) ∏ⱼ≠ᵢ (pᵢ − vⱼ)/(pᵢ − pⱼ)
    a_δ = 4π ∑ᵢ wᵢ dᵢ
    gain magnitude = a₇₂₁ τ / a_δ

The gain is dimensionless. The sign, mirror parity and hinge stay unchanged.
The representative section uses one area-mean f̄ per control. Spanwise loading,
sweep, camber, finite-core effects and compressibility remain in AVL's solution.
This approximation does not transfer a measured hinge moment or yaw derivative.
Keep the lattice study enabled to check residual sensitivity. For a controlled
surface the adapter rejects a grid if a collocation point lies within its own
bound-vortex core. AVL 3.52 uses 0.0001 times the strip width on a component
even when the inter-component core is disabled (`aic.f`, VVOR and VORVELC).

See the [independent numerical checks](../../validation/reports/avl-lattice-flap.md).

## Isolated fuselage pitching moment

`options["slender_body_pitch"] = True` requires one closed fuselage with elliptical stations.
With linearly lofted width w and height h, integrate πwh/4 exactly per interval of length Δx

    V_i = π Δx (2 w₁h₁ + w₁h₂ + w₂h₁ + 2 w₂h₂) / 24.

For total volume V and length L, form the equal-volume spheroid of diameter
D = √(6V/(πL)). Interpolate k₂ − k₁ linearly in L/D on the finite rows 1–9.97 of
[Munk, NACA Report 184](https://ntrs.nasa.gov/citations/19930091249), p. 20. Eq. (19)
gives the body-axis pure couple about y, positive nose-up, after division by q̄ S c̄

    B = (k₂ − k₁) V / (S c̄)
    ΔCm = B sin(2α),     ΔCm_α = 2 B cos(2α).

This term applies to each lattice level. The adapter recomputes the neutral point with
the combined slope and retains AVL's original Xnp separately. The sweep exposes
`body_cm_alpha` at α = 0 in rad⁻¹. The straight-axis approximation omits changes in
station center height, interference, crossflow, side force, yaw, rate effects and slipstream.
The volume and length alone cannot represent the full Navion fuselage. Use near zero
sideslip and small incidence. The moment correction is external to the AVL deck.

## Connected tails and force sensitivity

The AVL manual's COMPONENT section describes grouping joined tail surfaces to
avoid finite-core attenuation of their mutual downwash. By default the adapter
checks whether a whole end chord lies on another surface. With `join_partial_tails`
the adapter also recognizes a horizontal tail at constant z and a vertical tail
at constant y whose end chords share an exact y,z and overlap over positive
length in x. Point contact, gaps, skewed edges and internal intersections do not
qualify for this additional rule. The Navion's two root chords overlap only partly.

AVL 3.52 defaults to excluding forces on the portions of the trailing vortex legs
on the lifting surface. `trailing_leg_forces = True` sends OPER → O → T once per
solver process, including each study lattice. It changes forces and moments and
can reverse the spiral verdict. Use the example's `--trailing-leg-forces` option
to isolate that effect and `--lattice-only` for the earlier corrections with
the AVL 3.52 default. The current example enables trailing-leg forces on both
AVL nodes and combines them with the lateral buildup on the derivatives node.

## Trim and reporting

The example enables `refine_trim` on the derivatives node. Starting at zero
incidence and elevator, solve the Jacobian system for increments in radians

    [ CL_α  CL_δe ] [ Δα  ]   [ W/(q̄S) − CL ]
    [ Cm_α  Cm_δe ] [ Δδe ] = [ −Cm          ].

Re-evaluate the adapter and correct up to four times after the initial step.
The final solve must have absolute residuals ≤ 1e−8 in both coefficients.
This checks equilibrium on the chosen mesh. It gives no physical error bound.
The dynamic node still trims the six-degree-of-freedom model separately.

The main score uses the original bands. The supplementary score drops only
the allowance for differences between Teper and Suit on derivatives. The two
papers describe different flight conditions. The displayed Cm_δe follows
M_δe I_y / (q̄ S c̄), using Table X-D and the 184 ft² area. Aileron signs
are reversed from Teper and per-side deflection is assumed. The trim angle
assumes the same datum. Teper does not uniquely establish either assumption.
