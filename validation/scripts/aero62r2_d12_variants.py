# Study script for #62 round 2 (branch fix/avl-xfoil-accuracy). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62r2_d12_variants.py OUT.json
# Criteria: validation/reports/aero62-r2-preregistration.md §1 (committed before this script).
"""D12: chordwise convergence of asb.vlm variants V1-V4 on W0/W1/W2 (spanwise 4 and 16).

V1 AeroSandbox (cosine, panel-diagonal normal); V2 uniform spacing; V3 cosine with the normal
rotated to the camber slope at the collocation point (``asb3d._camber_bc_angles``); V4 uniform
and the V3 normal. The variants are injected by replacing the adapter's lean VLM class for the
study only; everything else (translation, forces, coefficients) is the adapter's.
"""
import json
import math
import sys

import numpy as np

sys.path.insert(0, "tests")
from verify_avl_xfoil_r2_crossval import FC, REF, doc

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import asb3d
from aeroforge.solvers.registry import default_registry

BASE = asb3d.lean_vortex_lattice_class()
MODE = {"spacing": "cosine", "normal": "panel"}


class Variant(BASE):
    def __init__(self, *a, **k):
        import aerosandbox.numpy as anp
        k["chordwise_spacing_function"] = (anp.cosspace if MODE["spacing"] == "cosine"
                                           else anp.linspace)
        super().__init__(*a, **k)

    def run(self):
        res = super().run()
        if MODE["normal"] == "panel":
            return res
        # V3/V4: re-solve with the normal normal to the camber slope at the collocation point
        delta = asb3d._camber_bc_angles(self)
        nn = self.normal_directions
        fl, bl, fr, br = (self.front_left_vertices, self.back_left_vertices,
                          self.front_right_vertices, self.back_right_vertices)
        chat = 0.5 * ((bl - fl) + (br - fr))
        chat -= np.sum(chat * nn, axis=1)[:, None] * nn
        chat /= np.linalg.norm(chat, axis=1)[:, None]
        n2 = np.cos(delta)[:, None] * nn - np.sin(delta)[:, None] * chat
        self.normal_directions = n2
        import scipy.linalg as sla
        colloc = self.collocation_points
        n = len(colloc)
        aic = np.empty((n, n))
        for rows, u, v, w in asb3d._blocked_kernel(self, colloc, 1.0, reduce=False):
            aic[rows] = (u * n2[rows, 0:1] + v * n2[rows, 1:2] + w * n2[rows, 2:3])
        self._aic_norm1 = float(np.abs(aic).sum(axis=0).max())
        self._lu = sla.lu_factor(aic, overwrite_a=True, check_finite=False)
        rhs = -np.sum(self.freestream_velocities * n2, axis=1)
        self.vortex_strengths = sla.lu_solve(self._lu, rhs, check_finite=False)
        centers, legs = self.vortex_centers, self.vortex_bound_leg
        opp = self.op_point
        vfs = self.steady_freestream_velocity
        v_ind = asb3d._blocked_kernel(self, centers, self.vortex_strengths.reshape(1, -1),
                                      reduce=True)
        v_c = v_ind + np.add(vfs.reshape(1, -1),
                             opp.compute_rotation_velocity_geometry_axes(centers))
        forces = (opp.atmosphere.density() * np.cross(v_c, legs, axis=1)
                  * self.vortex_strengths.reshape(-1, 1))
        moments = np.cross(np.add(centers, -np.array(self.xyz_ref).reshape(1, -1)), forces)
        fg, mg = forces.sum(axis=0), moments.sum(axis=0)
        fb = opp.convert_axes(*fg, from_axes="geometry", to_axes="body")
        fw = opp.convert_axes(*fb, from_axes="body", to_axes="wind")
        mb = opp.convert_axes(*mg, from_axes="geometry", to_axes="body")
        mw = opp.convert_axes(*mb, from_axes="body", to_axes="wind")
        self.forces_geometry, self.moments_geometry = forces, moments
        q = opp.dynamic_pressure()
        s, b, c = self.airplane.s_ref, self.airplane.b_ref, self.airplane.c_ref
        lift, drag, side = -fw[2], -fw[0], fw[1]
        return {"F_g": fg, "F_b": fb, "F_w": fw, "M_g": mg, "M_b": mb, "M_w": mw,
                "L": lift, "D": drag, "Y": side, "l_b": mb[0], "m_b": mb[1], "n_b": mb[2],
                "CL": lift / q / s, "CD": drag / q / s, "CY": side / q / s,
                "Cl": mb[0] / q / s / b, "Cm": mb[1] / q / s / c, "Cn": mb[2] / q / s / b}


