"""Navion reference comparisons for the analyses module (honest error reporting).

Reads every reference value from ``data/reference/navion/source-data.json`` at run time (the
transcription is still under review, so nothing is hard-coded). Comparisons:

1. Moment of inertia I_xx estimated by the radius-of-gyration method (JSBSim aeromatic++,
   light-GA single-engine R̄x) versus the I_xx printed by Suit (TN D-6643 Table I) and Teper
   (CR-96008 Table X-A) for their respective configurations. Only I_xx is compared: the method
   needs the fuselage length for I_yy and I_zz, which the transcribed sources do not give.
   Aeromatic applies its radii to the *empty* aircraft; here they are applied to the stated
   gross mass, because the sources' inertias are for that loading.
2. Stick-fixed neutral point from the published derivatives via
   :func:`aeroforge.analyses.fixed_wing.stability.neutral_point` (moment reference = stated
   CG). Suit gives body-axis C_Zα: ``C_Lα ≈ −C_Zα`` (small trim α; the ``C_X`` term is
   neglected). This is a cross-source consistency exercise of published data, not a
   validation of an AeroForge aerodynamic prediction (no tail position is public, see
   docs/research/reference-aircraft.md).

Run: ``uv run python validation/scripts/analyses_navion_reference.py``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from aeroforge.analyses.fixed_wing.stability import LongitudinalSlopes, neutral_point
from aeroforge.analyses.mass_properties import estimate_inertia_radii_of_gyration
from aeroforge.model.units import FT, SLUG

DATA = Path(__file__).resolve().parents[2] / "data" / "reference" / "navion" / "source-data.json"


def _values() -> dict[str, dict[str, Any]]:
    doc = json.loads(DATA.read_text())
    return {v["id"]: v for v in doc["values"]}


def compare() -> dict[str, Any]:
    v = _values()
    val = {k: x["value"] for k, x in v.items()}
    out: dict[str, Any] = {"inertia": [], "neutral_point": []}

    # --- 1. inertia (SI) -------------------------------------------------------------------
    span_suit = math.sqrt(val["wing.aspect_ratio"] * val["wing.area"])  # b = sqrt(AR·S)
    configs = [
        (
            "Suit TN D-6643 Table I",
            val["mass.gross"],
            span_suit,
            val["inertia.Ixx"],
            "span from AR·S (Table I)",
        ),
        (
            "Teper CR-96008 Table X-A",
            val["teper.m"] * SLUG,
            val["teper.b"] * FT,
            val["teper.Ix"] * SLUG * FT * FT,
            "mass, span, Ix as printed (slug, ft)",
        ),
    ]
    for name, m, b, ixx_ref, note in configs:
        est = estimate_inertia_radii_of_gyration(m, b, 1.0, "light_ga", 1)["ixx"]
        out["inertia"].append(
            {
                "source": name,
                "mass_kg": m,
                "span_m": b,
                "ixx_ref": ixx_ref,
                "ixx_est": est,
                "rel_error": est / ixx_ref - 1,
                "note": note,
            }
        )

    # --- 2. neutral point (fractions of MAC) -------------------------------------------------
    cases = [
        (
            "Suit FTC I (flight, power on)",
            -val["deriv.suit.I.CZ_alpha"],
            val["deriv.suit.I.Cm_alpha"],
            val["mass.cg_x"] / 100,
        ),
        (
            "Suit FTC II (flight, flaps 20°)",
            -val["deriv.suit.II.CZ_alpha"],
            val["deriv.suit.II.Cm_alpha"],
            val["mass.cg_x"] / 100,
        ),
        (
            "Teper Table X-B (estimate)",
            val["deriv.teper.CL_alpha"],
            val["deriv.teper.Cm_alpha"],
            val["teper.cg"] / 100,
        ),
    ]
    for name, cla, cma, xcg in cases:
        x_np = neutral_point(LongitudinalSlopes(cla, cma, xcg, (0.0, 0.0), 0.0), 1.0)
        out["neutral_point"].append(
            {
                "source": name,
                "cl_alpha": cla,
                "cm_alpha": cma,
                "x_cg_mac": xcg,
                "x_np_mac": x_np,
                "static_margin": x_np - xcg,
            }
        )
    return out


def main() -> None:
    r = compare()
    print("| source | mass kg | span m | Ixx ref kg·m² | Ixx est kg·m² | error |")
    print("|---|---|---|---|---|---|")
    for x in r["inertia"]:
        print(
            f"| {x['source']} | {x['mass_kg']:.1f} | {x['span_m']:.3f} | {x['ixx_ref']:.0f} | "
            f"{x['ixx_est']:.0f} | {100 * x['rel_error']:+.1f} % |"
        )
    print()
    print("| source | CLα /rad | Cmα /rad | x_cg %MAC | x_np %MAC | SM %MAC |")
    print("|---|---|---|---|---|---|")
    for x in r["neutral_point"]:
        print(
            f"| {x['source']} | {x['cl_alpha']:.2f} | {x['cm_alpha']:.3f} | {100 * x['x_cg_mac']:.1f} | "
            f"{100 * x['x_np_mac']:.1f} | {100 * x['static_margin']:.1f} |"
        )


if __name__ == "__main__":
    main()
