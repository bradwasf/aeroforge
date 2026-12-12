"""Reproduce Förster's (2015) Crazyflie 2.0 inertia solve, to fix the sign of the printed
products of inertia.

Source: J. Förster, *System Identification of the Crazyflie 2.0 Nano Quadrocopter*, ETH Zurich
bachelor thesis, 2015 (SOURCES.md [FOERSTER2015]; PDF SHA-256 2dbcaa71…, MD5 3c8ca44c…).
Every number below is printed in the thesis and is used as a cited fact; the algebra is
re-implemented here, not copied.

What the thesis states:
* eq. 2.1 (printed p. 3): the inertia matrix is ``[[Ixx, −Ixy, −Ixz], [−Iyx, Iyy, −Iyz], …]``,
  i.e. the inertia **tensor** with off-diagonal entries ``−I_ij``;
* eq. 2.2 (p. 4): ``I_Oa = Ixx ux² + Iyy uy² + Izz uz² − 2 Ixy ux uy − 2 Iyz uy uz − 2 Izx uz ux``,
  so ``I_ij`` there is the product of inertia ``∫ i j dm``;
* App. C.1.4 (pp. 73–74): the measured axis moments ``I_a`` (fits to all peaks, Table 2.3), the
  parallel-axis shift by ``m r²`` and the solve ``b = A \\ y`` with ``A`` in the eq. 2.2 form,
  ``b = (Ixx, Iyy, Izz, Ixy, Iyz, Ixz)``, axis directions ``u_xy = (1, 1, 0)/√2``,
  ``u_xz = (1, 0, 1)/√2``, ``u_yz = (0, 1, 1)/√2``;
* App. C.1.7 (pp. 78–79): the distances from each mounting axis to the mass centre, from the
  frame and mounting-cube geometry (all lengths in mm);
* eq. 2.18 (p. 20): the resulting matrix, printed with **positive** off-diagonal entries.

Result: the solve gives ``Ixy, Iyz, Ixz = −0.830806, −1.800197, −0.718277 (×10⁻⁶ kg·m²)`` and
the diagonal of eq. 2.18 to all printed digits. The printed matrix is therefore the tensor of
eq. 2.1, and the products ``∫ij dm`` in Förster's frame are the **negatives** of the printed
off-diagonal entries.

Caveat (internal inconsistency in the thesis): App. C.1.7 computes the distance of the "xy"
mounting axis with the direction ``(−1, 1, 0)``, while App. C.1.4 solves with
``u_xy = (1, 1, 0)/√2``. Solving with ``(−1, 1, 0)/√2`` flips the sign of ``Ixy`` and nothing
else. Which axis was physically used cannot be read from the thesis; AeroForge follows the
solve that produced the published matrix.

Run: ``uv run python validation/scripts/foerster_inertia_solve.py``
"""

from __future__ import annotations

import math

import numpy as np

#: Flight mass, kg (App. C.1.4 line 7; App. A p. 57: 28.0 g).
MASS = 0.028
#: Mass-centre height above the ground plane, m (§2.4.2 p. 10; App. C.1.7 line 11).
Z_COM = 17.425e-3
#: Moments about the mounting axes, kg·m² (App. C.1.4 lines 26–31; Table 2.3, all peaks).
I_AXIS = {
    "x": 3.119770273213515e-05,
    "y": 3.128159434626518e-05,
    "z": 7.004148241971259e-05,
    "xy": 4.940332984711082e-05,
    "xz": 4.600706365028182e-05,
    "yz": 4.713092929680177e-05,
}
#: Eq. 2.18 (p. 20) as printed, ×10⁻⁶ kg·m².
PRINTED = np.array(
    [
        [16.571710, 0.830806, 0.718277],
        [0.830806, 16.655602, 1.800197],
        [0.718277, 1.800197, 29.261652],
    ]
)


def _distance(point_dash_mm: tuple[float, float, float], direction: tuple[float, ...]) -> float:
    """Distance from the mass centre to a line, App. C.1.7.

    The point is given in a frame whose y′ axis lies along an arm; it is rotated by 45° about z
    into the body frame (the listing's ``tm``). Origin: below the mass centre, on the ground.
    """
    c = s = math.sqrt(0.5)
    tm = np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]])
    a = tm @ (1e-3 * np.asarray(point_dash_mm, float))
    b = np.asarray(direction, float)
    com = np.array([0.0, 0.0, Z_COM])
    return float(np.linalg.norm(np.cross(com - a, b)) / np.linalg.norm(b))


def axis_distances() -> dict[str, float]:
    """Mounting-axis distances, m (App. C.1.7; lengths in mm as printed there)."""
    arm = 92 / 2 - 6.9 / 2 - 0.8  # half motor-to-motor size − half motor mount − 0.8
    h = 17.3 - 0.85 + 6.7
    s = math.sqrt(0.5)
    return {
        "z": _distance((-5.2 / 2 - 3, arm - 4, 0.0), (0, 0, 1)),
        "xy": _distance((0.0, arm - 8, h - 4.2), (-s, s, 0)),
        "x_y": _distance((0.0, arm - 19 / 2, h - 4.2), (1, 0, 0)),
        "xz_yz": _distance((-0.8, arm - 7, h), (-1, 0, -1)),
    }


def solve(u_xy: tuple[float, float, float] = (1.0, 1.0, 0.0)) -> dict[str, float]:
    """App. C.1.4: products-positive components ``(Ixx, Iyy, Izz, Ixy, Iyz, Ixz)``, kg·m², in
    Förster's body frame. ``u_xy`` (normalised here) defaults to the listing's direction."""
    d = axis_distances()
    r2 = {
        "x": d["x_y"],
        "y": d["x_y"],
        "z": d["z"],
        "xy": d["xy"],
        "xz": d["xz_yz"],
        "yz": d["xz_yz"],
    }
    y = np.array([I_AXIS[k] - MASS * r2[k] ** 2 for k in ("x", "y", "z", "xy", "xz", "yz")])
    uxy = np.asarray(u_xy, float) / np.linalg.norm(u_xy)
    s = math.sqrt(0.5)
    dirs = [(1, 0, 0), (0, 1, 0), (0, 0, 1), tuple(uxy), (s, 0, s), (0, s, s)]
    a = np.array(
        [[ux * ux, uy * uy, uz * uz, -2 * ux * uy, -2 * uy * uz, -2 * ux * uz] for ux, uy, uz in dirs]
    )
    b = np.linalg.solve(a, y)
    return dict(zip(("ixx", "iyy", "izz", "ixy", "iyz", "ixz"), map(float, b), strict=True))


def main() -> None:
    b = solve()
    p = PRINTED * 1e-6
    printed = {
        "ixx": p[0, 0],
        "iyy": p[1, 1],
        "izz": p[2, 2],
        "ixy": p[0, 1],
        "iyz": p[1, 2],
        "ixz": p[0, 2],
    }
    print("Förster frame, App. C.1.4 solve (products positive, ∫ij dm), ×10⁻⁶ kg·m²:")
    for k, v in b.items():
        print(f"  {k}: solve {v * 1e6:+.6f}   printed eq. 2.18 {printed[k] * 1e6:+.6f}")
    alt = solve((-1.0, 1.0, 0.0))
    print(f"with u_xy = (−1, 1, 0)/√2 (App. C.1.7 direction): ixy {alt['ixy'] * 1e6:+.6f}")


if __name__ == "__main__":
    main()
