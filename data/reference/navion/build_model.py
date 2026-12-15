"""Build the canonical AeroForge model of the Navion (``navion.aircraft.json``).

Run ``uv run python data/reference/navion/build_model.py`` to regenerate the model and installed example. The test
``tests/test_m2_navion_slice.py::test_committed_model_is_the_builder_output`` checks that the
committed file equals this script's output.

Every number comes from one of three places, recorded in ``meta.sources``:

1. **Source data** (``source-data.json``): Suit NASA TN
   D-6643 Table I (planform, incidences, airfoils, tail and control areas, propeller, engine),
   Teper NASA CR-96008 Table X-A / Fig. X-1 (mass, CG, inertias, flight condition, reference
   S, c̄, b) and Shivers NASA TN D-5857 (maximum take-off weight). Following source-data.json
   ``conventions.Suit_units``, Suit's dual-unit entries use the printed US value
   (``as_printed_alt``) with exact NIST SP 811 factors.
2. **Drawing estimates** (``drawing-measurements.json``): positions and shape ratios scaled from
   Teper's Fig. X-1 three-view, which has no dimension lines (about ±0.3 m vertically and
   ±0.08 m longitudinally).
3. **Assumptions** (``ASSUMPTIONS`` below): values no source gives, each with its basis. They
   are design inputs for the slice, never presented as Navion data.

Frame: structural (x aft, y right, z up). Origin at the propeller hub: the front-most point of
the drawing, on the hub centre line.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE / "navion.aircraft.json"

# Exact unit factors (NIST SP 811).
FT = 0.3048
IN = 0.0254
LBF = 4.4482216152605
G0 = 9.80665
LB = LBF / G0  # avoirdupois pound mass, kg (0.45359237 exactly)
SLUG = LBF / FT  # kg
HP = 550.0 * FT * LBF  # mechanical horsepower, W
US_GAL = 3.785411784e-3  # m^3
DEG = math.pi / 180.0

ASSUMPTIONS: dict[str, str] = {
    "A1-cg-z": "CG height: on the propeller thrust line (z = 0). Teper gives no vertical CG; "
    "his small-perturbation model has no thrust pitching moment, which this choice reproduces.",
    "A2-fin-offset": "The 2 deg fin offset (Suit Table I; Shivers p.4: 'to the left') is not "
    "modelled: it changes the lateral trim, not the linear derivatives compared in the slice.",
    "A3-flap": "Flaps are not modelled. Suit's flap area (83.6 ft^2) is not consistent with a "
    "plain-flap chord fraction of this planform, and every slice condition is flaps up.",
    "A4-airfoils": "Suit's 'R' suffix (NACA 4415R/6410R) is undefined in the source; plain "
    "NACA 4415 and 6410 are used. Fin sections 'modified NACA 0013.2/0012.04' become NACA "
    "0013/0012 (symmetric: the vortex lattice sees a flat camber line either way).",
    "A5-elevator": "Elevator over the full tailplane span with chord fraction "
    "S_elevator/(S_stabilizer + S_elevator) = 14.1/(30.0 + 14.1) (Suit Table I areas).",
    "A6-rudder": "Rudder over the full fin height above the tailplane with chord fraction "
    "S_rudder/S_fin = 6.0/12.5 (Suit Table I areas).",
    "A7-aileron": "Aileron span from the drawing (eta 0.659-0.964); chord fraction from Suit's "
    "5.4 ft^2 taken as the area per side (the drawing's hinge line gives the same ~0.24).",
    "A8-propeller": "Propeller rotation (right-hand), hub position (at the datum) and solidity "
    "(0.05) are not stated in the sources. Solidity is required by the model schema and only "
    "drawn (the rotor is shown as a disk); no slice analysis uses it.",
    "A9-bsfc": "BSFC 0.45 lb/(hp h): a round planning value, no engine source read.",
    "A10-fuel": "40 US gal usable avgas at 0.72 kg/L, centroid at the wing MAC quarter chord: "
    "planning values (FAA TCDS A-782 was not obtained).",
    "A11-engine": "Engine rating from Suit's aircraft (N91566, 285 hp at 2700 rpm) combined with "
    "Teper's mass case; Teper gives no engine.",
    "A12-wing-root": "The trapezoidal wing runs to the centre line (its MAC, 5.684 ft, matches "
    "Teper's 5.7 ft to 0.3 %).",
    "A13-mass": "One mass item: Teper's airplane at W = 2750 lb, CG 29.5 % MAC, Ix/Iy/Iz from "
    "Table X-A (fuel included; tanks are not added again).",
    "A14-fuselage": "Fuselage cross-sections are ellipses through the drawing's width and "
    "height at each station (the drawing gives the outline only).",
    "A15-requirements": "Requirements and constraints are illustrative design targets for the "
    "slice, not Navion specification data and not taken from a handling-qualities standard.",
}


def _values() -> dict[str, dict[str, Any]]:
    d = json.loads((HERE / "source-data.json").read_text())
    return {v["id"]: v for v in d["values"]}


_ALT = re.compile(r"^\s*([-+0-9.]+)\s*(ft\^2|ft|in\.|lb|slug ft\^2)\s*$")
_FACTOR = {"ft^2": FT * FT, "ft": FT, "in.": IN, "lb": LB, "slug ft^2": SLUG * FT * FT}


def _us(v: dict[str, Any]) -> float:
    """SI value of a Suit dual-unit entry from its printed US value (exact factors)."""
    m = _ALT.match(v["as_printed_alt"])
    if m is None:
        raise ValueError(f"{v['id']}: cannot parse as_printed_alt {v['as_printed_alt']!r}")
    return float(m.group(1)) * _FACTOR[m.group(2)]


def _r(x: float) -> float:
    """Round to 1e-9 (sub-micrometre) so the JSON is stable across platforms' last-ulp maths."""
    return round(x, 9)


