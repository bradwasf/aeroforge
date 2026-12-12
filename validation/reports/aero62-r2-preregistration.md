# #62 / #39 round 2: pre-registered criteria (written before any measurement of this round)

Branch `fix/avl-xfoil-accuracy`, 2026-12-12. This file is committed **on its own, before** the
study scripts and their results; git order is the record. Nothing below may be changed after
the measurements. A later finding that a criterion was badly posed is reported as such next to
the result; the criterion is not edited.

What the author had already seen when writing this: the results of PR #76 (D12 study
`aero62-d12-convergence.json`, the #39 E1-E3 ratio summaries in `aero62-d9-eval.txt` on the
verifier's two wings, the XFOIL classification in `benchmarks.md` §4.4, the cross-validation
report). Candidates defined below with that knowledge are therefore also judged on a **held-out
set** that nobody has evaluated (section 4).

## 1. D12: AeroSandbox VLM chordwise convergence on cambered wings (#62 item 2)

**Question.** Is the first-order chordwise convergence inherent to AeroSandbox's VLM
discretisation, or a consequence of a choice the adapter makes (the chordwise spacing)?

**Variants** (identical meshing, vortex and collocation points, kernel and forces; only the
items named change):

- V1: AeroSandbox's rule, the current default: cosine chordwise spacing; panel normal from the
  panel diagonals, i.e. the mean camber slope over the panel, applied at the ¾-chord
  collocation point.
- V2: uniform chordwise spacing (`chordwise_spacing_function = np.linspace`, an AeroSandbox
  option), panel-diagonal normal.
- V3: cosine spacing; normal rotated in the section plane so that it is normal to the camber
  slope **at the collocation point** (the rotation angle δ that `_camber_bc_angles` already
  computes; δ ≡ 0 on uncambered sections). This is the boundary condition AVL uses
  (AVL 3.52 `amake.f`: `ANG = AINC(J) - ATAN(SLOPEC(I))`, SLOPEC = camber slope at the control
  point).
- V4: uniform spacing and the V3 normal.

**Wings** (`tests/verify_avl_xfoil_r2_crossval.py::doc`, α 2°, V 30 m/s): W1 the D12 rectangle
(`doc(tail=False, fin=False, taper=False)`, NACA 2412); W2 the tapered wing
(`doc(tail=False, fin=False)`, NACA 2412); W0 the uncambered control (W1 with NACA 0012).
Spanwise resolution 4 (the D12 test) and 16. Chordwise n = 4, 8, 16, 32, 64.
Geometry-representation control (diagnostic only, not a selection input): W1 with NACA 2412
ordinates from AeroSandbox's generator at 2000 points per side, at n = 32, 64, 128, to separate
the camber-polygon error of the default 200-point ordinates from the lattice error at fine n.

**Measures.** CL and Cm. Observed order p(n) = log2(|f(n/2) − f(n)| / |f(n) − f(2n)|) for
n = 8, 16, 32. Richardson limit f∞ from (16, 32, 64) with the observed order when
0.5 ≤ p ≤ 4, else from (32, 64) with p = 1.

**Diagnosis rule.**
- "fixable by spacing" if V2 has p(16) ≥ 1.5 and p(32) ≥ 1.5 for CL on W1 and W2 at both
  spanwise resolutions;
- "inherent to AeroSandbox's normal rule" if V2 fails that while V3 or V4 meets it;
- otherwise "not identified".

**Adoption rule.** A variant replaces V1 as the adapter default only if all of these hold:
(a) the D12 test as written passes: |CL(32)/CL(16) − 1| ≤ 1 % on W1, spanwise 4, and its
uncambered control passes;
(b) |CL(32)/CL(16) − 1| ≤ 1 % also on W2 at spanwise 4 and on W1 and W2 at spanwise 16;
(c) p(16) ≥ 1.5 and p(32) ≥ 1.5 for CL on W1 and W2 at both spanwise resolutions;
(d) its CL∞ agrees with V1's CL∞ within 0.5 % on W1 and W2 (all variants discretise the same
continuum problem);
(e) on W0 it equals V1 to 1e-9 relative (V3) or within 0.1 % for n ≥ 8 (V2, V4);
(f) the panel count and matrix size at a given resolution are unchanged.
Among variants that meet all six: the smallest |CL(10) − CL∞| / |CL∞| on W1, then on W2;
a tie goes to V2 (an AeroSandbox option, no change to its algorithm). If none meets all six,
the default stays V1, D12 is documented as a limitation with the measured order, and the strict
xfail stays. The variant is never chosen by its agreement with AVL or with benchmark data.