asb3d.lean_vortex_lattice_class = lambda: Variant  # study-only injection
VLM = default_registry().get("asb.vlm")
VARIANTS = {"V1": ("cosine", "panel"), "V2": ("uniform", "panel"),
            "V3": ("cosine", "colloc"), "V4": ("uniform", "colloc")}


def fine_2412():
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates
    xy = get_NACA_coordinates(max_camber=0.02, camber_loc=0.4, thickness=0.12,
                              n_points_per_side=2000)
    ac = doc(tail=False, fin=False, taper=False)
    d = {"schema_version": 1,
         "meta": {"name": "TEST-ONLY D12 fine ordinates", "data_status": "test_fixture",
                  "vehicle_class": "fixed_wing"},
         "geometry": {"wings": {"wing": {"role": "main_wing", "symmetric": True, "sections": [
             {"leading_edge": list(s.leading_edge), "chord": s.chord, "airfoil": "f"}
             for s in ac.geometry.wings["wing"].sections]}}, "reference": REF},
         "airfoils": {"f": {"coordinates": [[float(x), float(y)] for x, y in xy]}}}
    return load_aircraft(d)


def run(ac, c, s):
    o = execute(VLM, ac, {"conditions": FC, "derivatives": False,
                          "options": {"chordwise_resolution": c, "spanwise_resolution": s}})
    return {"CL": float(o["CL"][0]), "Cm": float(o["Cm"][0]),
            "flags": sorted({f.code for f in o.flags})}


def order(f, n):
    a, b, c = f[n // 2], f[n], f[2 * n]
    d1, d2 = a - b, b - c
    return math.log2(abs(d1) / abs(d2)) if d1 and d2 else float("nan")


def limit(f):
    d1, d2 = f[16] - f[32], f[32] - f[64]
    p = math.log2(d1 / d2) if d1 * d2 > 0 else float("nan")
    if not (0.5 <= p <= 4):
        p = 1.0
    return f[64] - d2 / (2**p - 1), p


WINGS = {"W1": lambda: doc(tail=False, fin=False, taper=False),
         "W2": lambda: doc(tail=False, fin=False),
         "W0": lambda: doc(tail=False, fin=False, taper=False, wing_af="n0012")}
out = {"raw": {}, "summary": {}}
for vname, (sp, nm) in VARIANTS.items():
    MODE.update(spacing=sp, normal=nm)
    for wname, mk in WINGS.items():
        ac = mk()
        for s in (4, 16):
            key = f"{vname}/{wname}/s{s}"
            f = {}
            for c in (4, 8, 10, 16, 32, 64):
                r = run(ac, c, s)
                f[c] = r
                print(key, c, r, flush=True)
            cl = {c: v["CL"] for c, v in f.items()}
            cm = {c: v["Cm"] for c, v in f.items()}
            lim, plim = limit(cl)
            out["raw"][key] = {str(c): v for c, v in f.items()}
            out["summary"][key] = {
                "p_CL": {n: order(cl, n) for n in (8, 16, 32)},
                "p_Cm": {n: order(cm, n) for n in (8, 16, 32)},
                "CL_16_32_rel": cl[32] / cl[16] - 1.0,
                "CL_inf": lim, "p_used_for_limit": plim,
                "CL10_rel_err": (cl[10] - lim) / lim}
            json.dump(out, open(sys.argv[1], "w"), indent=1)
# geometry-representation control (diagnostic only)
ctrl = {}
fine = fine_2412()
for vname in ("V1", "V3"):
    MODE.update(spacing=VARIANTS[vname][0], normal=VARIANTS[vname][1])
    for label, ac in (("default_200", doc(tail=False, fin=False, taper=False)),
                      ("fine_2000", fine)):
        for c in (16, 32, 64, 128):
            r = run(ac, c, 4)
            ctrl[f"{vname}/{label}/c{c}"] = r
            print("control", vname, label, c, r, flush=True)
out["geometry_control_s4"] = ctrl
json.dump(out, open(sys.argv[1], "w"), indent=1)
