"""JSBSim cross-validation of the AeroForge 6-DOF (T18).

Pre-registration, matched assumptions and tolerance rules: ``validation/reports/jsbsim-crossval.md``
Part A. This module implements exactly those cases; the report's Part B is produced from its
output. JSBSim is an oracle: this module is never imported by ``python/aeroforge``.

Run all cases and write ``validation/results/jsbsim-crossval.json``::

    uv run python validation/scripts/jsbsim_crossval.py

Conventions (AeroForge, docs/conventions.md): SI, radians, NED tangent frame at the initial
point, body FRD axes, Hamilton scalar-first body→NED quaternion. JSBSim runs in its own English
units. Every conversion below uses exact factors.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import sys
import tempfile
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge import dynamics as af

# --------------------------------------------------------------------------------------------
# Units (exact). 1 ft = 0.3048 m (international foot); 1 lb = 0.45359237 kg; g0 = 9.80665 m/s².
# 1 slug = 1 lbf·s²/ft = 0.45359237 kg × 9.80665 / 0.3048.
# --------------------------------------------------------------------------------------------
FT = 0.3048
IN = FT / 12.0
SLUG = 0.45359237 * 9.80665 / 0.3048
LBF = SLUG * FT  # N, = slug·ft/s²
G0 = 9.80665
#: JSBSim's own lb→slug constant (src/FGJSBBase.h ``slugtolb = 32.174049``). The harness writes
#: weights as m_slug × this value, so JSBSim's mass equals m_slug up to round-off.
JSB_SLUGTOLB = 32.174049
SLUG_FT2 = SLUG * FT * FT  # kg·m²
LBF_FT = LBF * FT  # N·m
SLUG_FT3 = SLUG / FT**3  # kg/m³

#: Flat-matched planet radius (pre-registration A.2).
R_FLAT = 1.0e10
#: US76 r0 (m), the radius of AeroForge's ``inverse_square`` gravity.
R0_US76 = 6_356_766.0

#: JSBSim integrator ids (src/models/FGPropagate.h ``eIntegrateType``).
JSB_AB4 = 5
#: (rotational rate, translational rate, rotational position, translational position)
JSB_INTEGRATORS_AB4 = (JSB_AB4, JSB_AB4, JSB_AB4, JSB_AB4)
# ``integrators=None`` leaves JSBSim 1.3.3's defaults (Euler, AB2, Euler, AB3).

OUT_DT = 0.02
AF_LADDER = (0.02, 0.01, 0.005)
JSB_LADDER = (1 / 250, 1 / 500, 1 / 1000)

GROUPS = ("pos", "vel", "att", "rate")
#: Round-off floors ε_g (A.4), plus 1e-12 × the group's maximum magnitude.
FLOORS = {"pos": 1e-6, "vel": 1e-9, "att": 1e-10, "rate": 1e-10}
CAPS_TIGHT = {"pos": 1e-3, "vel": 1e-4, "att": 1e-6, "rate": 1e-6}
CAPS_AIRCRAFT = {"pos": 1e-2, "vel": 1e-3, "att": 1e-5, "rate": 1e-5}


# --------------------------------------------------------------------------------------------
# Rotations
# --------------------------------------------------------------------------------------------
def rx(a: float) -> np.ndarray:
    """Active rotation about x by ``a`` rad."""
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=float)


def ry(a: float) -> np.ndarray:
    """Active rotation about y by ``a`` rad."""
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=float)


def rz(a: float) -> np.ndarray:
    """Active rotation about z by ``a`` rad."""
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=float)


def c_nb_from_euler(phi: float, theta: float, psi: float) -> np.ndarray:
    """Body→NED DCM for 3-2-1 Euler angles (ψ about z, θ about y, φ about x)."""
    return rz(psi) @ ry(theta) @ rx(phi)


def c_nb_from_quat(q: np.ndarray) -> np.ndarray:
    """Body→NED DCM from a Hamilton scalar-first quaternion (normalised first)."""
    q0, q1, q2, q3 = np.asarray(q, dtype=float) / np.linalg.norm(q)
    return np.array(
        [
            [q0 * q0 + q1 * q1 - q2 * q2 - q3 * q3, 2 * (q1 * q2 - q0 * q3), 2 * (q1 * q3 + q0 * q2)],
            [2 * (q1 * q2 + q0 * q3), q0 * q0 - q1 * q1 + q2 * q2 - q3 * q3, 2 * (q2 * q3 - q0 * q1)],
            [2 * (q1 * q3 - q0 * q2), 2 * (q2 * q3 + q0 * q1), q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3],
        ]
    )


def quat_from_c_nb(c: np.ndarray) -> np.ndarray:
    """Hamilton scalar-first body→NED quaternion from a DCM (Shepperd's method), q0 ≥ 0."""
    tr = np.trace(c)
    cands = [tr, c[0, 0], c[1, 1], c[2, 2]]
    i = int(np.argmax(cands))
    if i == 0:
        q0 = 0.5 * math.sqrt(1 + tr)
        q = [q0, (c[2, 1] - c[1, 2]) / (4 * q0), (c[0, 2] - c[2, 0]) / (4 * q0),
             (c[1, 0] - c[0, 1]) / (4 * q0)]
    elif i == 1:
        q1 = 0.5 * math.sqrt(1 + 2 * c[0, 0] - tr)
        q = [(c[2, 1] - c[1, 2]) / (4 * q1), q1, (c[0, 1] + c[1, 0]) / (4 * q1),
             (c[0, 2] + c[2, 0]) / (4 * q1)]
    elif i == 2:
        q2 = 0.5 * math.sqrt(1 + 2 * c[1, 1] - tr)
        q = [(c[0, 2] - c[2, 0]) / (4 * q2), (c[0, 1] + c[1, 0]) / (4 * q2), q2,
             (c[1, 2] + c[2, 1]) / (4 * q2)]
    else:
        q3 = 0.5 * math.sqrt(1 + 2 * c[2, 2] - tr)
        q = [(c[1, 0] - c[0, 1]) / (4 * q3), (c[0, 2] + c[2, 0]) / (4 * q3),
             (c[1, 2] + c[2, 1]) / (4 * q3), q3]
    qa = np.array(q)
    return qa if qa[0] >= 0 else -qa


def rotation_angle(c1: np.ndarray, c2: np.ndarray) -> float:
    """Angle (rad) of the rotation c1·c2ᵀ, accurate for small angles (atan2 of sin and cos)."""
    r = c1 @ c2.T
    v = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]]) / 2.0
    return math.atan2(float(np.linalg.norm(v)), (float(np.trace(r)) - 1.0) / 2.0)


def af_inertia(j: np.ndarray) -> dict[str, float]:
    """AeroForge inertia fields from a symmetric body tensor (J = [[Ixx, −Ixy, −Ixz], …])."""
    return {"ixx": j[0, 0], "iyy": j[1, 1], "izz": j[2, 2], "ixy": -j[0, 1], "ixz": -j[0, 2],
            "iyz": -j[1, 2]}


# --------------------------------------------------------------------------------------------
# Trajectory container and metrics
# --------------------------------------------------------------------------------------------
@dataclass
class Traj:
    """State history on the output grid, AeroForge conventions (SI)."""

    t: np.ndarray  # (n,)
    p: np.ndarray  # (n, 3) NED position, m
    v: np.ndarray  # (n, 3) body velocity, m/s
    c: np.ndarray  # (n, 3, 3) body→NED DCM
    w: np.ndarray  # (n, 3) body rates, rad/s
    extra: dict[str, np.ndarray] = field(default_factory=dict)

    def sample(self, times: np.ndarray) -> Traj:
        """Rows at the given times (each must be on this trajectory's grid to 1e-9 s)."""
        idx = np.searchsorted(self.t, times - 1e-9)
        if np.any(idx >= len(self.t)) or np.max(np.abs(self.t[idx] - times)) > 1e-9:
            raise ValueError("requested times are not on the trajectory grid")
        return Traj(self.t[idx], self.p[idx], self.v[idx], self.c[idx], self.w[idx],
                    {k: v[idx] for k, v in self.extra.items()})


def group_errors(a: Traj, b: Traj) -> dict[str, np.ndarray]:
    """Per-time group errors |Δ| (pos, vel, rates) and the attitude angle (A.4)."""
    att = np.array([rotation_angle(x, y) for x, y in zip(a.c, b.c, strict=True)])
    return {
        "pos": np.linalg.norm(a.p - b.p, axis=1),
        "vel": np.linalg.norm(a.v - b.v, axis=1),
        "att": att,
        "rate": np.linalg.norm(a.w - b.w, axis=1),
    }


def group_scale(tr: Traj) -> dict[str, float]:
    """Maximum magnitude of each group (for the relative round-off floor)."""
    return {
        "pos": float(np.max(np.linalg.norm(tr.p, axis=1))),
        "vel": float(np.max(np.linalg.norm(tr.v, axis=1))),
        "att": math.pi,
        "rate": float(np.max(np.linalg.norm(tr.w, axis=1))),
    }


