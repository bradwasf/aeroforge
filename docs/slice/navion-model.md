# The Navion slice model

`data/reference/navion/navion.aircraft.json` is the canonical AeroForge model of the
Ryan/North American Navion used by the M2 vertical slice. It is **generated**, not hand edited:

```sh
uv run python data/reference/navion/build_model.py      # writes navion.aircraft.json
```

`tests/test_m2_navion_slice.py::test_committed_model_is_the_builder_output` fails if the file
differs from the builder's output. `meta.data_status` is `public_reference`. Every value has one
of three origins:

| Origin | Where it comes from | How it is marked |
|---|---|---|
| Public source data | `data/reference/navion/source-data.json`: Suit NASA TN D-6643 (geometry, controls, engine), Teper NASA CR-96008 (mass case, inertias, flight condition, reference values), Shivers NASA TN D-5857 (maximum take-off weight). The builder converts the printed US values with exact factors. | `meta.sources` (page and table) |
| Scaled from Teper Fig. X-1 | positions and shapes that no source tabulates: tail arm, tail and fin heights, fin planform, aileron span, fuselage outline | `drawing-measurements.json` (status **ESTIMATE**) |
| Labelled assumptions A1–A15 | values that no source gives (below) | `meta.sources` "AeroForge slice assumptions" |

## Geometry scaled from Teper Fig. X-1

Teper's three-view (printed p.100, PDF p.106) has no dimension lines. `measure_fig_x1.py`
renders the PDF page and scans pixel rows and columns; `drawing-measurements.json` records every
pixel position it uses. Reproduce it with:

```sh
uv run --no-project --with pypdfium2 --with pillow --with numpy \
  python -I data/reference/navion/measure_fig_x1.py <teper.pdf>
```

The script checks the PDF's SHA-256 against `source-data.json` before measuring.

- **Scale.** The top-view tip-to-tip span is taken as b = 33.4 ft, which gives 53.683 px/ft for
  all three views.
- **Scale checks** (against Suit's tabulated planform, not used to set the scale):
  - wing chords: +1.0 % and +0.2 %;
  - fin area above the tailplane: +5 %;
  - tailplane chords: 2–14 % larger than Suit's planform. Only the tailplane's leading-edge
    position at Suit's MAC station is taken from the drawing.
- **Exact source data stays exact.** Suit's areas, aspect ratios, taper ratios, sweep,
  dihedral and incidences are kept exactly. The drawing supplies only positions and shape
  ratios.
- **Known inconsistency.** The tailplane height above the hub centre differs between views:
  1.60 ft in the front view (86 px at 53.683 px/ft), 0.39 ft in the side view. The front view
  is used (z = 0.488 m). The uncertainty is
  about ±0.3 m vertically and ±0.08 m longitudinally.
- **Derived check.** The wing-to-tail quarter-chord arm is 4.668 m (15.31 ft).

## Assumptions

| Id | Assumption and basis |
|---|---|
| A1-cg-z | CG height: on the propeller thrust line (z = 0). Teper gives no vertical CG; his small-perturbation model has no thrust pitching moment, which this choice reproduces. |
| A2-fin-offset | The 2 deg fin offset (Suit Table I; Shivers p.4: 'to the left') is not modelled: it changes the lateral trim, not the linear derivatives compared in the slice. |
| A3-flap | Flaps are not modelled. Suit's flap area (83.6 ft^2) is not consistent with a plain-flap chord fraction of this planform, and every slice condition is flaps up. |
| A4-airfoils | Suit's 'R' suffix (NACA 4415R/6410R) is undefined in the source; plain NACA 4415 and 6410 are used. Fin sections 'modified NACA 0013.2/0012.04' become NACA 0013/0012 (symmetric: the vortex lattice sees a flat camber line either way). |
| A5-elevator | Elevator over the full tailplane span with chord fraction S_elevator/(S_stabilizer + S_elevator) = 14.1/(30.0 + 14.1) (Suit Table I areas). |
| A6-rudder | Rudder over the full fin height above the tailplane with chord fraction S_rudder/S_fin = 6.0/12.5 (Suit Table I areas). |
| A7-aileron | Aileron span from the drawing (eta 0.659-0.964); chord fraction from Suit's 5.4 ft^2 taken as the area per side (the drawing's hinge line gives the same ~0.24). |
| A8-propeller | Propeller rotation (right-hand), hub position (at the datum) and solidity (0.05) are not stated in the sources. Solidity is required by the model schema and only drawn (the rotor is shown as a disk); no slice analysis uses it. |
| A9-bsfc | BSFC 0.45 lb/(hp h): a round planning value, no engine source read. |
| A10-fuel | 40 US gal usable avgas at 0.72 kg/L, centroid at the wing MAC quarter chord: planning values (FAA TCDS A-782 was not obtained). |
| A11-engine | Engine rating from Suit's aircraft (N91566, 285 hp at 2700 rpm) combined with Teper's mass case; Teper gives no engine. |
| A12-wing-root | The trapezoidal wing runs to the centre line (its MAC, 5.684 ft, matches Teper's 5.7 ft to 0.3 %). |
| A13-mass | One mass item: Teper's airplane at W = 2750 lb, CG 29.5 % MAC, Ix/Iy/Iz from Table X-A (fuel included; tanks are not added again). |
| A14-fuselage | Fuselage cross-sections are ellipses through the drawing's width and height at each station (the drawing gives the outline only). |
| A15-requirements | Requirements and constraints are illustrative design targets for the slice, not Navion specification data and not taken from a handling-qualities standard. |

The `fixed_wing` graph template adds its own choices: C_Lmax 1.4 (unsourced), the AVL lattice,
the α sweep, the thrust-table altitude axis, the envelope search bound and the mission profile.
They are listed in `python/aeroforge/analyses/nodes/templates.py` and visible in every node's
settings.

The [Navion example](../../examples/navion_slice.py) enables experimental AVL section
slopes, sealed control response, a joined tail and an isolated fuselage pitching
moment. It also refines the aerodynamic trim on the selected lattice and
combines trailing-leg forces with an experimental
[wing-body and fin calculation](../modules/navion-lateral.md). The example
estimates [wing yaw due to roll](../modules/roll-yaw.md) separately. It uses
[Shivers' wind-tunnel measurements](../modules/yaw-transfer.md) to estimate
aileron yaw at matched wing loading. Chart-reading uncertainty can change
whether that estimate meets its band.

Use `--unassisted` to omit the measured aileron response, `--previous` for the
earlier lateral model or `--baseline` for the unmodified template. All four
runs use the same geometry and mass case. See the [section and body assumptions](../modules/avl-corrections.md)
and [comparison with Teper and Suit](../../validation/reports/yaw-transfer.md).

## What the model is not

- It is not a type-certificated configuration. FAA TCDS A-782 was not obtained.
- Engine, fuel, propeller and the requirements are planning values (A8–A11, A15).
- Teper's mass case (2750 lb, 29.5 % MAC) is combined with Suit's engine and geometry. Suit
  flew a different aircraft (N91566: 2948 lb, CG 25 % c̄).
