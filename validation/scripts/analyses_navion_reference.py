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
   :func:`aeroforge.analyses.fixed_wing.stability.neutral_point`. The moment reference must be
   the CG that the C_mα refers to. Suit's Table VII C_mα (−0.63 / −0.70) refers to the
   flight-test CG, which is not printed; Table VII also gives the values "corrected to 25 %
   c.g." (−0.77 / −0.84), transcribed only in the JSON's source-conflict record 4. Those are
   used here with x_ref = 25 % MAC (the earlier version paired −0.63 / −0.70 with 25 % MAC:
   verification defect D5). The implied test CG, 25 % − ΔC_mα/C_Lα, is reported as a
   cross-check. Suit gives body-axis C_Zα: ``C_Lα ≈ −C_Zα`` (small trim α; the ``C_X`` and
   ``C_Z sin α`` terms are neglected). Uncertainty: Suit's printed standard deviations of
   C_mα and C_Zα (JSON notes) propagated to first order. This is a cross-source consistency
   exercise of published data, not a validation of an AeroForge aerodynamic prediction (no
   tail position is public, see docs/research/reference-aircraft.md).

Run: ``uv run python validation/scripts/analyses_navion_reference.py``.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from aeroforge.analyses.fixed_wing.stability import LongitudinalSlopes, neutral_point
from aeroforge.analyses.mass_properties import estimate_inertia_radii_of_gyration
from aeroforge.model.units import FT, SLUG

DATA = Path(__file__).resolve().parents[2] / "data" / "reference" / "navion" / "source-data.json"


def _doc() -> dict[str, Any]:
    return json.loads(DATA.read_text())


def _values() -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in _doc()["values"]}


def _printed_sigma(entry: dict[str, Any]) -> float:
    """Standard deviation printed by Suit, as transcribed in the entry's note."""
    m = re.search(r"Standard deviation printed: ([0-9.]+)", entry.get("note", ""))
    if not m:
        raise ValueError(f"{entry['id']}: no printed standard deviation in note")
    return float(m.group(1).rstrip("."))


def suit_cm_alpha_at_25pct() -> tuple[float, float]:
    """Suit Table VII C_mα "corrected to 25% c.g." (FTC I, FTC II), from source conflict 4."""
    c = next(c for c in _doc()["conflicts"] if c["quantity"].startswith("Suit test CG"))
    m = re.search(r"(-0\.\d+) / (-0\.\d+) corrected to 25% c\.g\.", " ".join(c["values"]))
    if not m:
        raise ValueError("Suit 25 % c.g. C_mα values not found in source conflict 4")
    return float(m.group(1)), float(m.group(2))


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
    cm25 = suit_cm_alpha_at_25pct()
    cases = []
    for key, label, cm_25 in (
        ("I", "Suit FTC I (flight, flaps 0°)", cm25[0]),
        ("II", "Suit FTC II (flight, flaps 20°)", cm25[1]),
    ):
        cz, cm = v[f"deriv.suit.{key}.CZ_alpha"], v[f"deriv.suit.{key}.Cm_alpha"]
        cla = -cz["value"]
        cases.append(
            {
                "source": label,
                "cl_alpha": cla,
                "cm_alpha": cm_25,
                "x_ref_mac": 0.25,
                "sigma_cl_alpha": _printed_sigma(cz),
                "sigma_cm_alpha": _printed_sigma(cm),
                # Cmα(x) = Cmα(x_test) + C_Lα (x − x_test), x in MAC fractions
                "implied_test_cg_mac": 0.25 - (cm_25 - cm["value"]) / cla,
                "cm_alpha_at_test_cg": cm["value"],
            }
        )
    cases.append(
        {
            "source": "Teper Table X-B (estimate)",
            "cl_alpha": val["deriv.teper.CL_alpha"],
            "cm_alpha": val["deriv.teper.Cm_alpha"],
            "x_ref_mac": val["teper.cg"] / 100,
            "sigma_cl_alpha": None,
            "sigma_cm_alpha": None,
            "implied_test_cg_mac": None,
            "cm_alpha_at_test_cg": None,
        }
    )
    for c in cases:
        cla, cma, xref = c["cl_alpha"], c["cm_alpha"], c["x_ref_mac"]
        x_np = neutral_point(LongitudinalSlopes(cla, cma, xref, (0.0, 0.0), 0.0), 1.0)
        sig = None
        if c["sigma_cm_alpha"] is not None:
            # First-order propagation of the printed σ (taken as independent). Suit's printed σ
            # belong to the flight-identified test-CG derivatives, and the 25 % value is their
            # moment transfer: x_np = x_test − C_mα,test/C_Lα with x_test fixed, so the C_Lα
            # term carries C_mα at the test CG, not the corrected value (verifier
            # observation O2; the corrected value overstated σ for FTC II, 0.39 vs 0.35 %MAC).
            cm_t = c["cm_alpha_at_test_cg"]
            sig = math.hypot(c["sigma_cm_alpha"] / cla, cm_t * c["sigma_cl_alpha"] / cla**2)
        # Suit's static margin is quoted at the 25 % reference CG it is consistent with
        out["neutral_point"].append(
            {
                **c,
                "x_cg_mac": xref,
                "x_np_mac": x_np,
                "x_np_sigma_mac": sig,
                "static_margin": x_np - xref,
            }
        )
    teper = out["neutral_point"][-1]
    for row in out["neutral_point"][:-1]:
        cla = row["cl_alpha"]
        dx = teper["x_np_mac"] - row["x_np_mac"]
        row["teper_minus_suit_mac"] = dx
        # what single change in Suit's derivatives would move x_np onto Teper's
        row["cm_alpha_to_match_teper"] = -(teper["x_np_mac"] - 0.25) * cla
        row["cl_alpha_to_match_teper"] = -row["cm_alpha"] / (teper["x_np_mac"] - 0.25)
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
    print("| source | CLα /rad | Cmα /rad | ref CG %MAC | x_np %MAC | σ(x_np) %MAC | SM %MAC |")
    print("|---|---|---|---|---|---|---|")
    for x in r["neutral_point"]:
        sig = "—" if x["x_np_sigma_mac"] is None else f"{100 * x['x_np_sigma_mac']:.2f}"
        print(
            f"| {x['source']} | {x['cl_alpha']:.2f} | {x['cm_alpha']:.3f} | "
            f"{100 * x['x_cg_mac']:.1f} | {100 * x['x_np_mac']:.1f} | {sig} | "
            f"{100 * x['static_margin']:.1f} |"
        )
    print()
    print(
        "| Suit case | Cmα at test CG | implied test CG %MAC | Teper − Suit x_np %MAC | "
        "Cmα needed | CLα needed |"
    )
    print("|---|---|---|---|---|---|")
    for x in r["neutral_point"][:-1]:
        print(
            f"| {x['source']} | {x['cm_alpha_at_test_cg']:.2f} | "
            f"{100 * x['implied_test_cg_mac']:.1f} | {100 * x['teper_minus_suit_mac']:+.1f} | "
            f"{x['cm_alpha_to_match_teper']:.3f} | {x['cl_alpha_to_match_teper']:.2f} |"
        )


if __name__ == "__main__":
    main()
