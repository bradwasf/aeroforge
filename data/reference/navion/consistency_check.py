"""Transcription consistency check for data/reference/navion/source-data.json.

Rebuilds the small-perturbation longitudinal and lateral-directional state matrices from the
Teper (NASA CR-96008) dimensional derivatives that were transcribed into ``source-data.json``.
It then compares their eigenvalues with the mode factors that Teper printed in Tables X-F/X-G.
Agreement shows that the transcribed derivatives and the transcribed modes are mutually
consistent. It does NOT validate any physics; both sets are Teper's estimates.

Model (standard textbook form, US customary units as printed by Teper):
- Longitudinal, states [u, w, q, theta]. The level-flight reference is in stability axes
  (W0 = 0, theta0 = 0) and Z_wdot is neglected:
    A = [[Xu, Xw, 0, -g], [Zu, Zw, U0, 0], [Mu + Mwd Zu, Mw + Mwd Zw, Mq + Mwd U0, 0], [0, 0, 1, 0]]
- Lateral, states [beta, p, r, phi], primed (inertia-coupled) L', N' derivatives, alpha0 = 0:
    A = [[Yv, 0, -1, g/U0], [L'b, L'p, L'r, 0], [N'b, N'p, N'r, 0], [0, 1, 0, 0]]

Run: ``uv run python data/reference/navion/consistency_check.py``.
Tolerance: 0.5 % relative on each printed mode quantity. The printed values carry 3 to 5
significant figures, so 0.5 % covers rounding of the least precise ones (e.g. zeta_d = 0.204).
It is far tighter than the change any single-digit transcription error would cause.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

G_FTPS2 = 32.174  # standard gravity in ft/s^2 (9.80665 m/s^2 / 0.3048 m/ft, rounded as is customary)
REL_TOL = 0.005


def _values() -> dict[str, float]:
    doc = json.loads((Path(__file__).with_name("source-data.json")).read_text())
    return {v["id"]: v["value"] for v in doc["values"]}


def _second_order(eigs: np.ndarray) -> list[tuple[float, float]]:
    """Return (omega_n, zeta) for each complex pair, sorted by descending omega_n."""
    pairs = [(abs(e), -e.real / abs(e)) for e in eigs if e.imag > 0]
    return sorted(pairs, reverse=True)


def main() -> int:
    v = _values()
    d = lambda k: v[f"dimderiv.teper.{k}"]  # noqa: E731
    u0 = v["teper.flight.vt"]
    a_lon = np.array([
        [d("Xu"), d("Xw"), 0.0, -G_FTPS2],
        [d("Zu"), d("Zw"), u0, 0.0],
        [d("Mu") + d("Mwdot") * d("Zu"), d("Mw") + d("Mwdot") * d("Zw"), d("Mq") + d("Mwdot") * u0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
    ])
    (w_sp, z_sp), (w_ph, z_ph) = _second_order(np.linalg.eigvals(a_lon))
    a_lat = np.array([
        [d("Yv"), 0.0, -1.0, G_FTPS2 / u0],
        [d("Lbeta_p"), d("Lp_p"), d("Lr_p"), 0.0],
        [d("Nbeta_p"), d("Np_p"), d("Nr_p"), 0.0],
        [0.0, 1.0, 0.0, 0.0],
    ])
    eig_lat = np.linalg.eigvals(a_lat)
    real = sorted(-e.real for e in eig_lat if abs(e.imag) < 1e-12)  # [spiral, roll] time constants^-1
    (w_d, z_d), = _second_order(eig_lat)
    m = "modes.teper."
    checks = [
        ("short-period omega_n", w_sp, v[m + "short_period.omega_n"]),
        ("short-period zeta", z_sp, v[m + "short_period.zeta"]),
        ("phugoid omega_n", w_ph, v[m + "phugoid.omega_n"]),
        ("phugoid zeta", z_ph, v[m + "phugoid.zeta"]),
        ("spiral 1/T", real[0], v[m + "spiral.inv_T"]),
        ("roll 1/T", real[1], v[m + "roll.inv_T"]),
        ("Dutch-roll omega_n", w_d, v[m + "dutch_roll.omega_n"]),
        ("Dutch-roll zeta", z_d, v[m + "dutch_roll.zeta"]),
    ]
    ok = True
    for name, computed, printed in checks:
        rel = abs(computed - printed) / abs(printed)
        flag = "OK " if rel <= REL_TOL else "BAD"
        ok &= rel <= REL_TOL
        print(f"{flag} {name:22s} computed={computed:.5f} printed={printed} rel={rel:.2e}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