def richardson(ladder: list[Traj], p_nom: float, grid: np.ndarray) -> dict[str, dict[str, float]]:
    """Measured error of the finest solution of a 3-level ladder (pre-registration A.4).

    D1 = max|x_h − x_{h/2}|, D2 = max|x_{h/2} − x_{h/4}|, p = log2(D1/D2) clipped to
    [1, p_nom] (p = 1 if D2 is at round-off, i.e. ≤ the group floor), E = D2/(2^p − 1).
    """
    a, b, c = (tr.sample(grid) for tr in ladder)
    d1 = {k: float(np.max(v)) for k, v in group_errors(a, b).items()}
    d2 = {k: float(np.max(v)) for k, v in group_errors(b, c).items()}
    out = {}
    for g in GROUPS:
        if d2[g] <= FLOORS[g] or d1[g] <= 0.0:
            p = 1.0
        else:
            p = min(max(math.log2(d1[g] / d2[g]), 1.0), p_nom)
        out[g] = {"D1": d1[g], "D2": d2[g], "p_obs": (math.log2(d1[g] / d2[g])
                  if d1[g] > 0 and d2[g] > 0 else float("nan")), "p": p,
                  "E": d2[g] / (2.0**p - 1.0)}
    return out


def tolerance(err_terms: list[dict[str, float]], scale: dict[str, float]) -> dict[str, float]:
    """tol_g = 3·ΣE_g + ε_g + 1e-12·scale_g (A.4)."""
    return {g: 3.0 * sum(e[g] for e in err_terms) + FLOORS[g] + 1e-12 * scale[g] for g in GROUPS}


def compare(a: Traj, b: Traj, grid: np.ndarray) -> dict[str, dict[str, float]]:
    """e_max and e_rms per group on the grid."""
    e = group_errors(a.sample(grid), b.sample(grid))
    return {g: {"max": float(np.max(v)), "rms": float(np.sqrt(np.mean(v**2)))} for g, v in e.items()}


def verdict(cmp: dict, tol: dict, caps: dict | None) -> dict[str, Any]:
    """Pre-registered verdict: agreement (e ≤ tol and tol ≤ cap), inconclusive, or fail."""
    per = {}
    for g in GROUPS:
        ok = cmp[g]["max"] <= tol[g]
        sharp = caps is None or tol[g] <= caps[g]
        per[g] = "pass" if ok and sharp else ("inconclusive" if ok else "fail")
    states = set(per.values())
    overall = "fail" if "fail" in states else ("inconclusive" if "inconclusive" in states
                                               else "pass")
    return {"per_group": per, "overall": overall}


# --------------------------------------------------------------------------------------------
# JSBSim side
# --------------------------------------------------------------------------------------------
def _n(x: float) -> str:
    """Shortest round-trip decimal of a float (numpy scalars included) for JSBSim XML."""
    return repr(float(x))


def _loc(tag: str, xyz_struct_m: np.ndarray, name: str | None = None) -> str:
    n = f' name="{name}"' if name else ""
    x, y, z = (float(v) / IN for v in xyz_struct_m)
    return (f'<{tag}{n} unit="IN"><x>{_n(x)}</x><y>{_n(y)}</y><z>{_n(z)}</z></{tag}>')


@dataclass
class Planet:
    """JSBSim ``<planet>``: sphere of radius ``radius`` m, no rotation, J2 = 0, GM (m³/s²).

    ``None`` fields mean "JSBSim default" (the real WGS-84 Earth, case c3).
    """

    radius: float | None
    gm: float | None
    gravity_model: int  # 0 = central GM/r², 1 = WGS-84 J2

    def xml(self) -> str:
        if self.radius is None:
            return ""
        a = self.radius / FT
        gm = self.gm / FT**3
        return (
            '<planet name="aeroforge-matched">'
            f'<semimajor_axis unit="FT">{_n(a)}</semimajor_axis>'
            f'<semiminor_axis unit="FT">{_n(a)}</semiminor_axis>'
            '<rotation_rate unit="RAD/SEC">0.0</rotation_rate>'
            f'<GM unit="FT3/SEC2">{_n(gm)}</GM><J2>0.0</J2></planet>'
        )


def flat_planet(h0: float, radius: float = R_FLAT) -> Planet:
    """Flat-matched planet P_flat (A.2): |g| = g0 at the initial altitude ``h0``."""
    return Planet(radius=radius, gm=G0 * (radius + h0) ** 2, gravity_model=0)


def spherical_planet() -> Planet:
    """P_sph (A.2): radius US76 r0, GM = g0·r0² (AeroForge ``inverse_square``)."""
    return Planet(radius=R0_US76, gm=G0 * R0_US76**2, gravity_model=0)


REAL_EARTH = Planet(radius=None, gm=None, gravity_model=1)


@dataclass
class Body:
    """Rigid body shared by both tools (SI, AeroForge conventions)."""

    mass: float
    j_body: np.ndarray
    cg_struct: np.ndarray = field(default_factory=lambda: np.zeros(3))
    #: constant body-frame force (N) at the CG and moment (N·m)
    force_b: np.ndarray = field(default_factory=lambda: np.zeros(3))
    moment_b: np.ndarray = field(default_factory=lambda: np.zeros(3))


def jsb_mass_xml(body: Body) -> str:
    """``<mass_balance>`` with the inertia mapping of A.1 item 5 (negated products, default)."""
    j = body.j_body / SLUG_FT2
    ai = af_inertia(j)
    # JSBSim default (negated_crossproduct_inertia = true) builds
    # [[ixx, -ixy, ixz], [-ixy, iyy, -iyz], [ixz, -iyz, izz]]; AeroForge's tensor is
    # [[Ixx, -Ixy, -Ixz], ...]  ⇒  ixy = Ixy, ixz = -Ixz, iyz = Iyz.
    w_lbs = (body.mass / SLUG) * JSB_SLUGTOLB
    return (
        "<mass_balance>"
        f'<ixx unit="SLUG*FT2">{_n(ai["ixx"])}</ixx><iyy unit="SLUG*FT2">{_n(ai["iyy"])}</iyy>'
        f'<izz unit="SLUG*FT2">{_n(ai["izz"])}</izz><ixy unit="SLUG*FT2">{_n(ai["ixy"])}</ixy>'
        f'<ixz unit="SLUG*FT2">{_n(-ai["ixz"])}</ixz><iyz unit="SLUG*FT2">{_n(ai["iyz"])}</iyz>'
        f'<emptywt unit="LBS">{_n(w_lbs)}</emptywt>{_loc("location", body.cg_struct, "CG")}'
        "</mass_balance>"
    )


def jsb_external_xml(body: Body, extra: str = "") -> str:
    """Constant body force/moment as JSBSim external reactions at the CG (BODY frame)."""
    parts = []
    fm = float(np.linalg.norm(body.force_b))
    if fm > 0:
        d = body.force_b / fm
        parts.append(
            '<force name="af_force" frame="BODY">'
            f"<function><value>{_n(fm / LBF)}</value></function>"
            f'{_loc("location", body.cg_struct)}'
            f"<direction><x>{_n(d[0])}</x><y>{_n(d[1])}</y><z>{_n(d[2])}</z></direction></force>"
        )
    mm = float(np.linalg.norm(body.moment_b))
    if mm > 0:
        d = body.moment_b / mm
        parts.append(
            '<moment name="af_moment" frame="BODY">'
            f"<function><value>{_n(mm / LBF_FT)}</value></function>"
            f"<direction><x>{_n(d[0])}</x><y>{_n(d[1])}</y><z>{_n(d[2])}</z></direction></moment>"
        )
    body_xml = "".join(parts) + extra
    return f"<external_reactions>{body_xml}</external_reactions>" if body_xml else ""


NO_AERO_XML = ('<aerodynamics><axis name="X"/><axis name="Y"/><axis name="Z"/>'
               '<axis name="ROLL"/><axis name="PITCH"/><axis name="YAW"/></aerodynamics>')


def jsb_aircraft_xml(name: str, body: Body, planet: Planet, *, metrics: dict | None = None,
                     aero_xml: str = "", external_extra: str = "") -> str:
    """Complete JSBSim ``fdm_config``. ``metrics``: S (m²), b (m), cbar (m), mrp_struct (m)."""
    m = metrics or {"S": 1.0, "b": 1.0, "cbar": 1.0, "mrp_struct": body.cg_struct}
    return (
        '<?xml version="1.0"?>'
        f'<fdm_config name="{name}" version="2.0" release="ALPHA">'
        "<fileheader><author>AeroForge T18 harness</author>"
        "<description>Generated test body for the JSBSim cross-validation</description>"
        "</fileheader>"
        "<metrics>"
        f'<wingarea unit="FT2">{_n(m["S"] / FT**2)}</wingarea>'
        f'<wingspan unit="FT">{_n(m["b"] / FT)}</wingspan>'
        f'<chord unit="FT">{_n(m["cbar"] / FT)}</chord>'
        f'{_loc("location", np.asarray(m["mrp_struct"]), "AERORP")}'
        "</metrics>"
        f"{jsb_mass_xml(body)}"
        "<ground_reactions></ground_reactions>"  # no contacts: free flight only
        f"{planet.xml()}"
        # JSBSim needs an axis system even without aerodynamics: empty body axes = zero force.
        f"{aero_xml or NO_AERO_XML}"
        f"{jsb_external_xml(body, external_extra)}"
        "</fdm_config>"
    )


@dataclass
class Initial:
    """Initial state shared by both tools."""

    h0: float
    euler: tuple[float, float, float] = (0.0, 0.0, 0.0)
    v_b: tuple[float, float, float] = (0.0, 0.0, 0.0)
    w_b: tuple[float, float, float] = (0.0, 0.0, 0.0)
    lat_geod_deg: float = 0.0
    #: explicit body→NED DCM (overrides ``euler`` for AeroForge and JSBSim alike)
    c_nb: np.ndarray | None = None

    def dcm(self) -> np.ndarray:
        return self.c_nb if self.c_nb is not None else c_nb_from_euler(*self.euler)

    def euler_angles(self) -> tuple[float, float, float]:
        c = self.dcm()
        theta = -math.asin(max(-1.0, min(1.0, c[2, 0])))
        phi = math.atan2(c[2, 1], c[2, 2])
        psi = math.atan2(c[1, 0], c[0, 0])
        return phi, theta, psi


