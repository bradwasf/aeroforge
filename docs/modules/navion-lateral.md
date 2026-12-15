# Navion lateral stability

**Experimental.** The [Navion example](../../examples/navion_slice.py)
enables `lateral_buildup` on `aero.derivatives` and `trailing_leg_forces` in
AVL. The general fixed-wing template leaves both off. The calculation runs
locally with the standard AVL installation. Digital DATCOM is needed only to
regenerate the independent component check. This page describes the
`--previous` configuration. The current example additionally applies
[wing yaw due to roll](roll-yaw.md) and [measured aileron yaw](yaw-transfer.md)
after this calculation.

The original lattice omits the fuselage in sideslip. A closed slender body
alone would give a destabilizing yawing couple without the fuselage-induced
change in fin effectiveness. The [implementation](../../python/aeroforge/analyses/nodes/_lateral.py)
combines wing-body and tail contributions from [DIGITAL-DATCOM] in
[SOURCES.md](../../SOURCES.md) with two AVL solutions. There is no dependency
on the measured derivatives, modal factors or acceptance bands.

## Coordinates and combination

Use SI lengths, angles in radians and coefficients referenced to aircraft
area S and span b. In stability axes, define a column as (CY, Cl, Cn) for
one unit of β, p̂ or r̂, where rates are scaled by b/(2V). At the trimmed
incidence and elevator, solve the complete lattice and repeat without the
fin. Denote these matrices by F and B. Both use the same CG, reference
dimensions and flight condition. The second solve retains the horizontal
tail, including its response to the wing wake.

If x and z are the fin quarter-MAC offsets aft and up from the CG, let
l = (x cos α + z sin α)/b and h = (z cos α − x sin α)/b.
The fin side force gives a moment by the cross product with its arm.
Local yaw adds −r x′/V to sideslip at an aft distance x′. With
v = CYβ,v (1, h, −l), the three columns are

    Mβ = (CYβ,wb, B[Cl,β] + ΔClβ,wb, Cnβ,wb) + v
    Mp = Fp
    Mr = Br − 2l v.

This replaces the fin contribution once. The complete solution supplies
controls and roll rate because their asymmetric wing wake varies over the
fin. Treating that wake as a uniform change in β would omit this interaction.
The yaw-rate approximation uses the same sidewash as steady sideslip.
Both fin moments use rotated arms, whereas SUBLAT uses an unrotated arm
in static yaw. The longitudinal derivatives stay with the full aircraft.

For each AVL body-axis Jacobian J the stability form is R J Rᵀ with

    R = [1  0      0    ]
        [0  cos α  sin α]
        [0 −sin α  cos α].

Transform back by Rᵀ M R before passing the derivatives to the dynamics
model. This also rotates the inputs. For example, preserving the stability
roll column need not preserve a pure body-axis roll perturbation.

## Wing and fuselage

Use the nose centre as the vertical datum. Integrate station widths and
depths along the fuselage by trapezoids to obtain plan area P and side
area A. Let L be fuselage length, D its width at the wing root quarter
chord and H its maximum depth. The wing has geometric area Sw, span bw,
aspect ratio AR and dihedral Γ. Let d be the downward offset of the root
quarter chord including incidence. Compute the corresponding offset de
at the exposed root at y = D/2 using the straight leading edge, local
chord, root incidence and dihedral. With k = 180/π and Γd in degrees,

    CYβ,wb = −[(1 + 0.49 · 2de/D) Kp P + k · 0.0001 Γd Sw] / S
    Cnβ,wb = −Kn [1 + ln(ReL/10⁶)/4.86] A L/(S b)
    ΔClβ,wb = √AR [2.4 d D/bw² − k · 0.0005 Γd (D/bw)²] Sw bw/(S b).

Kp is the BA-1 table at maximum width squared divided by P. Kn is the
per-radian result from Fig. 5.2.3.1-8, with inputs L²/A, CG fraction from
the nose, square root of the quarter/three-quarter length depth ratio and
H divided by maximum width. Use linear interpolation on each axis. This
linearizes the first BA-1 interval. The dihedral force uses wing-area
normalization before conversion to S, making physical force invariant to
the reference. The incremental roll uses STB(13) and STB(14), omitting
sweep-dependent interference. AVL retains the lifting-surface roll response.

## Vertical tail

Extend the fin's leading and trailing edges to the nose-height datum for
total span bv and area Sv. For a trapezoid with root and tip chords a and t,
MAC = 2(a² + at + t²)/(3(a + t)) at span fraction (a + 2t)/(3(a + t)).
Fig. 5.3.1.1-22 gives factors A₁, B₁, C₁ and K. Use the fin taper and
total span divided by twice the buried height for A₁ and K, horizontal-tail
stagger and exposed quarter-MAC height for B₁, and Sh/Sv for C₁.
The horizontal-tail quarter-MAC x offset from the fin leading edge at the
tailplane is normalized by the exposed fin root chord.

    Ae = A₁ bv²/Sv [1 + C₁(B₁ − 1)]
    σ = 0.724 + 3.06 (Sv/Sw)/(1 + cos Λw,¼) + 0.4 d/H + 0.009 AR
    f = smooth_naca_claf(t/c at exposed fin root)/√(1 − M²)
    av = 2π Ae / [2 + √(4 + (Ae/f)² (1 + tan² Λv,½/(1 − M²)))]
    CYβ,v = −K av σ Sv/S.

Λw,¼ and Λv,½ denote wing quarter-chord and fin half-chord sweep. The
[section slope](avl-corrections.md) uses Report 824 in place of DATCOM's
single-section model. K = 0.75 over the implemented span-ratio range.
As in the source's endpoint mode, hold factors at the nearest chart
endpoint for taper, stagger and tail-area ratio. The Navion uses the
0.6 taper, 0.5 stagger and 2.0 area-ratio endpoints. These limits reduce
sensitivity to further changes in those inputs.

## Applicability and evidence

Only use near low-speed attached trim on a conventional, low-wing aircraft
with one centred fuselage and three straight tapers. The implementation
requires 0 < Mach ≤ 0.3, |α| and |wing quarter-chord sweep| ≤ 5°, nonnegative
dihedral, a low tailplane attached to a single upright fin, an untwisted
symmetric NACA 0006–0024 fin, and the supported body and fin chart ranges.
These are conservative implementation limits. No extrapolation to unusual
layouts or separated flow has been verified. Propeller slipstream, fuselage
flow around deflected controls, fin offset and unsteady wakes are absent.
The method is a partial approximation to Digital DATCOM.

The node reports convergence only if both requested studies pass. The flag
does not measure empirical error. The [comparison](../../validation/reports/navion-lateral.md)
separates numerical sensitivity, component verification and physical evidence.