def build() -> dict[str, Any]:
    V = _values()
    num = {k: v["value"] for k, v in V.items()}
    dm = json.loads((HERE / "drawing-measurements.json").read_text())["pixels"]
    top, side, front = dm["top_view"], dm["side_view"], dm["front_view"]
    k = (top["span_rows_outer"][1] - top["span_rows_outer"][0] - 6) / num["teper.b"]  # px/ft

    # --- wing (Suit Table I) ---------------------------------------------------------------
    S = _us(V["wing.area"])  # 184 ft^2
    ar, lam = num["wing.aspect_ratio"], num["wing.taper_ratio"]
    b = math.sqrt(ar * S)
    cr = 2 * S / (b * (1 + lam))
    ct = lam * cr
    sweep, dihedral = num["wing.le_sweep"] * DEG, num["wing.dihedral"] * DEG
    y_mac = b / 6 * (1 + 2 * lam) / (1 + lam)
    # drawing: wing LE at Suit's MAC station (linear fit through two LE samples)
    (r1, x1), (r2, x2) = ((p["row"], p["x"]) for p in top["wing_le"])
    c0 = top["centreline_row"]
    y_px = y_mac / FT * k
    le_px = x1 + (x2 - x1) * (y_px - (c0 - r1)) / ((c0 - r2) - (c0 - r1))
    x_mac_le = (le_px - top["datum_x"]) / k * FT
    x_root = x_mac_le - math.tan(sweep) * y_mac
    wf = front["wing_at_fuselage_side"]
    wing_row_cl = (wf["upper_row"] + wf["lower_row"]) / 2 + front["fuselage_half_width_px"] * math.tan(dihedral)
    z_root = (front["hub_centre_row"] - wing_row_cl) / k * FT
    tip = [x_root + math.tan(sweep) * b / 2, b / 2, z_root + math.tan(dihedral) * b / 2]
    # aileron: span from the drawing, chord fraction from Suit's area per side
    semi_px = (top["span_rows_outer"][1] - top["span_rows_outer"][0] - 6) / 2
    eta_out = (c0 - top["aileron_chordwise_lines_rows"][0]) / semi_px
    eta_in = (c0 - top["aileron_chordwise_lines_rows"][1]) / semi_px

    def chord(eta: float) -> float:
        return cr + (ct - cr) * eta

    area_under = (chord(eta_in) + chord(eta_out)) / 2 * (eta_out - eta_in) * b / 2
    cf_ail = _us(V["controls.aileron_area"]) / area_under

    # --- tailplane (Suit Table I) ------------------------------------------------------------
    Sh = _us(V["htail.area"])
    bh = math.sqrt(num["htail.aspect_ratio"] * Sh)
    lh = num["htail.taper_ratio"]
    crh = 2 * Sh / (bh * (1 + lh))
    cth = lh * crh
    sweep_h = num["htail.le_sweep"] * DEG
    y_mac_h = bh / 6 * (1 + 2 * lh) / (1 + lh)
    pts = [(c0 - p["row"], p["x"]) for p in top["htail_le"]]
    n = len(pts)
    my, mx = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    slope = sum((p[0] - my) * (p[1] - mx) for p in pts) / sum((p[0] - my) ** 2 for p in pts)
    le_h_px = mx + slope * (y_mac_h / FT * k - my)
    x_mac_le_h = (le_h_px - top["datum_x"]) / k * FT
    xh_root = x_mac_le_h - math.tan(sweep_h) * y_mac_h
    z_h = (front["hub_centre_row"] - front["tailplane_row"]) / k * FT
    inc_h = num["htail.incidence"] * DEG
    cf_elev = _us(V["controls.elevator_area"]) / (
        _us(V["controls.stabilizer_area"]) + _us(V["controls.elevator_area"])
    )

    # --- fin: drawing shape scaled to Suit's area above the tailplane ------------------------
    (fr0, fx0), (fr1, fx1) = ((p["row"], p["x"]) for p in side["fin_le"])
    le_slope = (fx1 - fx0) / (fr0 - fr1)  # px aft per px up
    h_row = side["tailplane_row"]
    le_root_px = fx0 - le_slope * (h_row - fr0)
    te_root_px, te_tip_px = side["fin_te"][0]["x"], side["fin_te"][1]["x"]
    height_px = h_row - side["fin_tip_row"]
    c_root_d = (te_root_px - le_root_px) / k
    c_tip_d = (te_tip_px - fx1) / k
    h_d = height_px / k
    area_d = (c_root_d + c_tip_d) / 2 * h_d  # ft^2
    Sv = _us(V["vtail.area_above_htail"])
    s = math.sqrt(Sv / (area_d * FT * FT))
    crv, ctv, hv = c_root_d * s * FT, c_tip_d * s * FT, h_d * s * FT
    xv_root = (le_root_px - side["datum_x"]) / k * FT
    cf_rud = _us(V["controls.rudder_area"]) / Sv

    # --- fuselage: widths from the top view, heights and centre heights from the side view --
    stations = [{"center": [0.0, 0.0, 0.0], "width": 0.0, "height": 0.0}]
    t_cols = {int(c): v for c, v in top["fuselage_outline_rows"].items()}
    s_cols = {int(c): v for c, v in side["fuselage_outline_rows"].items()}
    for sc in sorted(s_cols):
        if sc in (2795, 4310):  # hub stub and tail tip: not cross-sections
            continue
        tc = sc - (side["datum_x"] - top["datum_x"])
        tcs = sorted(t_cols)
        lo = max(c for c in tcs if c <= tc) if tc >= tcs[0] else tcs[0]
        hi = min(c for c in tcs if c >= tc) if tc <= tcs[-1] else tcs[-1]
        w_lo = t_cols[lo][1] - t_cols[lo][0]
        w_hi = t_cols[hi][1] - t_cols[hi][0]
        w = w_lo if hi == lo else w_lo + (w_hi - w_lo) * (tc - lo) / (hi - lo)
        top_r, bot_r = s_cols[sc]
        x = (sc - side["datum_x"]) / k * FT
        zc = (side["hub_centre_row"] - (top_r + bot_r) / 2) / k * FT
        stations.append(
            {"center": [_r(x), 0.0, _r(zc)], "width": _r(w / k * FT), "height": _r((bot_r - top_r) / k * FT)}
        )
    tail_top, tail_bot = s_cols[4310]
    stations.append(
        {
            "center": [_r((4310 - side["datum_x"]) / k * FT), 0.0, _r((side["hub_centre_row"] - (tail_top + tail_bot) / 2) / k * FT)],
            "width": 0.0,
            "height": 0.0,
        }
    )

    # --- mass (Teper Table X-A), MTOM (Shivers) ----------------------------------------------
    cbar = num["teper.c"] * FT
    x_cg = x_mac_le + num["teper.cg"] / 100 * cbar
    i2 = SLUG * FT * FT
    mass = num["teper.m"] * SLUG

    # --- propulsion (Suit Table I + assumptions) ---------------------------------------------
    r_prop = _us(V["propeller.diameter"]) / 2
    fuel_vol = 40 * US_GAL

    model: dict[str, Any] = {
        "schema_version": 1,
        "meta": {
            "name": "Navion (NASA public reference data)",
            "vehicle_class": "fixed_wing",
            "data_status": "public_reference",
            "description": (
                "Ryan/North American Navion built from NASA TN D-6643 (Suit), NASA CR-96008 "
                "(Teper) and NASA TN D-5857 (Shivers), with positions scaled from Teper's Fig. "
                "X-1 three-view and labelled assumptions (see meta.sources and "
                "docs/slice/navion-model.md). Mass case and flight condition: Teper Table X-A."
            ),
            "sources": [
                {
                    "citation": "W. T. Suit, NASA TN D-6643, 1972, Table I (printed p.20)",
                    "url": "https://ntrs.nasa.gov/citations/19720011369",
                    "accessed": "2026-12-10",
                    "notes": "Wing S 184 ft^2, AR 6.04, taper 0.54, LE sweep 2.996 deg, dihedral "
                    "7.5 deg, incidence +2/-1 deg, NACA 4415R/6410R; tailplane 43 ft^2, AR 4.0, "
                    "taper 0.67, LE sweep 6 deg, incidence -3 deg, NACA 0012; fin 12.5 ft^2 "
                    "above the tailplane; elevator 14.1, stabilizer 30.0, aileron 5.4, rudder "
                    "6.0 ft^2; propeller 84 in., 2 blades; 285 hp at 2700 rpm. US values with "
                    "exact factors (source-data.json conventions.Suit_units).",
                },
                {
                    "citation": "G. L. Teper, NASA CR-96008 (STI TR-176-1), 1969, Section X: "
                    "Table X-A and Fig. X-1 (printed pp.100-101)",
                    "url": "https://ntrs.nasa.gov/citations/19690022405",
                    "accessed": "2026-12-10",
                    "notes": "Mass 85.4 slug, CG 29.5 % MAC, Ix 1048, Iy 3000, Iz 3530 slug ft^2, "
                    "Ixz 0; flight condition h 0, V 176 ft/s; reference S 184 ft^2 (Fig. X-1; "
                    "the derivatives are normalised with it), c 5.7 ft, b 33.4 ft. Fig. X-1 "
                    "three-view: positions scaled from the drawing (drawing-measurements.json).",
                },
                {
                    "citation": "J. P. Shivers, M. P. Fink, G. M. Ware, NASA TN D-5857, 1970, "
                    "pp.3-4",
                    "url": "https://ntrs.nasa.gov/citations/19700022370",
                    "accessed": "2026-12-10",
                    "notes": "Maximum take-off weight 2750 lbf.",
                },
                {
                    "citation": "AeroForge slice assumptions (data/reference/navion/build_model.py)",
                    "notes": " | ".join(f"{k_}: {v_}" for k_, v_ in ASSUMPTIONS.items()),
                },
            ],
        },
        "requirements": {
            "REQ-RANGE": {
                "kind": "range",
                "title": "Range with 30 min reserve",
                "comparator": ">=",
                "target": "400 nmi",
                "rationale": "Illustrative design target for the slice (assumption A15).",
            },
            "REQ-HQ": {
                "kind": "other",
                "title": "Well-damped short period and Dutch roll",
                "text": "Short-period damping ratio >= 0.3 and Dutch-roll damping ratio >= 0.08.",
                "rationale": "Illustrative design targets for the slice (assumption A15).",
            },
        },
        "geometry": {
            "datum": "propeller hub (front-most point of Teper Fig. X-1), on the hub centre line",
            "reference": {
                "area": _r(num["teper.S_fig"] * FT * FT),
                "span": _r(num["teper.b"] * FT),
                "chord": _r(cbar),
                "moment_reference": [_r(x_cg), 0.0, 0.0],
            },
            "wings": {
                "wing": {
                    "role": "main_wing",
                    "symmetric": True,
                    "sections": [
                        {
                            "leading_edge": [_r(x_root), 0.0, _r(z_root)],
                            "chord": _r(cr),
                            "twist": _r(num["wing.incidence_root"] * DEG),
                            "airfoil": "naca4415",
                        },
                        {
                            "leading_edge": [_r(c) for c in tip],
                            "chord": _r(ct),
                            "twist": _r(num["wing.incidence_tip"] * DEG),
                            "airfoil": "naca6410",
                        },
                    ],
                    "control_surfaces": {
                        "aileron": {
                            "kind": "aileron",
                            "chord_fraction": _r(cf_ail),
                            "eta_start": _r(eta_in),
                            "eta_end": _r(eta_out),
                            "deflection_min": -20 * DEG,
                            "deflection_max": 20 * DEG,
                        }
                    },
                },
                "htail": {
                    "role": "horizontal_tail",
                    "symmetric": True,
                    "sections": [
                        {
                            "leading_edge": [_r(xh_root), 0.0, _r(z_h)],
                            "chord": _r(crh),
                            "twist": _r(inc_h),
                            "airfoil": "naca0012",
                        },
                        {
                            "leading_edge": [_r(xh_root + math.tan(sweep_h) * bh / 2), _r(bh / 2), _r(z_h)],
                            "chord": _r(cth),
                            "twist": _r(inc_h),
                            "airfoil": "naca0012",
                        },
                    ],
                    "control_surfaces": {
                        "elevator": {
                            "kind": "elevator",
                            "chord_fraction": _r(cf_elev),
                            "eta_start": 0.0,
                            "eta_end": 1.0,
                            "deflection_min": -30 * DEG,
                            "deflection_max": 20 * DEG,
                        }
                    },
                },
                "fin": {
                    "role": "vertical_tail",
                    "symmetric": False,
                    "sections": [
                        {"leading_edge": [_r(xv_root), 0.0, _r(z_h)], "chord": _r(crv), "airfoil": "naca0013"},
                        {
                            "leading_edge": [_r(xv_root + le_slope * hv), 0.0, _r(z_h + hv)],
                            "chord": _r(ctv),
                            "airfoil": "naca0012",
                        },
                    ],
                    "control_surfaces": {
                        "rudder": {
                            "kind": "rudder",
                            "chord_fraction": _r(cf_rud),
                            "eta_start": 0.0,
                            "eta_end": 1.0,
                            "mirror": "antisymmetric",
                            "deflection_min": -15 * DEG,
                            "deflection_max": 15 * DEG,
                        }
                    },
                },
            },
            "bodies": {"fuselage": {"role": "fuselage", "stations": stations}},
            "rotors": {
                "propeller": {
                    "role": "propeller",
                    "hub": [0.0, 0.0, 0.0],
                    "spin_axis": [-1.0, 0.0, 0.0],
                    "rotation": "right_hand",
                    "radius": _r(r_prop),
                    "blade_count": int(num["propeller.blades"]),
                    "solidity": 0.05,
                    "powertrain": "engine",
                }
            },
        },
        "airfoils": {
            "naca4415": {"naca": "4415"},
            "naca6410": {"naca": "6410"},
            "naca0012": {"naca": "0012"},
            "naca0013": {"naca": "0013"},
        },
        "propulsion": {
            "engines": {
                "engine": {
                    "type": "piston",
                    "position": [0.0, 0.0, 0.0],
                    "max_power": _r(num["engine.takeoff_power"] * HP),
                    "max_rotation_speed": _r(num["engine.takeoff_rpm"] * 2 * math.pi / 60),
                    "bsfc": _r(0.45 * LB / (HP * 3600.0)),
                    "fuel_tanks": ["wing_tanks"],
                }
            },
            "energy": {
                "fuel_tanks": {
                    "wing_tanks": {
                        "fuel": "avgas_100ll",
                        "usable_volume": _r(fuel_vol),
                        "density": 720.0,
                        "centroid": [_r(x_mac_le + 0.25 * cbar), 0.0, _r(z_root)],
                    }
                }
            },
        },
        "mass": {
            "items": {
                "airplane": {
                    "category": "other",
                    "mass": _r(mass),
                    "cg": [_r(x_cg), 0.0, 0.0],
                    "inertia": {
                        "ixx": _r(num["teper.Ix"] * i2),
                        "iyy": _r(num["teper.Iy"] * i2),
                        "izz": _r(num["teper.Iz"] * i2),
                        "ixz": _r(num["teper.Ixz"] * i2),
                    },
                    "basis": "given",
                    "source": "Teper NASA CR-96008 Table X-A (W 2750 lb, CG 29.5 % MAC); "
                    "CG height assumption A1",
                }
            },
            "max_takeoff_mass": _r(num["tunnel.max_takeoff_weight"] * LB),
        },
        "operating_conditions": {
            "nominal": {"altitude": 0.0, "true_airspeed": _r(num["teper.flight.vt"] * FT)},
        },
        "constraints": {
            "C-SP-ZETA": {
                "expression": "dynamics.short_period_zeta",
                "comparator": ">=",
                "bound": 0.3,
                "requirements": ["REQ-HQ"],
                "description": "short-period damping ratio (illustrative target, A15)",
            },
            "C-DR-ZETA": {
                "expression": "dynamics.dutch_roll_zeta",
                "comparator": ">=",
                "bound": 0.08,
                "requirements": ["REQ-HQ"],
                "description": "Dutch-roll damping ratio (illustrative target, A15)",
            },
        },
    }
    return model


def main() -> None:
    from aeroforge.model import load_aircraft

    model = build()
    load_aircraft(model)  # validates
    OUT.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT}")

    # Only the model, attribution and chart readings belong in the runtime.
    # Keep comparison targets out of the solver package.
    bundle = {
        "generated_by": "data/reference/navion/build_model.py",
        "sources": json.loads((HERE / "source-data.json").read_text(encoding="utf-8"))["sources"],
        "shivers": json.loads((HERE / "shivers-aileron.json").read_text(encoding="utf-8")),
        "model": model,
    }
    target = HERE.parents[2] / "python/aeroforge/reference/navion.json"
    target.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