@contextlib.contextmanager
def _quiet_fds():
    """Silence C/C++ output on fds 1 and 2 (JSBSim's load-factor division-by-zero warnings
    when GM = 0, src/models/FGAuxiliary.cpp ``vNcg = vBodyAccel/StandardGravity``)."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, 1)
        os.dup2(null, 2)
        yield
    finally:
        # flush C stdio buffers while still redirected (Windows: no dlopen(None); the C
        # runtime every current MSVC build shares is the Universal CRT, ucrtbase)
        libc = ctypes.CDLL("ucrtbase") if os.name == "nt" else ctypes.CDLL(None)
        libc.fflush(None)
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for fd in (*saved, null):
            os.close(fd)


def run_jsbsim(xml: str, planet: Planet, ini: Initial, h: float, duration: float, *,
               integrators: tuple[int, int, int, int] | None = JSB_INTEGRATORS_AB4,
               inputs: Callable[[float], dict[str, float]] | None = None,
               record: tuple[str, ...] = (), out_dt: float = OUT_DT,
               check_ic: bool = True, quiet: bool = False) -> Traj:
    """Run one JSBSim simulation and return the state on the output grid (SI, A.2 frame).

    ``inputs(t)`` returns property values that must hold at state time ``t``; they are set
    before the frame that computes the forces at ``t`` (src/FGFDMExec.cpp ``Run``: propagate,
    then the force models at the new state).
    """
    if quiet:
        with _quiet_fds():
            return run_jsbsim(xml, planet, ini, h, duration, integrators=integrators,
                              inputs=inputs, record=record, out_dt=out_dt, check_ic=check_ic)
    import jsbsim  # oracle: imported only when used

    with tempfile.TemporaryDirectory(prefix="af-jsbsim-") as tmp, warnings.catch_warnings():
        # JSBSim 1.3.3's Python binding returns np.matrix from get_Tec2b/get_Tl2b.
        warnings.filterwarnings("ignore", "the matrix subclass", PendingDeprecationWarning)
        root = Path(tmp)
        (root / "aircraft" / "afbody").mkdir(parents=True)
        (root / "engine").mkdir()
        (root / "systems").mkdir()
        (root / "aircraft" / "afbody" / "afbody.xml").write_text(xml)
        jsbsim.FGJSBBase().debug_lvl = 0  # no start-up banner
        fdm = jsbsim.FGFDMExec(str(root), None)
        fdm.set_debug_level(0)
        if not fdm.load_model("afbody"):
            raise RuntimeError("JSBSim failed to load the generated model")
        fdm["simulation/gravity-model"] = planet.gravity_model
        if integrators is not None:
            for prop, val in zip(
                ("rate/rotational", "rate/translational", "position/rotational",
                 "position/translational"), integrators, strict=True):
                fdm[f"simulation/integrator/{prop}"] = val
        phi, theta, psi = ini.euler_angles()
        fdm["ic/lat-geod-deg"] = ini.lat_geod_deg
        fdm["ic/long-gc-deg"] = 0.0
        fdm["ic/h-sl-ft"] = ini.h0 / FT
        # Attitude first: FGInitialCondition keeps the local-frame velocity when the attitude
        # changes, so body velocities and rates are set afterwards.
        fdm["ic/phi-rad"], fdm["ic/theta-rad"], fdm["ic/psi-true-rad"] = phi, theta, psi
        for k, v in zip(("u", "v", "w"), ini.v_b, strict=True):
            fdm[f"ic/{k}-fps"] = v / FT
        for k, v in zip(("p", "q", "r"), ini.w_b, strict=True):
            fdm[f"ic/{k}-rad_sec"] = v
        fdm.set_dt(h)
        if inputs is not None:
            for k, v in inputs(0.0).items():
                fdm[k] = v
        if not fdm.run_ic():
            raise RuntimeError("JSBSim run_ic failed")
        if integrators is not None:
            got = tuple(int(fdm[f"simulation/integrator/{p}"]) for p in (
                "rate/rotational", "rate/translational", "position/rotational",
                "position/translational"))
            if got != integrators:
                raise RuntimeError(f"JSBSim integrators not applied: {got}")
        prop = fdm.get_propagate()
        tec2b0 = np.asarray(prop.get_Tec2b())
        tl2b0 = np.asarray(prop.get_Tl2b())
        c_ne = (tec2b0.T @ tl2b0).T  # ECEF→NED of the initial local frame (Tl2ec(0)ᵀ)
        r0 = np.array([fdm[f"position/ecef-{a}-ft"] for a in "xyz"]) * FT
        if check_ic:
            c_bn0 = tec2b0 @ c_ne.T
            v0 = np.array([fdm[f"velocities/{a}-fps"] for a in "uvw"]) * FT
            w0 = np.array([fdm[f"velocities/{a}-rad_sec"] for a in "pqr"])
            errs = (rotation_angle(c_bn0.T, ini.dcm()), float(np.max(np.abs(v0 - ini.v_b))),
                    float(np.max(np.abs(w0 - ini.w_b))),
                    abs(fdm["position/h-sl-ft"] * FT - ini.h0))
            if max(errs[:3]) > 1e-12 * max(1.0, float(np.max(np.abs(ini.v_b)))) or errs[3] > 1e-6:
                raise RuntimeError(f"JSBSim initial condition not reproduced: {errs}")
        k_out = round(out_dt / h)
        n = round(duration / h)
        ts, ps, vs, cs, ws = [], [], [], [], []
        ex: dict[str, list[float]] = {k: [] for k in record}

        def grab(t: float) -> None:
            r = np.array([fdm[f"position/ecef-{a}-ft"] for a in "xyz"]) * FT
            ts.append(t)
            ps.append(c_ne @ (r - r0) + np.array([0.0, 0.0, -ini.h0]))
            vs.append(np.array([fdm[f"velocities/{a}-fps"] for a in "uvw"]) * FT)
            cs.append((np.asarray(prop.get_Tec2b()) @ c_ne.T).T)
            ws.append(np.array([fdm[f"velocities/{a}-rad_sec"] for a in "pqr"]))
            for k in record:
                ex[k].append(fdm[k])

        grab(0.0)
        for i in range(1, n + 1):
            t = i * h
            if inputs is not None:
                for k, v in inputs(t).items():
                    fdm[k] = v
            fdm.run()
            if i % k_out == 0:
                grab(t)
        return Traj(np.array(ts), np.array(ps), np.array(vs), np.array(cs), np.array(ws),
                    {k: np.array(v) for k, v in ex.items()})


# --------------------------------------------------------------------------------------------
# AeroForge side
# --------------------------------------------------------------------------------------------
def af_body_model(body: Body, name: str = "jsbsim-crossval-body") -> dict:
    """AeroForge model of a body with a constant body force and moment (A.3 a).

    The force is a constant-thrust engine at the CG along F̂; the moment is a zero-thrust
    engine with constant reaction torque along M̂ (docs/modules/dynamics.md §5:
    moment = r × F + Q·u_b).
    """
    engines = []

    def engine(eid: str, axis_b: np.ndarray, thrust: float, torque: float) -> dict:
        axis_s = np.array([-axis_b[0], axis_b[1], -axis_b[2]])  # body → structural (D = D⁻¹)
        return {
            "id": eid, "position_struct": list(map(float, body.cg_struct)),
            "thrust_axis_struct": list(map(float, axis_s)),
            "axes": {"throttle": [0.0, 1.0], "airspeed": [0.0], "altitude": [0.0]},
            "thrust": [thrust, thrust], "fuel_flow": [0.0, 0.0], "power_draw": [0.0, 0.0],
            "torque": [torque, torque],
        }

    fm = float(np.linalg.norm(body.force_b))
    if fm > 0:
        engines.append(engine("force", body.force_b / fm, fm, 0.0))
    mm = float(np.linalg.norm(body.moment_b))
    if mm > 0:
        engines.append(engine("moment", body.moment_b / mm, 0.0, mm))
    model: dict[str, Any] = {
        "schema": "aeroforge.dynamics_model/1",
        "name": name,
        "mass": {"mass": body.mass, "cg_struct": list(map(float, body.cg_struct)),
                 "inertia": af_inertia(body.j_body)},
    }
    if engines:
        model["controls"] = [{"name": "throttle", "unit": "-", "min": 0.0, "max": 1.0,
                              "default": 1.0, "trim": "fixed"}]
        model["elements"] = [{
            "type": "propulsion_table",
            "table": {"schema": "aeroforge.propulsion_table/1", "engines": engines},
            "throttle_controls": {e["id"]: "throttle" for e in engines},
        }]
    return model


def af_state(ini: Initial) -> list[float]:
    """13-element AeroForge rigid-body state for an initial condition (position (0, 0, −h0))."""
    q = quat_from_c_nb(ini.dcm())
    return [0.0, 0.0, -ini.h0, *ini.v_b, *q, *ini.w_b]


def traj_from_telemetry(tel: af.Telemetry) -> Traj:
    """Trajectory from AeroForge telemetry."""
    ch = tel.channels
    q = np.stack([ch["q0"], ch["q1"], ch["q2"], ch["q3"]], axis=1)
    return Traj(
        np.asarray(ch["t"]),
        np.stack([ch["pN"], ch["pE"], ch["pD"]], axis=1),
        np.stack([ch["u"], ch["v"], ch["w"]], axis=1),
        np.array([c_nb_from_quat(x) for x in q]),
        np.stack([ch["p"], ch["q"], ch["r"]], axis=1),
        {k: np.asarray(v) for k, v in ch.items()},
    )


def run_af(model: dict, initial: dict, dt: float, duration: float, env: dict, *,
           inputs: dict | None = None, out_dt: float = OUT_DT) -> tuple[Traj, af.Telemetry]:
    """Run AeroForge with RK4 and return the trajectory on the output grid."""
    sc = {
        "initial": initial, "dt": dt, "duration": duration, "integrator": {"type": "rk4"},
        "environment": env, "output_every": round(out_dt / dt),
    }
    if inputs:
        sc["inputs"] = inputs
    tel = af.simulate(model, sc)
    return traj_from_telemetry(tel), tel


ENV_FLAT = {"atmosphere": {"type": "constant", "density": 0.0, "speed_of_sound": 340.0},
            "gravity": {"type": "constant"}}


# --------------------------------------------------------------------------------------------
# Generic ladder comparison
# --------------------------------------------------------------------------------------------
def ladder_af(run: Callable[[float], Traj]) -> list[Traj]:
    return [run(dt) for dt in AF_LADDER]


def ladder_jsb(run: Callable[[float], Traj],
               ladder: tuple[float, float, float] | None = None) -> list[Traj]:
    return [run(h) for h in (ladder or JSB_LADDER)]


def grid_for(duration: float) -> np.ndarray:
    return np.round(np.arange(0.0, duration + 1e-9, OUT_DT), 12)


def agreement(name: str, af_l: list[Traj], js_l: list[Traj], grid: np.ndarray, *,
              js_planet_coarse: Traj | None, caps: dict | None,
              closed: Callable[[np.ndarray], Traj] | None = None,
              js_default: list[Traj] | None = None) -> dict[str, Any]:
    """Pre-registered comparison of the finest AeroForge and JSBSim solutions (A.4)."""
    e_af = richardson(af_l, 4.0, grid)
    e_js = richardson(js_l, 4.0, grid)
    af_f, js_f = af_l[-1].sample(grid), js_l[-1].sample(grid)
    if js_planet_coarse is not None:
        dp = group_errors(js_planet_coarse.sample(grid), js_f)
        e_pl = {g: float(np.max(v)) / 3.0 for g, v in dp.items()}
    else:
        e_pl = dict.fromkeys(GROUPS, 0.0)
    scale = group_scale(af_f)
    tol = tolerance([{g: e_af[g]["E"] for g in GROUPS}, {g: e_js[g]["E"] for g in GROUPS},
                     e_pl], scale)
    cmp = compare(af_f, js_f, grid)
    out: dict[str, Any] = {
        "case": name,
        "e_af": e_af, "e_jsb": e_js, "e_planet": e_pl, "tol": tol, "cmp": cmp,
        "verdict": verdict(cmp, tol, caps), "caps": caps,
    }
    if closed is not None:
        ref = closed(grid)
        for who, tr, errs in (("af", af_f, [{g: e_af[g]["E"] for g in GROUPS}]),
                              ("jsb", js_f, [{g: e_js[g]["E"] for g in GROUPS}, e_pl])):
            c = compare(tr, ref, grid)
            t = tolerance(errs, scale)
            out[f"closed_{who}"] = {"cmp": c, "tol": t, "verdict": verdict(c, t, caps)}
    if js_default is not None:
        out["e_jsb_default"] = richardson(js_default, 4.0, grid)
        out["cmp_jsb_default_vs_af"] = compare(af_f, js_default[-1].sample(grid), grid)
    return out


# --------------------------------------------------------------------------------------------
# Case (a): constant forces and moments
# --------------------------------------------------------------------------------------------
def case_a1() -> dict[str, Any]:
    """a1: point mass with a constant body force; parabola in NED (closed form)."""
    body = Body(mass=50.0, j_body=np.diag([4.0, 6.0, 8.0]),
                force_b=np.array([30.0, -20.0, 15.0]))
    ini = Initial(h0=1000.0, euler=(0.3, 0.2, -0.5), v_b=(20.0, 3.0, -4.0))
    dur = 10.0
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    af_l = ladder_af(lambda dt: run_af(model, st, dt, dur, ENV_FLAT)[0])
    pl = flat_planet(ini.h0)
    xml = jsb_aircraft_xml("afbody", body, pl)
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur))
    pl4 = flat_planet(ini.h0, R_FLAT / 4)
    js4 = run_jsbsim(jsb_aircraft_xml("afbody", body, pl4), pl4, ini, JSB_LADDER[-1], dur)
    js_def = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur, integrators=None))

    c_nb = ini.dcm()
    a_n = c_nb @ body.force_b / body.mass + np.array([0.0, 0.0, G0])
    v_n0 = c_nb @ np.array(ini.v_b)

    def closed(t: np.ndarray) -> Traj:
        p = np.array([0.0, 0.0, -ini.h0]) + np.outer(t, v_n0) + 0.5 * np.outer(t**2, a_n)
        vn = v_n0 + np.outer(t, a_n)
        return Traj(t, p, vn @ c_nb, np.repeat(c_nb[None], len(t), axis=0),
                    np.zeros((len(t), 3)))

    return agreement("a1", af_l, js_l, grid_for(dur), js_planet_coarse=js4, caps=CAPS_TIGHT,
                     closed=closed, js_default=js_def)


#: Principal inertia and orientation of the asymmetric body of a2 and b (A.3).
J_P = np.diag([2.0, 3.0, 4.5])
R_PB = rz(0.4) @ ry(-0.3) @ rx(0.25)
J_B = R_PB @ J_P @ R_PB.T


def case_a2() -> dict[str, Any]:
    """a2: constant moment along a principal axis of a non-diagonal tensor (closed form)."""
    e = R_PB[:, 2]
    m_mag, w0 = 0.8, 0.5
    body = Body(mass=10.0, j_body=J_B, moment_b=m_mag * e)
    ini = Initial(h0=10_000.0, euler=(0.1, -0.2, 0.3), w_b=tuple(w0 * e))
    dur = 10.0
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    af_l = ladder_af(lambda dt: run_af(model, st, dt, dur, ENV_FLAT)[0])
    pl = flat_planet(ini.h0)
    xml = jsb_aircraft_xml("afbody", body, pl)
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur))
    pl4 = flat_planet(ini.h0, R_FLAT / 4)
    js4 = run_jsbsim(jsb_aircraft_xml("afbody", body, pl4), pl4, ini, JSB_LADDER[-1], dur)
    js_def = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur, integrators=None))
    i_e = float(e @ J_B @ e)  # = 4.5 (principal moment about e)
    c0 = ini.dcm()

    def closed(t: np.ndarray) -> Traj:
        th = w0 * t + 0.5 * (m_mag / i_e) * t**2
        cs = []
        for a in th:
            # rotation by angle a about the body-fixed axis e (Rodrigues), applied body-side
            k = np.array([[0, -e[2], e[1]], [e[2], 0, -e[0]], [-e[1], e[0], 0]])
            r = np.eye(3) + math.sin(a) * k + (1 - math.cos(a)) * (k @ k)
            cs.append(c0 @ r)
        w = np.outer(w0 + (m_mag / i_e) * t, e)
        p = np.array([0.0, 0.0, -ini.h0]) + 0.5 * np.outer(t**2, [0.0, 0.0, G0])
        vn = np.outer(t, [0.0, 0.0, G0])
        cs_a = np.array(cs)
        v = np.einsum("nji,nj->ni", cs_a, vn)
        return Traj(t, p, v, cs_a, w)

    return agreement("a2", af_l, js_l, grid_for(dur), js_planet_coarse=js4, caps=CAPS_TIGHT,
                     closed=closed, js_default=js_def)


# --------------------------------------------------------------------------------------------
# Case (b): torque-free asymmetric body
# --------------------------------------------------------------------------------------------
def euler_free_closed_form(i_p: np.ndarray, w2: float, w3: float,
                           t: np.ndarray) -> np.ndarray:
    """Torque-free ω in principal axes (I1 < I2 < I3) for ω(0) = (0, w2, w3), w2, w3 > 0.

    Jacobi-elliptic solution of Euler's equations for M² > 2E·I2 (the derivation:
    ω1 = A1 cn τ, ω2 = A2 sn τ, ω3 = A3 dn τ with τ = λt + K(k) satisfies
    I1ω̇1 = (I2 − I3)ω2ω3 etc. because cn' = −sn dn, sn' = cn dn, dn' = −k² sn cn, given
    A1, A2, A3, λ, k below; the constants follow from E and M). The formula is not taken on
    trust: :func:`euler_residual` substitutes it into Euler's equations (A.3 b).
    """
    from scipy.special import ellipj, ellipk

    i1, i2, i3 = (float(x) for x in i_p)
    two_e = i2 * w2**2 + i3 * w3**2
    m2 = (i2 * w2) ** 2 + (i3 * w3) ** 2
    if not (i1 < i2 < i3 and m2 > two_e * i2):
        raise ValueError("closed form needs I1 < I2 < I3 and M² > 2E·I2")
    a1 = math.sqrt((two_e * i3 - m2) / (i1 * (i3 - i1)))
    a2 = math.sqrt((two_e * i3 - m2) / (i2 * (i3 - i2)))
    a3 = math.sqrt((m2 - two_e * i1) / (i3 * (i3 - i1)))
    lam = math.sqrt((i3 - i2) * (m2 - two_e * i1) / (i1 * i2 * i3))
    k2 = (i2 - i1) * (two_e * i3 - m2) / ((i3 - i2) * (m2 - two_e * i1))
    big_k = float(ellipk(k2))
    sn, cn, dn, _ = ellipj(lam * np.asarray(t) + big_k, k2)
    return np.stack([a1 * cn, a2 * sn, a3 * dn], axis=-1)


def euler_residual(i_p: np.ndarray, w2: float, w3: float, t: np.ndarray,
                   h: float = 1e-5) -> float:
    """Max |I ω̇ − (I ω) × ω|·/I residual (rad/s²) of the closed form, central differences."""
    i = np.asarray(i_p, dtype=float)
    w = euler_free_closed_form(i_p, w2, w3, t)
    wd = (euler_free_closed_form(i_p, w2, w3, t + h)
          - euler_free_closed_form(i_p, w2, w3, t - h)) / (2 * h)
    rhs = np.cross(i * w, w) / i  # Euler: I ω̇ = (Iω) × ω
    return float(np.max(np.abs(wd - rhs)))


def case_b(zero_g: bool = False) -> dict[str, Any]:
    """b: torque-free asymmetric body spinning near its intermediate axis (A.3 b).

    ``zero_g`` (post-hoc supplement "b-0g", not pre-registered): gravity off in both tools
    (AeroForge ``constant`` g = 0, JSBSim GM = 0), which removes the flat-planet gravity
    gradient that made the translational groups of the pre-registered case inconclusive.
    """
    i_p = np.diag(J_P)
    w_p0 = np.array([0.0, 2.0, 0.02])
    body = Body(mass=10.0, j_body=J_B)
    ini = Initial(h0=10_000.0, euler=(0.1, -0.2, 0.3), w_b=tuple(R_PB @ w_p0))
    dur = 30.0
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    env = ENV_FLAT
    pl = flat_planet(ini.h0)
    pl4 = flat_planet(ini.h0, R_FLAT / 4)
    if zero_g:
        env = {**ENV_FLAT, "gravity": {"type": "constant", "g": 0.0}}
        pl = Planet(radius=R_FLAT, gm=0.0, gravity_model=0)
        pl4 = Planet(radius=R_FLAT / 4, gm=0.0, gravity_model=0)
    af_l = ladder_af(lambda dt: run_af(model, st, dt, dur, env)[0])
    xml = jsb_aircraft_xml("afbody", body, pl)
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur, quiet=zero_g))
    js4 = run_jsbsim(jsb_aircraft_xml("afbody", body, pl4), pl4, ini, JSB_LADDER[-1], dur,
                     quiet=zero_g)
    js_def = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur, integrators=None,
                                             quiet=zero_g))
    grid = grid_for(dur)
    res = agreement("b-0g" if zero_g else "b", af_l, js_l, grid, js_planet_coarse=js4,
                    caps=CAPS_TIGHT, js_default=js_def)

    # closed form for the rates (attitude and translation have no simple closed form here)
    w_ref = euler_free_closed_form(i_p, w_p0[1], w_p0[2], grid) @ R_PB.T
    resid = euler_residual(i_p, w_p0[1], w_p0[2], grid)
    res["closed_form_residual"] = resid
    for who, ladder, terms in (("af", af_l, ["e_af"]), ("jsb", js_l, ["e_jsb", "e_planet"])):
        tr = ladder[-1].sample(grid)
        err = float(np.max(np.linalg.norm(tr.w - w_ref, axis=1)))
        e_sum = 0.0
        for k in terms:
            e_sum += res[k]["rate"]["E"] if k != "e_planet" else res[k]["rate"]
        tol = 3.0 * e_sum + FLOORS["rate"] + 1e-12 * group_scale(tr)["rate"]
        res[f"closed_{who}_rate"] = {"max": err, "tol": tol,
                                     "pass": bool(err <= tol and tol <= CAPS_TIGHT["rate"])}
        # invariants
        jw = tr.w @ J_B.T
        energy = 0.5 * np.einsum("ni,ni->n", tr.w, jw)
        h_n = np.einsum("nij,nj->ni", tr.c, jw)
        res[f"invariants_{who}"] = {
            "energy_drift": float(np.max(np.abs(energy - energy[0]))),
            "energy0": float(energy[0]),
            "H_n_drift": float(np.max(np.linalg.norm(h_n - h_n[0], axis=1))),
            "H_n0": h_n[0].tolist(),
        }
        # invariants of each ladder level (for the E-based bound on the drift)
        drifts = []
        for lv in ladder:
            s = lv.sample(grid)
            jw_l = s.w @ J_B.T
            en_l = 0.5 * np.einsum("ni,ni->n", s.w, jw_l)
            hn_l = np.einsum("nij,nj->ni", s.c, jw_l)
            drifts.append((float(np.max(np.abs(en_l - en_l[0]))),
                           float(np.max(np.linalg.norm(hn_l - hn_l[0], axis=1)))))
        res[f"invariants_{who}"]["ladder_drifts"] = drifts
        res[f"invariants_{who}"]["energy_check"] = drift_check(
            [d[0] for d in drifts], float(energy[0]))
        res[f"invariants_{who}"]["H_n_check"] = drift_check(
            [d[1] for d in drifts], float(np.linalg.norm(h_n[0])))
        # flips of the intermediate-axis rate component
        w2 = (tr.w @ R_PB)[:, 1]
        res[f"flips_{who}"] = _sign_changes(grid, w2)
    res["flips_closed"] = _sign_changes(grid, euler_free_closed_form(
        i_p, w_p0[1], w_p0[2], grid)[:, 1])
    return res


def drift_check(ladder_drifts: list[float], magnitude: float, p_nom: float = 4.0) -> dict:
    """A.4 invariant rule: finest drift ≤ 3·E_inv + 1e-12·|invariant|.

    The drift of an exact invariant is itself a numerical error, so it is estimated the
    same way as the state errors: D1 = |d_h − d_{h/2}|, D2 = |d_{h/2} − d_{h/4}|,
    p = log2(D1/D2) clipped to [1, p_nom], E_inv = D2/(2^p − 1).
    """
    d_h, d_h2, d_h4 = ladder_drifts
    d1, d2 = abs(d_h - d_h2), abs(d_h2 - d_h4)
    p = min(max(math.log2(d1 / d2), 1.0), p_nom) if d1 > 0 and d2 > 0 else 1.0
    e = d2 / (2.0**p - 1.0)
    bound = 3.0 * e + 1e-12 * abs(magnitude)
    return {"drift": d_h4, "E_inv": e, "p": p, "bound": bound, "pass": bool(d_h4 <= bound)}


def _sign_changes(t: np.ndarray, x: np.ndarray) -> list[float]:
    """Times of sign changes of ``x`` (linear interpolation between samples)."""
    out = []
    for i in range(len(x) - 1):
        if x[i] == 0.0 or x[i] * x[i + 1] < 0:
            out.append(float(t[i] + (t[i + 1] - t[i]) * x[i] / (x[i] - x[i + 1])))
    return out


# --------------------------------------------------------------------------------------------
# Case (c): gravity and the Earth model
# --------------------------------------------------------------------------------------------
def case_c1() -> dict[str, Any]:
    """c1: radial launch on a non-rotating sphere vs AeroForge ``inverse_square`` (A.3 c)."""
    body = Body(mass=10.0, j_body=np.diag([1.0, 1.0, 1.0]))
    ini = Initial(h0=0.0, v_b=(0.0, 0.0, -500.0))
    dur = 60.0
    env = {"atmosphere": {"type": "constant", "density": 0.0, "speed_of_sound": 340.0},
           "gravity": {"type": "inverse_square"}}
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    af_l = ladder_af(lambda dt: run_af(model, st, dt, dur, env)[0])
    pl = spherical_planet()
    xml = jsb_aircraft_xml("afbody", body, pl)
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur))
    grid = grid_for(dur)
    res = agreement("c1", af_l, js_l, grid, js_planet_coarse=None, caps=CAPS_TIGHT)
    gm = G0 * R0_US76**2
    for who, tr in (("af", af_l[-1].sample(grid)), ("jsb", js_l[-1].sample(grid))):
        r = R0_US76 - tr.p[:, 2]
        vn = np.einsum("nij,nj->ni", tr.c, tr.v)
        en = 0.5 * np.sum(vn**2, axis=1) - gm / r
        res[f"energy_drift_{who}"] = float(np.max(np.abs(en - en[0])))
        res[f"energy0_{who}"] = float(en[0])
        drifts = []
        for lv in (af_l if who == "af" else js_l):
            s = lv.sample(grid)
            vv = np.einsum("nij,nj->ni", s.c, s.v)
            e_l = 0.5 * np.sum(vv**2, axis=1) - gm / (R0_US76 - s.p[:, 2])
            drifts.append(float(np.max(np.abs(e_l - e_l[0]))))
        res[f"energy_ladder_{who}"] = drifts
        res[f"energy_check_{who}"] = drift_check(drifts, float(en[0]))
    return res


def case_c2() -> dict[str, Any]:
    """c2: horizontal throw on P_flat (parabola) and the measured planet residual (A.3 c)."""
    body = Body(mass=10.0, j_body=np.diag([1.0, 1.0, 1.0]))
    ini = Initial(h0=3000.0, v_b=(60.0, 0.0, 0.0))
    dur = 20.0
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    af_l = ladder_af(lambda dt: run_af(model, st, dt, dur, ENV_FLAT)[0])
    pl = flat_planet(ini.h0)
    xml = jsb_aircraft_xml("afbody", body, pl)
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, dur))
    pl4 = flat_planet(ini.h0, R_FLAT / 4)
    js4 = run_jsbsim(jsb_aircraft_xml("afbody", body, pl4), pl4, ini, JSB_LADDER[-1], dur)

    def closed(t: np.ndarray) -> Traj:
        p = np.stack([60.0 * t, 0 * t, -ini.h0 + 0.5 * G0 * t**2], axis=1)
        v = np.stack([60.0 + 0 * t, 0 * t, G0 * t], axis=1)
        return Traj(t, p, v, np.repeat(np.eye(3)[None], len(t), axis=0), np.zeros((len(t), 3)))

    return agreement("c2", af_l, js_l, grid_for(dur), js_planet_coarse=js4, caps=CAPS_TIGHT,
                     closed=closed)


def case_c3() -> dict[str, Any]:
    """c3: JSBSim real rotating WGS-84 Earth vs flat AeroForge; predictions of A.3 c."""
    body = Body(mass=10.0, j_body=np.diag([1.0, 1.0, 1.0]))
    lat = 45.0
    ini = Initial(h0=1000.0, lat_geod_deg=lat)
    dur = 10.0
    model = af_body_model(body)
    st = {"type": "state", "state": af_state(ini)}
    af_tr, _ = run_af(model, st, AF_LADDER[-1], dur, ENV_FLAT)
    xml = jsb_aircraft_xml("afbody", body, REAL_EARTH)
    js_l = ladder_jsb(lambda h: run_jsbsim(
        xml, REAL_EARTH, ini, h, dur,
        record=("accelerations/wdot-ft_sec2", "position/radius-to-vehicle-ft")))
    grid = grid_for(dur)
    js = js_l[-1].sample(grid)
    af_s = af_tr.sample(grid)
    g_eff = float(js_l[-1].extra["accelerations/wdot-ft_sec2"][0]) * FT
    r0 = float(js_l[-1].extra["position/radius-to-vehicle-ft"][0]) * FT
    omega = 7.292115e-5  # JSBSim 1.3.3 FGInertial default RotationRate (rad/s)
    t_end = dur
    d = js.p[-1] - af_s.p[-1]
    pred_down = 0.5 * (g_eff - G0) * t_end**2 + g_eff**2 * t_end**4 / (12 * r0)
    pred_east = omega * g_eff * t_end**3 * math.cos(math.radians(lat)) / 3.0
    e_js = richardson(js_l, 4.0, grid)
    return {
        "case": "c3", "g_eff": g_eff, "r0": r0, "diff_ned_end": d.tolist(),
        "pred_down": pred_down, "pred_east": pred_east,
        "down_ok": bool(abs(d[2] - pred_down) <= 0.01 * abs(pred_down) + 1e-3),
        "east_ok": bool(abs(d[1] - pred_east) <= 0.05 * abs(pred_east)),
        "e_jsb_pos": e_js["pos"]["E"],
        "max_diff": compare(af_s, js, grid),
    }


# --------------------------------------------------------------------------------------------
# Case (d): one aircraft with identical aerodynamics
# --------------------------------------------------------------------------------------------
GA_PATH = (Path(__file__).resolve().parents[2] / "crates" / "aeroforge-dynamics" / "tests"
           / "data" / "academic_ga.json")
RHO0_ALT = 1000.0
V_TRIM = 50.0
CG_STRUCT = np.array([2.4, 0.0, 0.0])
MRP_STRUCT = np.array([2.3, 0.0, 0.1])
THRUST_POS_STRUCT = np.array([2.4, 0.0, -0.25])
T_MAX = 2500.0
TAU = 0.05
SURFACES = ("elevator", "aileron", "rudder")


def ga_derivatives(alphadot: bool) -> dict[str, Any]:
    """Academic GA derivative set with the A.3 d modifications."""
    ga = json.loads(GA_PATH.read_text())
    der = next(e for e in ga["elements"] if e["type"] == "derivatives")["derivatives"]
    der = json.loads(json.dumps(der))
    if not alphadot:
        der["CL_alphadot"] = 0.0
        der["Cm_alphadot"] = 0.0
    return der


def ga_model(alphadot: bool) -> tuple[dict, dict]:
    """AeroForge model of the modified academic GA, and the derivative dict used."""
    ga = json.loads(GA_PATH.read_text())
    der = ga_derivatives(alphadot)
    ref = {"S": ga["reference"]["S"], "b": ga["reference"]["b"], "cbar": ga["reference"]["cbar"],
           "moment_ref_struct": MRP_STRUCT.tolist()}
    controls = []
    for c in ga["controls"]:
        c = dict(c)
        c.pop("rate_max", None)
        c["tau"] = TAU if c["name"] in SURFACES else 0.0
        controls.append(c)
    model = {
        "schema": "aeroforge.dynamics_model/1",
        "name": "AF-ACADEMIC-GA1-jsbsim-crossval",
        "vehicle_class": "fixed_wing",
        "description": "FICTIONAL academic GA with T18 test modifications (MRP offset, thrust "
                       "offset, lag-only actuators); verification use only.",
        "reference": ref,
        "mass": {"mass": ga["mass"]["mass"], "cg_struct": CG_STRUCT.tolist(),
                 "inertia": ga["mass"]["inertia"]},
        "controls": controls,
        "elements": [
            {"type": "derivatives", "name": "aero", "derivatives": der},
            {"type": "propulsion_table", "table": {
                "schema": "aeroforge.propulsion_table/1",
                "engines": [{
                    "id": "engine-1", "position_struct": THRUST_POS_STRUCT.tolist(),
                    "thrust_axis_struct": [-1.0, 0.0, 0.0],
                    "axes": {"throttle": [0.0, 1.0], "airspeed": [0.0], "altitude": [0.0]},
                    "thrust": [0.0, T_MAX], "fuel_flow": [0.0, 0.0], "power_draw": [0.0, 0.0],
                }]}},
        ],
    }
    return model, der


def _v(x: float) -> str:
    return f"<value>{_n(x)}</value>"


def _p(name: str) -> str:
    return f"<property>{name}</property>"


def jsb_ga_aero(der: dict, ref: dict, rho: float, body_axes: bool,
                nondim: str = "ci2vel") -> str:
    """JSBSim ``<aerodynamics>`` implementing AeroForge's derivative algebra (§4).

    ``body_axes``: X/Y/Z body forces with AeroForge's stability-axis CL/CD (d3a); otherwise
    JSBSim's native wind-axis DRAG/SIDE/LIFT (d1, d2, d3b).

    ``nondim``: how p̂, q̂, r̂, α̇̂ get c̄/2V and b/2V.
    - ``"ci2vel"`` (as pre-registered): JSBSim's ``aero/ci2vel`` and ``aero/bi2vel``. The named
      coefficient functions below are model *pre-functions*. ``FGAerodynamics::Run`` evaluates
      them (``RunPreFunctions()``) *before* it updates ``ci2vel``/``bi2vel`` for the frame
      (src/models/FGAerodynamics.cpp), so they see the previous frame's values: a one-step lag
      of the harness's JSBSim model (deviation D-A of the report).
    - ``"vt"``: c̄/(2·vt) and b/(2·vt) from ``velocities/vt-fps`` (computed by FGAuxiliary for
      the current state), which removes that lag.
    """
    s_ft2 = ref["S"] / FT**2
    b_ft = ref["b"] / FT
    c_ft = ref["cbar"] / FT
    rho_e = rho / SLUG_FT3
    a, b = "aero/alpha-rad", "aero/beta-rad"
    if nondim == "ci2vel":
        b2v, c2v = _p("aero/bi2vel"), _p("aero/ci2vel")
    elif nondim == "vt":
        b2v = f"<quotient>{_v(b_ft / 2.0)}{_p('velocities/vt-fps')}</quotient>"
        c2v = f"<quotient>{_v(c_ft / 2.0)}{_p('velocities/vt-fps')}</quotient>"
    else:
        raise ValueError(nondim)
    ph = f"<product>{_p('velocities/p-aero-rad_sec')}{b2v}</product>"
    qh = f"<product>{_p('velocities/q-aero-rad_sec')}{c2v}</product>"
    rh = f"<product>{_p('velocities/r-aero-rad_sec')}{b2v}</product>"
    adh = f"<product>{_p('aero/alphadot-rad_sec')}{c2v}</product>"
    ctl = der.get("controls", {})

    def lin(const: float, terms: list[tuple[float, str]], coeff: str) -> str:
        items = [_v(const)]
        items += [f"<product>{_v(k)}{x}</product>" for k, x in terms if k != 0.0]
        for cname, cd in ctl.items():
            k = cd.get(coeff, 0.0)
            if k != 0.0:
                items.append(f"<product>{_v(k)}{_p(f'aeroforge/{cname}-rad')}</product>")
        return f"<sum>{''.join(items)}</sum>"

    fn = []
    fn.append(f'<function name="aeroforge/CLs">{lin(der["CL0"], [(der["CL_alpha"], _p(a))], "CL")}'
              "</function>")
    fn.append('<function name="aeroforge/CL"><sum>'
              f'{_p("aeroforge/CLs")}<product>{_v(der["CL_q"])}{qh}</product>'
              f'<product>{_v(der["CL_alphadot"])}{adh}</product></sum></function>')
    cd_terms = [(der.get("CD_alpha", 0.0), _p(a)),
                (der["CD_k"], f"<pow>{_p('aeroforge/CLs')}{_v(2.0)}</pow>")]
    fn.append(f'<function name="aeroforge/CD">{lin(der["CD0"], cd_terms, "CD")}</function>')
    fn.append('<function name="aeroforge/CY">'
              f'{lin(0.0, [(der["CY_beta"], _p(b)), (der["CY_p"], ph), (der["CY_r"], rh)], "CY")}'
              "</function>")
    fn.append('<function name="aeroforge/Cl">'
              f'{lin(0.0, [(der["Cl_beta"], _p(b)), (der["Cl_p"], ph), (der["Cl_r"], rh)], "Cl")}'
              "</function>")
    cm_terms = [(der["Cm_alpha"], _p(a)), (der["Cm_q"], qh), (der["Cm_alphadot"], adh)]
    fn.append(f'<function name="aeroforge/Cm">{lin(der["Cm0"], cm_terms, "Cm")}</function>')
    fn.append('<function name="aeroforge/Cn">'
              f'{lin(0.0, [(der["Cn_beta"], _p(b)), (der["Cn_p"], ph), (der["Cn_r"], rh)], "Cn")}'
              "</function>")
    # q̄S with the matched constant density (A.3 d): 0.5·ρ0·S·vt²
    qs = f"{_v(0.5 * rho_e * s_ft2)}{_p('velocities/vt-fps')}{_p('velocities/vt-fps')}"

    def force(name: str, coeff_xml: str) -> str:
        return f'<function name="aeroforge/F{name}"><product>{qs}{coeff_xml}</product></function>'

    decl = "".join(f'<property value="0">aeroforge/{c}-rad</property>' for c in SURFACES)
    if body_axes:
        ca, sa = f"<cos>{_p(a)}</cos>", f"<sin>{_p(a)}</sin>"
        x = (f"<sum><product>{_v(-1.0)}{_p('aeroforge/CD')}{ca}</product>"
             f"<product>{_p('aeroforge/CL')}{sa}</product></sum>")
        z = (f"<sum><product>{_v(-1.0)}{_p('aeroforge/CD')}{sa}</product>"
             f"<product>{_v(-1.0)}{_p('aeroforge/CL')}{ca}</product></sum>")
        axes = (f'<axis name="X">{force("X", x)}</axis>'
                f'<axis name="Y">{force("Y", _p("aeroforge/CY"))}</axis>'
                f'<axis name="Z">{force("Z", z)}</axis>')
    else:
        axes = (f'<axis name="DRAG">{force("D", _p("aeroforge/CD"))}</axis>'
                f'<axis name="SIDE">{force("S", _p("aeroforge/CY"))}</axis>'
                f'<axis name="LIFT">{force("L", _p("aeroforge/CL"))}</axis>')
    mom = (f'<axis name="ROLL"><function name="aeroforge/Ml"><product>{qs}{_v(b_ft)}'
           f'{_p("aeroforge/Cl")}</product></function></axis>'
           f'<axis name="PITCH"><function name="aeroforge/Mm"><product>{qs}{_v(c_ft)}'
           f'{_p("aeroforge/Cm")}</product></function></axis>'
           f'<axis name="YAW"><function name="aeroforge/Mn"><product>{qs}{_v(b_ft)}'
           f'{_p("aeroforge/Cn")}</product></function></axis>')
    return f"<aerodynamics>{decl}{''.join(fn)}{axes}{mom}</aerodynamics>"


def jsb_thrust_xml() -> str:
    """Thrust T = T_MAX·δt (lbf) along body +x at THRUST_POS_STRUCT (external force)."""
    return (
        '<property value="0">aeroforge/throttle</property>'
        '<force name="af_thrust" frame="BODY"><function><product>'
        f"{_v(T_MAX / LBF)}{_p('aeroforge/throttle')}</product></function>"
        f'{_loc("location", THRUST_POS_STRUCT)}'
        "<direction><x>1.0</x><y>0.0</y><z>0.0</z></direction></force>"
    )


def lag_response(cmds: list[tuple[float, float]], x0: float, tau: float,
                 t: float) -> float:
    """Exact first-order-lag output at ``t`` for piecewise-constant commands.

    ``cmds``: (switch time, command) in increasing time order, the first at t = 0.
    ẋ = (u − x)/τ, so over a segment starting at ``a`` with value x_a:
    x(s) = u + (x_a − u)·e^{−(s − a)/τ}.
    """
    x = x0
    for i, (ts, u) in enumerate(cmds):
        if t <= ts:
            break
        te = min(t, cmds[i + 1][0]) if i + 1 < len(cmds) else t
        x = u + (x - u) * math.exp(-(te - ts) / tau)
    return x


def tensor_from_af(i: dict[str, float]) -> np.ndarray:
    """Body inertia tensor from AeroForge inertia fields (J = [[Ixx, −Ixy, −Ixz], …])."""
    ixy, ixz, iyz = i.get("ixy", 0.0), i.get("ixz", 0.0), i.get("iyz", 0.0)
    return np.array([[i["ixx"], -ixy, -ixz], [-ixy, i["iyy"], -iyz], [-ixz, -iyz, i["izz"]]])


@dataclass
class GaCase:
    """Definition of a d-case."""

    name: str
    alphadot: bool
    body_axes: bool
    duration: float
    signal: dict[str, list[dict]]  # AeroForge input signals
    caps: dict | None
    #: "ci2vel" as pre-registered; "vt" = supplementary variant without the pre-function lag
    nondim: str = "ci2vel"
    #: JSBSim ladder override (post-hoc supplement "d3a-fine" only)
    jsb_ladder: tuple[float, float, float] | None = None


def ga_trim(model: dict, env: dict) -> af.TrimResult:
    return af.trim(model, {"airspeed": V_TRIM, "altitude": RHO0_ALT}, env)


def rho0() -> float:
    """AeroForge US76 density at 1000 m (A.3 d), from AeroForge's own atmosphere."""
    model, _ = ga_model(False)
    r = af.trim(model, {"airspeed": V_TRIM, "altitude": RHO0_ALT})
    tel = af.simulate(model, {"initial": {"type": "state", "state": list(r.state),
                                          "controls": r.controls},
                              "dt": 0.01, "duration": 0.01})
    return float(tel["density"][0])