## 2. XFOIL non-converged points (#62 item 3)

**Analysis.** For every Ladson polar point the scorer counts as failed, tabulate Re, α,
transition (free / grit), airfoil, the `nonconvergence` class, the last converged α on its
branch and XFOIL's own c_l maximum and its α on the converged part of that sweep. A property
is called a cluster if every failed point has it and at most half of the converged points
of the scored polars do.

**Retry rule.** A new retry setting is adopted only if it is a standard XFOIL usage practice,
it leaves every converged point bit-identical (A/B over every benchmark sweep), and it is
chosen without reference to any benchmark error. Points beyond XFOIL's own c_l maximum on
their branch are not retried further: past its own stall XFOIL's viscous–inviscid solution is
not reliable (benchmarks.md §4.4: +0.65 mean c_l error post-stall), so a value obtained there by
harder iteration would not be better evidence than the typed failure. If every failed point is
beyond XFOIL's own c_l maximum, no setting changes.

## 3. Cross-validation failures (#62 item 4)

Regenerate with `validation/scripts/cross_validation_aero.py` on this branch's final code. Each
failing comparison is explained with a measurement (a refinement study or an isolating
experiment), or its cause is fixed. Tolerances and the verdict rule are not changed.

## 4. AVL lattice error indicator (#39)

**Data.** AVL at the reported 12 × 24 lattice; coupled study 3 × 6, 6 × 12; chordwise 3 × 24,
6 × 24; spanwise 12 × 6, 12 × 12; truth 24 × 96. Only lattices no finer than the reported one in
either direction may feed a candidate (a finer lattice, once computed, would be the one to
report). α 2°, M 0, V 30 m/s, derivatives and hinge moments on, as the verifier's R2-4 table.

**Sets.** A (the verifier's): `rectangular_wing(aileron=True)`, `tapered_swept_wing()`.
B (held out, never evaluated before): the seven TN 1270 wings of the benchmark database, as
the canonical model that `validation/benchmarks/score.py::wing_aircraft` builds (geometry as
given, unscaled; no measured value is used: the truth is AVL at 24 × 96).

**Candidates.** Per-direction errors use the lattice-error rules of
`aeroforge.solvers.aero.avl.lattice_error` (L) or Richardson with the direction's observed
order where monotone and 0.5 ≤ p ≤ 4, else L (R). The signed error of the reported value in one
direction is +magnitude × sign(d2) for a monotone sequence and −magnitude × sign(d2) for an
alternating one (d2 = f(medium) − f(reported)); round-off (L's noise branch) adds its magnitude.
- E1 coupled (current): L(3 × 6, 6 × 12, 12 × 24).
- E2 per-direction magnitudes, L: |e_c| + |e_s|.
- E3 per-direction magnitudes, R: |e_c| + |e_s|.
- E4 per-direction signed, L: |e_c + e_s| (additive model ε ≈ a h_c^p + b h_s^q, in which the
  two directions' errors add with their signs; this is the case #39 describes).
- E5 per-direction signed, R: |e_c + e_s|.
- E6 envelope max(E1, E4) (E1 sees coupled terms that the additive model omits).
A NaN in any term makes the candidate NaN.

**Metric** (verifier R2-4): quantities with true error > max(1e-4 |f|, 1e-9); ratio =
estimate / true error; NaN estimates counted separately per wing (n_nan).

**Selection rule.**
1. Bound-like candidates: no finite ratio < 1 on any wing of A ∪ B, and on every wing n_nan
   no more than E1's n_nan + 10 % of the measurable quantities. Winner: the smallest maximum
   ratio over A ∪ B; tie → fewer study lattices.
2. If no candidate qualifies in step 1: candidates with no finite ratio < 0.5 on any wing of
   A ∪ B and the same n_nan condition. Winner: the largest minimum, over the nine wings, of the
   fraction of finite ratios within [0.5, 5]; tie → the smaller maximum ratio.
3. The winner replaces E1 only if it is better than E1 on its step's metric (E1 counts as a
   candidate in both steps). Otherwise E1 stays.

**Consequences, fixed now.** `num_err_kind` stays `"indicator"` whatever wins: nine wings are
evidence, not a proof of a bound. The strict xfail on the tapered wing in
`verify_avl_xfoil_r2_lattice` is removed only if the adapter's output with the winner passes
that test unchanged; the test itself is never edited. If E1 stays, the xfail stays and its
reason quotes the new numbers.
