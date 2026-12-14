"""Twist between model sections: zero-lift angle of a washed-out tapered wing vs lifting line.

The canonical model's twist is linear in span between model sections
(docs/modules/geometry.md, "Lofting"). Wing: the planform of NACA TN 1270 wing 2.5-8-44.16
(span 4.572 m, root chord 0.812626 m, tip chord 0.32505 m, tip LE 0.121894 m aft), uncambered
NACA 0012 throughout, twist 0 at the root and −4.5° at the tip. Oracle: Glauert's lifting-line
solution written here (2π section slope, 80 terms, linear chord and twist), independent of the
adapters. Quantity: α_L0. Tolerance: 5 % of the oracle value (lifting line vs lifting surface on
aspect ratio 8; their lift-curve slopes differ by 3.7 % on this planform).

AVL interpolates section incidence through chord projections (amake.f), not linearly, so the AVL
adapter's two-section translation carries less washout than the model: strict xfail, issue #176.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

SPAN, C_ROOT, C_TIP, X_TIP, TWIST_TIP_DEG = 4.572, 0.812626, 0.32505, 0.121894, -4.5
AREA = 0.5 * (C_ROOT + C_TIP) * SPAN
REL_TOL = 0.05


def lifting_line_alpha_l0_deg(n_terms: int = 80) -> float:
    """Glauert monoplane equation, collocation at θ_j; twist ε(η) = ε_tip·|η|, chord linear."""
    th = np.linspace(0.0, math.pi, n_terms + 2)[1:-1]
    eta = np.abs(np.cos(th))
    c = C_ROOT + (C_TIP - C_ROOT) * eta
    eps = math.radians(TWIST_TIP_DEG) * eta
    n = np.arange(1, n_terms + 1)
    m = np.sin(np.outer(th, n)) * (4.0 * SPAN / (2.0 * math.pi * c)[:, None]
                                   + n[None, :] / np.sin(th)[:, None])

    def cl(alpha: float) -> float:
        return math.pi * SPAN**2 / AREA * float(np.linalg.solve(m, alpha + eps)[0])

    c0, c1 = cl(0.0), cl(math.radians(1.0))
    return -c0 / (c1 - c0)


def test_lifting_line_oracle_self_checks():
    # untwisted elliptic-like sanity: zero twist gives α_L0 = 0; the washout result is positive
    # and below the tip twist magnitude, near the chord-weighted mean twist 4.5·0.3/0.7 = 1.93°
    a0 = lifting_line_alpha_l0_deg()
    assert 0.0 < a0 < 4.5
    assert abs(a0 - 4.5 * 0.3 / 0.7) < 0.1
    assert abs(a0 - lifting_line_alpha_l0_deg(160)) < 1e-3  # converged in the number of terms


def _aircraft():
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates

    from aeroforge.model import load_aircraft

    xy = np.asarray(get_NACA_coordinates(max_camber=0.0, camber_loc=0.4, thickness=0.12,
                                         n_points_per_side=100))
    af = {"coordinates": [[float(x), float(y)] for x, y in xy]}
    secs = [{"leading_edge": [0.0, 0.0, 0.0], "chord": C_ROOT, "twist": 0.0, "airfoil": "a"},
            {"leading_edge": [X_TIP, SPAN / 2, 0.0], "chord": C_TIP,
             "twist": math.radians(TWIST_TIP_DEG), "airfoil": "a"}]
    mac = 2.0 / 3.0 * C_ROOT * (1 + C_TIP / C_ROOT + (C_TIP / C_ROOT) ** 2) / (1 + C_TIP / C_ROOT)
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "twist-oracle", "data_status": "public_reference",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {"wing": {"role": "main_wing", "symmetric": True, "sections": secs}},
                     "reference": {"area": AREA, "span": SPAN, "chord": mac,
                                   "moment_reference": [0.25 * C_ROOT, 0.0, 0.0]}},
        "airfoils": {"a": af}})


def _alpha_l0(adapter_id: str, settings: dict) -> float:
    from aeroforge.solvers import default_registry, execute

    a = (0.0, 4.0)
    o = execute(default_registry().get(adapter_id),
                {"aircraft": _aircraft(), "moment_ref_struct": [0.25 * C_ROOT, 0.0, 0.0]},
                {"conditions": [{"velocity": 30.0, "alpha": math.radians(x)} for x in a],
                 **settings})
    cl = np.asarray(o["CL"], float)
    return a[0] - cl[0] * (a[1] - a[0]) / (cl[1] - cl[0])


@pytest.mark.oracle
def test_asb_vlm_twisted_tapered_wing_alpha_l0_matches_lifting_line():
    ref = lifting_line_alpha_l0_deg()
    got = _alpha_l0("asb.vlm", {})
    assert abs(got / ref - 1.0) <= REL_TOL, (got, ref)


@pytest.mark.oracle
@pytest.mark.xfail(strict=True, reason="issue #176: AVL sets strip incidence from interpolated "
                   "chord projections, so the two-section translation has less washout than the "
                   "model's linear twist (alpha_L0 +1.25 vs lifting line +1.91 deg)")
def test_avl_twisted_tapered_wing_alpha_l0_matches_lifting_line():
    from aeroforge.solvers.aero.avl import AvlAdapter

    if not AvlAdapter().detect().available:
        pytest.skip("AVL binary not built: run scripts/build_avl.sh")
    ref = lifting_line_alpha_l0_deg()
    got = _alpha_l0("avl", {"derivatives": False, "strips": False, "hinge_moments": False})
    assert abs(got / ref - 1.0) <= REL_TOL, (got, ref)