def command_schedule(base: float, sigs: list[dict]) -> list[tuple[float, float]]:
    """Piecewise-constant command for the step/doublet signals used here."""
    pts = [(0.0, base)]
    for s in sigs:
        if s["type"] == "step":
            pts.append((s["t0"], base + s["amplitude"]))
        elif s["type"] == "doublet":
            t0, w, a = s["t0"], s["width"], s["amplitude"]
            pts += [(t0, base + a), (t0 + w, base - a), (t0 + 2 * w, base)]
        else:  # pragma: no cover - only the pre-registered signals are used
            raise ValueError(s["type"])
    return sorted(pts)


def run_ga_case(gc: GaCase) -> dict[str, Any]:
    """d-case: trim in AeroForge, then the same inputs in both tools (A.3 d)."""
    rho = rho0()
    env = {"atmosphere": {"type": "constant", "density": rho, "speed_of_sound": 340.0},
           "gravity": {"type": "constant"}}
    model, der = ga_model(gc.alphadot)
    tr = ga_trim(model, env)
    x0 = np.asarray(tr.state, dtype=float)
    ctrl0 = dict(tr.controls)
    initial = {"type": "state", "state": x0.tolist(), "controls": ctrl0}

    def af_run(dt: float) -> Traj:
        t, tel = run_af(model, initial, dt, gc.duration, env, inputs=gc.signal)
        if int(np.bitwise_or.reduce(np.asarray(tel.flags, dtype=np.uint64))) != 0:
            raise RuntimeError(f"{gc.name}: AeroForge telemetry flagged (run invalid, A.3 d)")
        return t

    af_l = ladder_af(af_run)
    c_nb0 = c_nb_from_quat(x0[6:10])
    ini = Initial(h0=-x0[2], c_nb=c_nb0, v_b=tuple(x0[3:6]), w_b=tuple(x0[10:13]))
    body = Body(mass=model["mass"]["mass"], j_body=tensor_from_af(model["mass"]["inertia"]),
                cg_struct=CG_STRUCT)
    ref = model["reference"]
    metrics = {"S": ref["S"], "b": ref["b"], "cbar": ref["cbar"], "mrp_struct": MRP_STRUCT}

    scheds = {c: command_schedule(ctrl0.get(c, 0.0), gc.signal.get(c, [])) for c in SURFACES}

    def inputs(t: float) -> dict[str, float]:
        d = {f"aeroforge/{c}-rad": lag_response(scheds[c], ctrl0.get(c, 0.0), TAU, t)
             for c in SURFACES}
        d["aeroforge/throttle"] = ctrl0["throttle"]
        return d

    def mk(planet: Planet) -> str:
        return jsb_aircraft_xml("afbody", body, planet, metrics=metrics,
                                aero_xml=jsb_ga_aero(der, ref, rho, gc.body_axes, gc.nondim),
                                external_extra=jsb_thrust_xml())

    pl = flat_planet(ini.h0)
    xml = mk(pl)
    rec = ("accelerations/udot-ft_sec2", "accelerations/vdot-ft_sec2",
           "accelerations/wdot-ft_sec2", "accelerations/pdot-rad_sec2",
           "accelerations/qdot-rad_sec2", "accelerations/rdot-rad_sec2",
           "aero/alpha-rad", "aero/beta-rad")
    if not gc.body_axes:
        rec = (*rec, "aeroforge/FD", "aeroforge/FS", "aeroforge/FL")
    js_l = ladder_jsb(lambda h: run_jsbsim(xml, pl, ini, h, gc.duration, inputs=inputs,
                                           record=rec), gc.jsb_ladder)
    pl4 = flat_planet(ini.h0, R_FLAT / 4)
    h_cmp = (gc.jsb_ladder or JSB_LADDER)[-1]
    js4 = run_jsbsim(mk(pl4), pl4, ini, h_cmp, gc.duration, inputs=inputs)
    grid = grid_for(gc.duration)
    res = agreement(gc.name, af_l, js_l, grid, js_planet_coarse=js4, caps=gc.caps)
    res["trim"] = {"alpha": tr.alpha, "theta": tr.theta, "controls": ctrl0,
                   "residual_norm": tr.residual_norm, "rho0": rho}
    # trim check (A.3 d): JSBSim accelerations at the AeroForge trim state vs AeroForge's
    acc = np.array([js_l[-1].extra[k][0] for k in rec[:6]])
    acc_si = acc * np.array([FT, FT, FT, 1.0, 1.0, 1.0])
    af0 = af_l[-1]
    f_b = np.array([af0.extra["Fx"][0], af0.extra["Fy"][0], af0.extra["Fz"][0]])
    m_b = np.array([af0.extra["L"][0], af0.extra["M"][0], af0.extra["N"][0]])
    w = x0[10:13]
    vb = x0[3:6]
    g_b = c_nb0.T @ np.array([0.0, 0.0, G0])
    j = body.j_body
    af_acc = np.concatenate([f_b / body.mass + g_b - np.cross(w, vb),
                             np.linalg.solve(j, m_b - np.cross(w, j @ w))])
    res["trim_check"] = {"jsb_acc": acc_si.tolist(), "af_acc": af_acc.tolist(),
                         "max_abs_diff": float(np.max(np.abs(acc_si - af_acc))),
                         "pass": bool(np.max(np.abs(acc_si - af_acc)) <= 1e-8)}
    # β excursion and α̇ terms, for the report
    res["max_abs_beta_jsb"] = float(np.max(np.abs(js_l[-1].extra["aero/beta-rad"])))
    if not gc.body_axes:
        res["axis_convention"] = axis_convention_difference(js_l[-1], body.mass)
    return res


