# Aileron yaw from measured control response

**Experimental.** The [Navion example](../../examples/navion_slice.py) uses
a separate set of wind-tunnel measurements for aileron yaw. Use
`--unassisted` to run the same case without those measurements. The general
fixed-wing template leaves both yaw options off. No external DATCOM binary
or NASA PDF is needed to run the example.

## Installed example

Select **Navion · NASA reference aircraft** under **New project** or use
`aeroforge init demo --example navion`. For the same graph without measured
yaw, clear **Use wind-tunnel data for aileron yaw** or choose
`--example navion-unassisted`. The service and `POST /api/projects` take
the same names in `example`. Omit `model` and `template` when choosing an
example. Importing an aircraft JSON file continues to use the ordinary
template. In an existing graph, set `derivatives.settings.aileron_yaw`
to `null` before changing the wing, its controls or airfoils.

`aeroforge.reference.navion.reference_data()` returns a fresh copy of the
model, NASA source records with PDF hashes and raw Shivers readings.
The figure 26 reading allowance is ±2 pixels on the recorded calibration.
The original data file pins the applicable wing digest independently of
the project. Regenerate the [installed payload](../../python/aeroforge/reference/navion.json)
with `uv run python data/reference/navion/build_model.py`. A changed wing
requires a new applicability review before changing the digest. Benchmark
targets stay in the source checkout.

## What is transferred

The source is [SHIVERS-TND5857](../../SOURCES.md), Figs. 12(a) and 26,
for the clean Navion at low power. At each incidence, interpolate the
horizontal-tail-off lift coefficient between zero thrust and T′c = 0.095
to T′c = 0.03. Multiply by the tunnel reference area of 180 ft² in SI.
The resulting coordinate L/q has units m². Calculate the same coordinate
using the isolated AVL wing at the actual trim angle and **its** reference
area. Removing the tail load reduces the effect of different tail incidence
and elevator settings. This still compares a powered wing-body experiment
with an isolated, unpowered wing.

Interpolate both control derivatives separately in L/q and then take
ρ = Cnδa / Clδa. Both derivatives are in stability axes at the tunnel
moment centre. Their common area, span, deflection units and sign cancel.
A ratio does not resolve different mechanical linkages or nonlinear effects
at large travel. The quantity of interest is the induced yaw for a given
roll moment. The roll response remains the one calculated by AVL.

## Reference transformation

Let c = cos α and s = sin α at the model trim. Structural x increases aft
and z increases up. Define dx and dz as the CG offsets from the tunnel
moment centre, each multiplied by CYδa / b. The tunnel centre is at 25% of
the reference chord from the wing MAC leading edge and 1 ft below the
propeller line in Fig. 2. We align the two thrust lines. The slice assumes
the aircraft CG lies on that line since Teper supplies no height.

In forward-right-down axes the arm from the tunnel centre to the CG has
negative x and z components for positive offsets. Its cross product with
side force adds dz to body roll and subtracts dx from body yaw at the
tunnel centre. With L the stability-axis roll derivative at the CG,

    Ltunnel = L + c dz − s dx
    Ntunnel = ρ Ltunnel
    Ncg     = Ntunnel + c dx + s dz.

Return the pair (L, Ncg) to body axes using the transpose rotation.
[The implementation](../../python/aeroforge/analyses/nodes/_yaw.py)
handles the [roll-rate correction](roll-yaw.md) separately. It never
uses the measured control ratio to predict the roll-rate derivative.

## Applicability and failure behaviour

The table is explicit in the derivative graph settings, including its
source, measured slopes per radian, reference centre and the canonical
SHA-256 of the applicable wing, controls and airfoils. The node rejects
a wing mismatch, extrapolation, unordered loadings, a roll sign change,
zero roll response or missing control data. A new configuration needs
appropriate measurements or the transfer disabled. Tail edits intentionally
retain the table and recompute trim, loading and moments. The assumption
that the ratio remains applicable after such edits is unverified.

Use only at low speed in attached flow, with the clean low-wing arrangement
and [lateral buildup](navion-lateral.md). The table covers tunnel α from
0° to 8°. The model does not infer thrust coefficient, check gear state or
correct the experiment for speed, propeller slipstream, differential travel,
gap drag, fin offset or a different tail. See the [paired results and
uncertainties](../../validation/reports/yaw-transfer.md).