def axis_convention_difference(tr: Traj, mass: float) -> dict[str, float]:
    """Force difference between JSBSim's wind-axis assembly and AeroForge's (A.1 item 4).

    Along the JSBSim trajectory, with its own D, S, L (lbf), α and β:
    JSBSim body force = Tw2b(α, β)·(−D, S, −L) (src/models/FGAuxiliary.cpp ``mTw2b``);
    AeroForge = (−D cos α + L sin α, S, −D sin α − L cos α) (docs/modules/dynamics.md §4).
    Returns the maximum |ΔF| (N), the maximum |ΔF|/m (m/s²) and the double time integral of
    |ΔF|/m over the run (m), an open-loop scale for the position effect.
    """
    ex = tr.extra
    dmax, amax = 0.0, 0.0
    acc = []
    for i in range(len(tr.t)):
        a, b = ex["aero/alpha-rad"][i], ex["aero/beta-rad"][i]
        d, sf, lf = (ex[k][i] * LBF for k in ("aeroforge/FD", "aeroforge/FS", "aeroforge/FL"))
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        tw2b = np.array([[ca * cb, -ca * sb, -sa], [sb, cb, 0.0], [sa * cb, -sa * sb, ca]])
        f_j = tw2b @ np.array([-d, sf, -lf])
        f_a = np.array([-d * ca + lf * sa, sf, -d * sa - lf * ca])
        df = float(np.linalg.norm(f_j - f_a))
        dmax = max(dmax, df)
        amax = max(amax, df / mass)
        acc.append(df / mass)
    acc_a = np.array(acc)
    dt = np.diff(tr.t)
    vel = np.concatenate([[0.0], np.cumsum(0.5 * (acc_a[1:] + acc_a[:-1]) * dt)])
    pos = float(np.sum(0.5 * (vel[1:] + vel[:-1]) * dt))
    return {"max_dF_N": dmax, "max_dF_over_m": amax, "open_loop_pos_scale_m": pos}


def ga_cases() -> list[GaCase]:
    """The pre-registered d-cases."""
    step = {"elevator": [{"type": "step", "t0": 1.0, "amplitude": -0.02}]}
    doublet = {"aileron": [{"type": "doublet", "t0": 1.0, "width": 1.0, "amplitude": 0.05}]}
    base = [
        GaCase("d1", alphadot=False, body_axes=False, duration=20.0, signal=step,
               caps=CAPS_AIRCRAFT),
        GaCase("d2", alphadot=True, body_axes=False, duration=20.0, signal=step, caps=None),
        GaCase("d3a", alphadot=False, body_axes=True, duration=10.0, signal=doublet,
               caps=CAPS_AIRCRAFT),
        GaCase("d3b", alphadot=False, body_axes=False, duration=10.0, signal=doublet,
               caps=None),
    ]
    # Supplementary (deviation D-A, labelled "-vt" in the report): the same cases with the
    # JSBSim nondimensional rates built from velocities/vt-fps instead of the lagged
    # aero/ci2vel and aero/bi2vel. Same caps as the pre-registered case.
    vt = [GaCase(f"{g.name}-vt", g.alphadot, g.body_axes, g.duration, g.signal, g.caps, "vt")
          for g in base]
    # Post-hoc supplement (not pre-registered): d3a with a JSBSim ladder 4× finer, because the
    # pre-registered ladder left d3a's rate tolerance just above its cap.
    fine = [GaCase("d3a-fine", False, True, 10.0, doublet, CAPS_AIRCRAFT,
                   jsb_ladder=(1 / 1000, 1 / 2000, 1 / 4000))]
    return base + vt + fine


# --------------------------------------------------------------------------------------------
# Information only: US76 density of both tools (A.1 item 7, A.3 d)
# --------------------------------------------------------------------------------------------
ATM_ALTITUDES = (0.0, 1000.0, 5000.0, 11000.0, 20000.0)


def case_atm() -> dict[str, Any]:
    """Density of AeroForge US76 (``us1976``) and JSBSim's standard atmosphere (defaults).

    Not a 6-DOF check: case (d) uses a matched constant density instead (A.3 d). Reported so
    that the atmosphere-constant difference of A.1 item 7 is measured, not assumed.
    """
    import jsbsim  # oracle: imported only when used

    body = Body(mass=1.0, j_body=np.eye(3))
    model = af_body_model(body)
    rows = []
    for h in ATM_ALTITUDES:
        ini = Initial(h0=h)
        tel = af.simulate(model, {"initial": {"type": "state", "state": af_state(ini)},
                                  "dt": 0.01, "duration": 0.01,
                                  "environment": {"gravity": {"type": "constant", "g": 0.0}}})
        rho_af = float(tel["density"][0])
        with tempfile.TemporaryDirectory(prefix="af-jsbsim-") as tmp:
            root = Path(tmp)
            (root / "aircraft" / "afbody").mkdir(parents=True)
            (root / "aircraft" / "afbody" / "afbody.xml").write_text(
                jsb_aircraft_xml("afbody", body, REAL_EARTH))
            jsbsim.FGJSBBase().debug_lvl = 0
            fdm = jsbsim.FGFDMExec(str(root), None)
            fdm.set_debug_level(0)
            fdm.load_model("afbody")
            fdm["ic/h-sl-ft"] = h / FT
            fdm.run_ic()
            rho_j = float(fdm["atmosphere/rho-slugs_ft3"]) * SLUG_FT3
        rows.append({"h": h, "rho_af": rho_af, "rho_jsb": rho_j,
                     "rel_diff": (rho_j - rho_af) / rho_af})
    return {"case": "atm", "rows": rows}


# --------------------------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------------------------
CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "a1": case_a1, "a2": case_a2, "b": case_b, "b-0g": lambda: case_b(zero_g=True),
    "c1": case_c1, "atm": case_atm, "c2": case_c2, "c3": case_c3,
    **{gc.name: (lambda gc=gc: run_ga_case(gc)) for gc in ga_cases()},
}

RESULTS_PATH = Path(__file__).resolve().parents[1] / "results" / "jsbsim-crossval.json"


def _fmt(x: float) -> str:
    return f"{x:.3g}"


def table(res: dict[str, Any]) -> str:
    """Markdown agreement table for one case."""
    lines = [f"#### {res['case']} — verdict: **{res['verdict']['overall']}**", "",
             "| group | e_max | e_rms | tol | cap | E_AF (p_obs) | E_JSB (p_obs) | E_planet |",
             "|---|---|---|---|---|---|---|---|"]
    for g in GROUPS:
        cap = res["caps"][g] if res.get("caps") else float("nan")
        lines.append(
            f"| {g} | {_fmt(res['cmp'][g]['max'])} | {_fmt(res['cmp'][g]['rms'])} | "
            f"{_fmt(res['tol'][g])} | {_fmt(cap)} | {_fmt(res['e_af'][g]['E'])} "
            f"({res['e_af'][g]['p_obs']:.2f}) | {_fmt(res['e_jsb'][g]['E'])} "
            f"({res['e_jsb'][g]['p_obs']:.2f}) | {_fmt(res['e_planet'][g])} |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """Run the named cases (default: all) and write the results JSON."""
    names = argv or list(CASES)
    out: dict[str, Any] = {}
    if RESULTS_PATH.exists() and argv:
        out = json.loads(RESULTS_PATH.read_text())
    import jsbsim

    out["_meta"] = {"jsbsim": jsbsim.__version__, "physics_revision": af.PHYSICS_REVISION,
                    "af_ladder": AF_LADDER, "jsb_ladder": JSB_LADDER, "r_flat": R_FLAT}
    for n in names:
        t0 = time.perf_counter()
        out[n] = CASES[n]()
        wall = time.perf_counter() - t0  # printed only: the JSON stays reproducible
        if "cmp" in out[n]:
            print(table(out[n]))
        else:
            print(json.dumps(out[n], indent=1))
        print(f"({n}: {wall:.1f} s)\n", flush=True)
    RESULTS_PATH.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(f"wrote {RESULTS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
