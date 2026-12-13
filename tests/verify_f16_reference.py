"""Independent verification of the F-16-class reference airplane (NASA TP 1538).

Report: validation/reports/f16-verification.md (Part 1 pre-registration, Part 2 results). The
checks are numbered as in the report (V1-V8). Confirmed defects are strict xfails named FV-n;
every other check passes. The tests read only committed data: the verifier's readings and
digitisations under tests/data/verify_f16/ (made from the TP 1538 PDF by the scripts there) and
the repository's own files. They never read the PDF.

The verifier's independent code is in tests/_verify_f16_buildup.py (Appendix B build-up) and
tests/_verify_f16_flight.py (trim, linearisation, lateral modes, static margin, pitch zeros).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import _verify_f16_buildup as vb
import _verify_f16_flight as vf
import numpy as np
import pytest

from aeroforge.reference import f16_tp1538 as f16

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data" / "verify_f16"
K6 = ("CX", "CY", "CZ", "Cl", "Cm", "Cn")
ALPHAS = (5, 10, 15, 20, 25, 30)
LN2 = math.log(2.0)
# the implementer's tolerances (validation-plan.json), adopted unchanged in Part 1
FIG15_TOL = {
    "dutch_roll.period": (0.05, 0.0),
    "dutch_roll.inv_t_half": (0.10, 0.02),
    "roll.inv_t_half": (0.10, 0.05),
    "spiral.inv_t_half": (0.20, 0.02),
}


def _json(name: str) -> dict:
    return json.loads((DATA / name).read_text())


@pytest.fixture(scope="module")
def doc() -> dict:
    return f16.aero_buildup()


@pytest.fixture(scope="module")
def model() -> dict:
    return f16.dynamics_model()


@pytest.fixture(scope="module")
def dig() -> dict:
    return _json("fig_digitisation.json")["panels"]


def _repo_coefs(doc: dict, a, b, dh=0.0, da=0.0, dr=0.0, lef=0.0, sb=0.0, p=0.0, q=0.0, r=0.0):
    d = math.radians
    ctl = {"stabilator": d(dh), "aileron": d(da), "rudder": d(dr), "lef": d(lef),
           "speedbrake": d(sb)}  # fmt: skip
    return f16.evaluate_buildup(doc, alpha=d(a), beta=d(b), controls=ctl, p_hat=p, q_hat=q, r_hat=r)


def _random_points(n: int) -> list[tuple[float, ...]]:
    """Part 1, V2(b): numpy.random.default_rng(20261212), ranges as registered (deg)."""
    rng = np.random.default_rng(20261212)
    out = []
    for _ in range(n):
        a, b, dh = rng.uniform(-20, 90), rng.uniform(-30, 30), rng.uniform(-25, 25)
        da, dr = rng.uniform(-21.5, 21.5), rng.uniform(-30, 30)
        lef, sb = rng.uniform(0, 25), rng.uniform(0, 60)
        p, q, r = rng.uniform(-0.4, 0.4, 3)
        out.append((a, b, dh, da, dr, lef, sb, p, q, r))
    return out


def _extrapolated(alpha: float, lef: float) -> bool:
    """alpha beyond the last row (45 deg) of the '.lef' tables with a nonzero flap weight."""
    return alpha > 45.0 and lef < 25.0


# ---- V1: re-transcription -------------------------------------------------------------------
def _case_value(case: dict, cell: dict) -> float:
    m = next(x for x in case["measurements"] if x["id"] == cell["id"])
    cols = [c["name"] for c in m["columns"]]
    want = float(cell["column"].split()[-1]) if cell["column"].split()[-1][-1].isdigit() else None
    if want is None:  # 1-D table: the single value column
        j = 1
    else:
        j = next(i for i, c in enumerate(cols) if i > 0 and float(c.split()[-1]) == want)
    row = next(r for r in m["rows"] if float(r[0]) == cell["row_key"])
    return float(row[j])


def test_v1_table3_blind_sample_matches_after_adjudication() -> None:
    """229 cells drawn by seed 20261212, read blind; the one first-pass mismatch was re-read as
    the plan requires and was the verifier's misread. 0 errors in 229 (95 % upper bound 1.30 %)."""
    case = json.loads((ROOT / "validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json")
                      .read_text())  # fmt: skip
    sample = _json("table3_sample.json")
    adj = {
        (c["id"], c["row_key"], c["column"]): c for c in _json("table3_adjudication.json")["cells"]
    }
    first_pass, final = [], []
    for cell in sample["cells"]:
        repo = _case_value(case, cell)
        read = float(cell["as_printed"])
        if read != repo:
            first_pass.append(cell)
        key = (cell["id"], cell["row_key"], cell["column"])
        if key in adj:
            assert adj[key]["blind_reading"] == cell["as_printed"]
            read = float(adj[key]["re_read"])
        if read != repo:
            final.append((cell, repo))
    n = len(sample["cells"])
    assert n == 229 and sample["unreadable"] == 0
    assert len(first_pass) == 1 and first_pass[0]["id"] == "Cl.da=20.lef"
    assert final == []
    assert {c["id"] for c in sample["cells"]} >= {"eta.dh", "dCm.ds", "CXq", "Cl.da=20.lef"}
    bound = 1.0 - 0.05 ** (1.0 / n)
    assert bound == pytest.approx(0.01300, abs=5e-5)
    print(f"[measure] V1 Table III: {n} cells, first pass {len(first_pass)} mismatch, "
          f"after re-read 0 errors; 95% upper bound {bound:.4%}")  # fmt: skip


def test_v1_table1_and_appendix_a_match_source_data() -> None:
    src = json.loads((ROOT / "data/reference/f16-tp1538/source-data.json").read_text())
    num = re.compile(r"\d*\.?\d+")
    reads = _json("table1_appendix_a.json")["reads"]
    for r in reads:
        i = r["source_data_index"]
        printed = (
            src["lef_schedule"]["as_printed"]
            if i == "lef_schedule"
            else src["values"][i]["as_printed"]
        )
        assert [float(x) for x in num.findall(r["as_printed"])] == [
            float(x) for x in num.findall(printed)
        ], r
    assert len(reads) == 27


def test_v1_table1_exact_conversions_in_the_model(model: dict) -> None:
    lb, slugft2, ft = 0.45359237, 1.3558179483314004, 0.3048
    m = model["mass"]
    assert m["mass"] == pytest.approx(20500 * lb, rel=1e-12)
    for k, v in (("ixx", 9496), ("iyy", 55814), ("izz", 63100), ("ixz", 982)):
        assert m["inertia"][k] == pytest.approx(v * slugft2, rel=1e-12)
    ref = model["reference"]
    assert ref["b"] == pytest.approx(30 * ft, rel=1e-12)
    assert ref["S"] == pytest.approx(300 * ft * ft, rel=1e-12)
    assert ref["cbar"] == pytest.approx(11.32 * ft, rel=1e-12)


# ---- V2: independent build-up ----------------------------------------------------------------
GRID_A = [-20, -15, -10, -5, 0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 70, 80, 90]
GRID_B = [-30, -25, -20, -15, -10, -8, -6, -4, -2, 0, 2, 4, 6, 8, 10, 15, 20, 25, 30]


def test_v2_buildup_grid(doc: dict) -> None:
    """(a) every Table III alpha x beta point x 5 delta_h x 2 settings: 22 800 values."""
    worst_in, n_in, n_out, worst_out = 0.0, 0, 0, 0.0
    for a in GRID_A:
        for b in GRID_B:
            for dh in (-25, -10, 0, 10, 25):
                for s in ((0, 0, 25, 0, 0, 0, 0), (20, 30, 10, 60, 0.1, 0.1, 0.1)):
                    mine = vb.coefficients(a, b, dh, *s)
                    repo = _repo_coefs(doc, a, b, dh, *s)
                    e = max(abs(mine[k] - repo[k]) for k in K6)
                    if _extrapolated(a, s[2]):
                        n_out += 6
                        worst_out = max(worst_out, e)
                    else:
                        n_in += 6
                        worst_in = max(worst_in, e)
    assert n_in + n_out == 22800
    assert worst_in <= 1e-12
    print(f"[measure] V2(a) grid: {n_in} values in the tables' range, worst {worst_in:.2e}; "
          f"{n_out} values with alpha > 45, lef < 25: worst {worst_out:.3g}")  # fmt: skip


def test_v2_buildup_random_off_grid(doc: dict) -> None:
    """(b) 3000 random points. Agreement to 1e-12 wherever the tables are used inside their
    range; every larger difference lies at alpha > 45 deg with lef < 25 deg (observation O-1)."""
    worst_in, outside = 0.0, []
    for pt in _random_points(3000):
        mine = vb.coefficients(*pt)
        repo = _repo_coefs(doc, *pt)
        e = max(abs(mine[k] - repo[k]) for k in K6)
        if _extrapolated(pt[0], pt[5]):
            outside.append(e)
        else:
            worst_in = max(worst_in, e)
    assert worst_in <= 1e-12
    assert max(outside) > 1e-3  # the two extrapolations really differ there
    print(f"[measure] V2(b) random: {3000 - len(outside)} points in range, worst {worst_in:.2e}; "
          f"{len(outside)} points at alpha > 45, lef < 25: worst {max(outside):.3g}, "
          f"{sum(e > 1e-12 for e in outside)} above 1e-12")  # fmt: skip


def test_v2_extrapolation_difference_example(doc: dict) -> None:
    """O-1: at alpha = 66.6 deg the repository holds the whole flap increment at its alpha = 45
    value; the verifier holds only the '.lef' table. Identical at lef = 25 (zero weight)."""
    mine0 = vb.coefficients(66.6, 5.0, 0.0, lef=0.0)["CZ"]
    repo0 = _repo_coefs(doc, 66.6, 5.0, lef=0.0)["CZ"]
    assert abs(mine0 - repo0) > 0.2
    assert vb.coefficients(66.6, 5.0, 0.0, lef=25.0)["CZ"] == pytest.approx(
        _repo_coefs(doc, 66.6, 5.0, lef=25.0)["CZ"], abs=1e-12)  # fmt: skip


def _rust_sample(model: dict, pt: tuple[float, ...], vt: float = 120.0, alt: float = 5000.0):
    from aeroforge import dynamics

    a, b, dh, da, dr, lef, sb, p, q, r = pt
    rf = model["reference"]
    S, B, C = rf["S"], rf["b"], rf["cbar"]
    al, be = math.radians(a), math.radians(b)
    ctl = {"stabilator": math.radians(dh), "aileron": math.radians(da), "rudder": math.radians(dr),
           "lef": math.radians(lef), "speedbrake": math.radians(sb), "throttle": 0.0}  # fmt: skip
    rates = [p * 2 * vt / B, q * 2 * vt / C, r * 2 * vt / B]
    vbody = vt * np.array([math.cos(al) * math.cos(be), math.sin(be), math.sin(al) * math.cos(be)])
    tel = dynamics.simulate(model, {
        "schema": "aeroforge.dynamics_scenario/1",
        "initial": {"type": "euler", "position_ned": [0.0, 0.0, -alt], "velocity_body": vbody.tolist(),
                    "euler": [0.0, 0.0, 0.0], "rates": rates, "controls": ctl},
        "dt": 1e-4, "duration": 1e-4, "integrator": {"type": "rk4"},
    })  # fmt: skip
    t = {k: float(v[0]) for k, v in tel.channels.items()}
    assert t["t"] == 0.0 and t["thrust"] == 0.0
    vt0, qs = t["airspeed"], t["qbar"] * S
    surf = {n: t.get(f"act_{n}", ctl[n]) for n in ctl if n != "throttle"}
    seen = (math.degrees(t["alpha"]), math.degrees(t["beta"]), math.degrees(surf["stabilator"]),
            math.degrees(surf["aileron"]), math.degrees(surf["rudder"]), math.degrees(surf["lef"]),
            math.degrees(surf["speedbrake"]), rates[0] * B / (2 * vt0), rates[1] * C / (2 * vt0),
            rates[2] * B / (2 * vt0))  # fmt: skip
    coefs = np.array([t["Fx"] / qs, t["Fy"] / qs, t["Fz"] / qs,
                      t["L"] / (qs * B), t["M"] / (qs * C), t["N"] / (qs * B)])  # fmt: skip
    return seen, coefs


def test_v2_rust_element_matches_verifier_buildup(model: dict, doc: dict) -> None:
    """(c) the first 32 random points through the Rust element (zero thrust, first sample):
    against the verifier's build-up where the tables are used in range, and against the
    repository's Python evaluator at the points beyond alpha = 45 deg with lef < 25 deg."""
    worst_in, worst_out, n_in = 0.0, 0.0, 0
    for pt in _random_points(32):
        seen, rust = _rust_sample(model, pt)
        assert max(abs(x - y) for x, y in zip(seen, pt, strict=True)) < 1e-9
        if _extrapolated(seen[0], seen[5]):
            c = _repo_coefs(doc, *seen)
            worst_out = max(worst_out, float(np.max(np.abs(np.array([c[k] for k in K6]) - rust))))
            continue
        c = vb.coefficients(*seen)
        worst_in = max(worst_in, float(np.max(np.abs(np.array([c[k] for k in K6]) - rust))))
        n_in += 1
    assert n_in >= 16
    assert worst_in <= 1e-12 and worst_out <= 1e-12
    print(f"[measure] V2(c) Rust vs verifier: {n_in} of 32 points in range, worst {worst_in:.2e}; "
          f"Rust vs repository Python at the other {32 - n_in}: worst {worst_out:.2e}")  # fmt: skip


def test_v2_rust_cg_transfer() -> None:
    """xcg = 0.30 against the Appendix B transfer terms, 8 random points (points 33-40)."""
    m35, m30 = f16.dynamics_model(), f16.dynamics_model(xcg=0.30)
    rf = m35["reference"]
    worst = 0.0
    for pt in _random_points(40)[32:]:
        _, c35 = _rust_sample(m35, pt)
        _, c30 = _rust_sample(m30, pt)
        worst = max(worst, float(np.max(np.abs(c30[[0, 1, 2, 3]] - c35[[0, 1, 2, 3]]))),
                    abs((c30[4] - c35[4]) - c35[2] * (0.35 - 0.30)),
                    abs((c30[5] - c35[5]) + c35[1] * (0.35 - 0.30) * rf["cbar"] / rf["b"]))  # fmt: skip
    assert worst <= 1e-12
    print(f"[measure] V2 CG transfer (xcg 0.30), 8 points: worst {worst:.2e}")


# ---- V3/V4: trims and lateral eigenvalues ----------------------------------------------------
@pytest.fixture(scope="module")
def trims(model: dict) -> dict:
    out = {}
    for al in ALPHAS:
        st = f16.trim_1g_at_alpha(model, math.radians(al), 9144.0)
        repo = np.array([complex(*z) for z in f16.lateral_modes(model, st)["eigenvalues"]])
        out[al] = (vf.trim_1g(al), st, repo)
    return out


def _sorted(e) -> list[complex]:
    return sorted(e, key=lambda z: (round(z.real, 6), z.imag))


@pytest.mark.parametrize("alpha", ALPHAS)
def test_v3_trim_matches_repository(trims: dict, alpha: int) -> None:
    tr, st, _ = trims[alpha]
    assert vf.residual(tr) < 1e-9
    assert abs(tr.v / st.spec["airspeed"] - 1.0) <= 1e-6
    assert abs(tr.dh - math.degrees(st.trim.controls["stabilator"])) <= 1e-5
    assert abs(tr.lef - st.lef_deg) <= 1e-5


@pytest.mark.parametrize("alpha", ALPHAS)
def test_v4_lateral_eigenvalues_match_repository(trims: dict, alpha: int) -> None:
    tr, _, repo = trims[alpha]
    mine = vf.lateral_eigs(tr)
    for a, b in zip(_sorted(mine), _sorted(repo), strict=True):
        assert abs(a - b) <= 1e-5 + 1e-4 * abs(b)
    jac = vf.jacobian(tr)
    assert np.max(np.abs(jac[np.ix_(vf.LAT, vf.LON)])) < 1e-9  # lateral rows ignore lon states


def test_v4_step_study(trims: dict) -> None:
    """Pre-registered: eigenvalues agree across steps 1e-2..1e-5 to 1e-6 1/s. Measured: steps
    1e-3..1e-5 agree with 1e-4 to <= 4e-8; the 1e-2 step misses by 2-4e-6 (central-difference
    truncation, O(h^2)). The verifier's own criterion is therefore not met at 1e-2 (Part 2)."""
    worst = {}
    for al in ALPHAS:
        tr = trims[al][0]
        ref = _sorted(vf.lateral_eigs(tr, 1e-4))
        for h in (1e-2, 1e-3, 1e-5):
            d = max(abs(a - b) for a, b in zip(_sorted(vf.lateral_eigs(tr, h)), ref, strict=True))
            worst[h] = max(worst.get(h, 0.0), d)
    assert worst[1e-3] <= 1e-6 and worst[1e-5] <= 1e-6
    assert 1e-6 < worst[1e-2] < 1e-5
    print("[measure] V4 step study, max |d lambda| vs h=1e-4: "
          + ", ".join(f"h={h:g}: {v:.1e}" for h, v in sorted(worst.items())))  # fmt: skip


# ---- V5: Fig. 15 benchmark -------------------------------------------------------------------
def _modes(eigs) -> dict[str, float]:
    c = vf.classify(np.asarray(eigs))
    out = {"dutch_roll.period": c["dutch_roll"]["period"],
           "dutch_roll.inv_t_half": c["dutch_roll"]["inv_t_half"]}  # fmt: skip
    if "roll" in c:
        out["roll.inv_t_half"] = c["roll"]["inv_t_half"]
        out["spiral.inv_t_half"] = c["spiral"]["inv_t_half"]
    return out


_FV2 = pytest.mark.xfail(strict=True, reason=(
    "FV-2 (medium): at alpha 25 and 30 deg the model's roll and spiral roots form a complex pair; "
    "TP 1538 Fig. 15 shows two real roots, so the comparison fails. Cause not determined."))  # fmt: skip
_FIG15_CASES = [
    pytest.param(q, a, marks=_FV2) if a in (25, 30) and q.startswith(("roll", "spiral")) else (q, a)
    for q in FIG15_TOL
    for a in ALPHAS
]


@pytest.mark.parametrize(("quantity", "alpha"), _FIG15_CASES)
def test_v5_fig15_sas_off(trims: dict, dig: dict, quantity: str, alpha: int) -> None:
    rel, floor = FIG15_TOL[quantity]
    panel = dig[quantity]
    ref = next(p["value"] for p in panel["points"] if p["alpha_nominal"] == alpha)
    model_value = _modes(vf.lateral_eigs(trims[alpha][0])).get(quantity)
    assert model_value is not None, "no real root"
    assert abs(model_value - ref) <= max(rel * abs(ref), floor) + panel["u_read"]


def test_v5_text_all_sas_off_modes_stable(trims: dict) -> None:
    """PDF p.19: 'all three modes are stable for values of alpha up to 30 deg'."""
    for al in ALPHAS:
        assert np.all(vf.lateral_eigs(trims[al][0]).real < 0)
        assert np.all(trims[al][2].real < 0)


def test_v5_post_hoc_local_axis_values_change_no_verdict(trims: dict, dig: dict) -> None:
    """Post hoc: the values measured from the local axis line give the same 20 passes."""
    for key in ("value", "value_local_axis"):
        passed = set()
        for q, (rel, floor) in FIG15_TOL.items():
            for p in dig[q]["points"]:
                m = _modes(vf.lateral_eigs(trims[int(p["alpha_nominal"])][0])).get(q)
                if (
                    m is not None
                    and abs(m - p[key]) <= max(rel * abs(p[key]), floor) + dig[q]["u_read"]
                ):
                    passed.add((q, int(p["alpha_nominal"])))
        assert len(passed) == 20, key
        assert not any(a in (25, 30) and q.startswith(("roll", "spiral")) for q, a in passed)


# ---- V6: deep stall --------------------------------------------------------------------------
def test_v6_deep_stall_trims(doc: dict) -> None:
    """PDF p.17: trims at alpha = 66 deg with delta_h = -25 deg and a weak stable trim at
    alpha = 60 deg with full nose-down stabilator; +-2 deg (plan, unchanged)."""
    for dh, target in ((-25.0, 66.0), (25.0, 60.0)):
        mine = vf.cm_zeros(dh)
        repo = f16.pitch_trim_alphas(doc, math.radians(dh))
        assert len(mine) == len(repo)
        for (a, stable), r in zip(mine, repo, strict=True):
            assert abs(a - r["alpha_deg"]) <= 1e-6 and stable == r["stable"]
        stable_zeros = [a for a, s in mine if s]
        assert len(stable_zeros) == 1 and abs(stable_zeros[0] - target) <= 2.0
        print(f"[measure] V6 delta_h {dh:+.0f}: zeros {[(round(a, 2), s) for a, s in mine]}")


# ---- V7: static margin -----------------------------------------------------------------------
_FV1 = pytest.mark.xfail(strict=True, reason=(
    "FV-1 (medium): static margin with the plan's scheduled flap is -0.36 %, outside TP 1538's "
    "'approximately -4 percent' +- 1.5 points; TP 1538's Figs. 9 and 10 are drawn at "
    "delta_lef = 25 deg, not on the schedule."))  # fmt: skip


@_FV1
def test_v7_static_margin_benchmark() -> None:
    assert abs(vf.static_margin("schedule") - (-0.04)) <= 0.015


def test_v7_static_margin_values(doc: dict) -> None:
    sm = {m: vf.static_margin(m) for m in ("schedule", "0", "25")}
    assert sm["schedule"] == pytest.approx(f16.static_margin(doc), abs=1e-12)
    assert sm["schedule"] == pytest.approx(-0.0036, abs=5e-5)
    assert sm["0"] == pytest.approx(-0.0393, abs=5e-5)
    assert sm["25"] == pytest.approx(-0.0237, abs=5e-5)
    print("[measure] V7 SM: " + ", ".join(f"{k} {v:.4%}" for k, v in sm.items()))


def _sched(a: float) -> float:
    return min(max(1.38 * a + 1.45, 0.0), 25.0)


_FLAP_STATES = {"schedule": _sched, "lef 0": lambda a: 0.0, "lef 25": lambda a: 25.0}


def _rms(panel: dict, idx: int, flap) -> float:
    r = [
        vf.cm_cl(p["alpha_nominal"], flap(p["alpha_nominal"]))[idx] - p["value"]
        for p in panel["points"]
    ]
    return float(np.sqrt(np.mean(np.square(r))))


def _identify(panel: dict, idx: int) -> tuple[str, dict[str, float], bool]:
    rms = {k: _rms(panel, idx, f) for k, f in _FLAP_STATES.items()}
    best = min(rms, key=rms.get)
    ok = rms[best] <= panel["u_read"] and all(
        v >= 2 * rms[best] for k, v in rms.items() if k != best
    )
    return best, rms, ok


def test_v7_flap_state_of_figs_9_and_10(dig: dict) -> None:
    """Pre-registered rule: identified if the best RMS is within u_read and every other state's
    RMS is at least twice as large. Fig. 9 identifies delta_lef = 25 deg. Fig. 10 is
    undetermined under the rule (best: 25 deg, RMS 1.5 x u_read), schedule and 0 deg are 4x and
    11x worse."""
    best9, rms9, ok9 = _identify(dig["fig9.cl"], 1)
    best10, rms10, ok10 = _identify(dig["fig10.cm_dh0"], 0)
    assert (best9, ok9) == ("lef 25", True)
    assert (best10, ok10) == ("lef 25", False)
    assert rms10["lef 25"] < 1.5 * dig["fig10.cm_dh0"]["u_read"]
    assert rms10["schedule"] > 4 * rms10["lef 25"] and rms10["lef 0"] > 10 * rms10["lef 25"]
    print(f"[measure] V7 Fig. 9 RMS {rms9} (u {dig['fig9.cl']['u_read']:.4f}); "
          f"Fig. 10 RMS {rms10} (u {dig['fig10.cm_dh0']['u_read']:.4f})")  # fmt: skip


def test_v7_figure_implied_static_margin(dig: dict) -> None:
    """SM from the digitised figures themselves: -(Cm(10)-Cm(0))/(CL(10)-CL(0)), Fig. 10 and
    Fig. 9 (alpha = 0 circle read from its extents). -2.7 % +- 0.5; the model at lef = 25 deg
    (-2.37 %) agrees with it; the scheduled flap (-0.36 %) and lef = 0 (-3.93 %) do not."""
    f10 = {p["alpha_nominal"]: p["value"] for p in dig["fig10.cm_dh0"]["points"]}
    f9 = {p["alpha_nominal"]: p["value"] for p in dig["fig9.cl"]["points"]}
    f9[0.0] = dig["fig9.cl"]["alpha0_by_extents"]["value"]
    u10, u9 = dig["fig10.cm_dh0"]["u_read"], dig["fig9.cl"]["u_read"]
    dcm, dcl = f10[10.0] - f10[0.0], f9[10.0] - f9[0.0]
    sm = -dcm / dcl
    u = math.sqrt(2 * u10**2 / dcl**2 + 2 * u9**2 * dcm**2 / dcl**4)
    assert sm == pytest.approx(-0.0272, abs=5e-4) and u == pytest.approx(0.0048, abs=5e-4)
    assert abs(vf.static_margin("25") - sm) <= u
    assert abs(vf.static_margin("schedule") - sm) > 3 * u
    assert abs(vf.static_margin("0") - sm) > 2 * u
    print(f"[measure] V7 figure-implied SM {sm:.4%} +- {u:.4%}")


# ---- V8: roll/spiral diagnostics -------------------------------------------------------------
def _pair_from_fig(dig: dict, alpha: int) -> tuple[float, float]:
    lr = (
        -next(p["value"] for p in dig["roll.inv_t_half"]["points"] if p["alpha_nominal"] == alpha)
        * LN2
    )
    ls = (
        -next(p["value"] for p in dig["spiral.inv_t_half"]["points"] if p["alpha_nominal"] == alpha)
        * LN2
    )
    return lr + ls, lr * ls


def _pair_from_model(eigs) -> tuple[float, float]:
    im_max = max(abs(e.imag) for e in eigs)
    rs = [e for e in eigs if abs(abs(e.imag) - im_max) > 1e-9]
    return float(sum(rs).real), float((rs[0] * rs[1]).real)


def test_v8_roll_spiral_discriminant(trims: dict, dig: dict) -> None:
    """TP 1538's own pair at alpha 25/30 is at the edge of coalescence ((s^2-4p)/s^2 < 0.01 by
    the verifier's reading); the model's is negative. With the verifier's reading the sums agree
    within 11 % and the model's product is 20-29 % larger."""
    for al in (25, 30):
        s_m, p_m = _pair_from_model(vf.lateral_eigs(trims[al][0]))
        s_f, p_f = _pair_from_fig(dig, al)
        assert (s_m**2 - 4 * p_m) / s_m**2 < -0.4
        assert 0.0 <= (s_f**2 - 4 * p_f) / s_f**2 < 0.01
        assert abs(s_m / s_f - 1) < 0.11 and 0.19 < p_m / p_f - 1 < 0.30
        print(
            f"[measure] V8 alpha {al}: model s {s_m:.4f} p {p_m:.5f}; Fig. 15 s {s_f:.4f} p {p_f:.5f}"
        )


@pytest.mark.parametrize("alpha", (25, 30))
def test_v8_coalescence_survives_sensitivities(trims: dict, alpha: int) -> None:
    """(a) L = W trim speed, (b) +-4 deg beta secant, (c) Ixz = 0, (e) flap 0 and 25 deg: the pair
    stays complex in every case. (d) stability axes reproduce the body-axis roots to 1e-9."""
    tr = trims[alpha][0]
    body = vf.lateral_eigs(tr)
    stab = np.linalg.eigvals(vf.stability_lateral(tr))
    assert max(abs(a - b) for a, b in zip(_sorted(stab), _sorted(body), strict=True)) < 1e-9
    cases = {
        "a": vf.lateral_eigs(vf.trim_1g(alpha, thrust_in_lift=False)),
        "b": np.linalg.eigvals(vf.stability_lateral(tr, beta_step=math.radians(4.0))),
        "c": vf.lateral_eigs(tr, ixz=0.0),
        "e0": vf.lateral_eigs(vf.trim_1g(alpha, lef_fixed=0.0)),
        "e25": vf.lateral_eigs(vf.trim_1g(alpha, lef_fixed=25.0)),
    }
    for k, e in cases.items():
        assert sum(abs(z.imag) > 1e-9 for z in e) == 4, k


# FV-3 (medium) was: "the repository's Fig. 15 digitisation does not correct the scan's rotation
# (axes tilted 5-11 px per 1000 px in the raw render); values far from the y axis are biased high
# by up to ~0.07 (roll, alpha 30) and its reading_uncertainty omits this. The report's
# trace/product diagnosis (sec. 4.2) rests on those values." 2026-12-12: tilt part fixed;
# zero-offset residual left for verifier review. The repository's digitisation now deskews each
# panel (fig15_digitise.py, step 2) and keeps the superseded raw reading as
# ``value_uncorrected``; the report's sec. 4.2 was revised. The raw agreement check below stays a
# strict xfail for the zero-offset residual; the other tests check the corrected reading.
REPO_FIG15 = ROOT / "data/reference/f16-tp1538/fig15-sas-off.digitised.json"


def _repo_pair(repo: dict, alpha: int, key: str = "value") -> tuple[float, float]:
    lr = -next(p[key] for p in repo["roll.inv_t_half"]["points"] if p["alpha_deg"] == alpha) * LN2
    ls = -next(p[key] for p in repo["spiral.inv_t_half"]["points"] if p["alpha_deg"] == alpha) * LN2
    return lr + ls, lr * ls


_FV3_ZERO = pytest.mark.xfail(strict=True, reason=(
    "FV-3 tilt part fixed; a constant zero offset of about +0.012 remains in the Dutch-roll "
    "1/t1/2 panel (ticks-only calibration vs the drawn axis line, present at alpha 5 deg before "
    "and after the deskew); exceeds the combined uncertainty at alpha 5 deg (+0.0112) and "
    "alpha 20 deg (+0.0125); verdicts unaffected (20/24 either way)"))  # fmt: skip


@_FV3_ZERO
def test_v8_repository_fig15_digitisation_agrees_with_verifier(dig: dict) -> None:
    """The repository's published values (the ones run_validation.py compares) against the
    verifier's local-axis reading, within the two reading uncertainties."""
    repo = json.loads(REPO_FIG15.read_text())
    for q, panel in repo["panels"].items():
        u = panel["reading_uncertainty"] + dig[q]["u_read"]
        for a, b in zip(panel["points"], dig[q]["points"], strict=True):
            assert abs(a["value"] - b["value_local_axis"]) <= u, (q, a["alpha_deg"])


def test_v8_post_hoc_repository_fig15_agrees_with_verifier_on_a_common_zero(dig: dict) -> None:
    """Post hoc (FV-3 fix round): the same comparison with both readings referred to the drawn
    x-axis line as zero, i.e. the repository's value minus the value its own tick calibration
    gives that line (``calibration.x_axis_line_value``: +0.012 Dutch-roll 1/t_half, -0.038 s
    period, +0.005 roll, +0.001 spiral). This isolates the shape of the reading (tilt, scale,
    symbol centres). By construction it cannot see the tick-fit intercept, which is what the
    strict xfail above still records; it does not check the published values.
    """
    repo = json.loads(REPO_FIG15.read_text())
    assert repo["deskewed"] is True
    for q, panel in repo["panels"].items():
        u = panel["reading_uncertainty"] + dig[q]["u_read"]
        z = panel["calibration"]["x_axis_line_value"]
        for a, b in zip(panel["points"], dig[q]["points"], strict=True):
            assert abs(a["value"] - z - b["value_local_axis"]) <= u, (q, a["alpha_deg"])


def test_v8_repository_fig15_offsets_follow_the_scan_rotation(dig: dict) -> None:
    """Supports FV-3 (post hoc): the superseded repository reading (``value_uncorrected``, the
    one under test when FV-3 was raised) minus the verifier's differs by an amount that grows
    with the distance from the y axis at the rate the raw scan tilt predicts (tilt x units per
    px): fitted slope / predicted slope within 0.9-1.1 for Dutch-roll 1/t_half, roll and spiral
    (1.43 for the period, whose differences are small against its reading uncertainty). Up to a
    constant calibration offset per panel, the tilt explains every difference within the two
    readings' uncertainties. The corrected reading (``value``) has no such slope left (fitted /
    predicted within +-0.15 for the same three panels)."""
    repo = json.loads(REPO_FIG15.read_text())
    ratios: dict[str, dict[str, float]] = {"value_uncorrected": {}, "value": {}}
    for key in ratios:
        for q, panel in repo["panels"].items():
            d = dig[q]
            u = panel["reading_uncertainty"] + d["u_read"]
            x = np.array([b["px"][0] - d["y_axis_px"] for b in d["points"]])
            diff = np.array([a[key] - b["value_local_axis"]
                             for a, b in zip(panel["points"], d["points"], strict=True)])  # fmt: skip
            slope = -d["raw_render_axis_tilt_px_per_1000"] / 1000.0 * d["units_per_px"]
            if key == "value_uncorrected":
                rest = diff - slope * x
                assert np.max(np.abs(rest - rest.mean())) <= u, q
            else:
                assert np.max(np.abs(diff - diff.mean())) <= u, q
            ratios[key][q] = float(np.polyfit(x, diff, 1)[0] / slope)
    for q in ("dutch_roll.inv_t_half", "roll.inv_t_half", "spiral.inv_t_half"):
        assert 0.9 <= ratios["value_uncorrected"][q] <= 1.1, (q, ratios)
        assert abs(ratios["value"][q]) <= 0.15, (q, ratios)
    print(f"[measure] FV-3 fitted/predicted slope: {ratios}")


def test_v8_report_sum_product_claim_with_both_readings(trims: dict, dig: dict) -> None:
    """Report sec. 4.2 as revised for FV-3 (2026-12-12). With the repository's corrected reading,
    at alpha = 25 and 30 deg the model's roll+spiral sum is 6.8 % and 11.6 % smaller in magnitude
    and its product 25 % and 16 % larger (the report's figures, checked to +-0.5 points). The
    verifier's reading gives the same qualitative picture (sum smaller, product larger, both by
    more than 4 %). The withdrawn claim "the product agrees to 0.4 % at alpha = 25 deg and 8 % at
    30 deg" held only for the tilted reading (``value_uncorrected``), which is checked too."""
    repo = json.loads(REPO_FIG15.read_text())["panels"]
    report = {25: (0.068, 0.25), 30: (0.116, 0.16)}  # sum deficit, product excess (sec. 4.2)
    for al in (25, 30):
        s_m, p_m = _pair_from_model(vf.lateral_eigs(trims[al][0]))
        s_f, p_f = _repo_pair(repo, al)
        assert abs((1 - s_m / s_f) - report[al][0]) <= 0.005, (al, s_m, s_f)
        assert abs((p_m / p_f - 1) - report[al][1]) <= 0.005, (al, p_m, p_f)
        s_v, p_v = _pair_from_fig(dig, al)
        assert 1 - s_m / s_v > 0.04 and p_m / p_v - 1 > 0.04, (al, s_m, s_v, p_m, p_v)
        s_u, p_u = _repo_pair(repo, al, "value_uncorrected")  # the superseded claim's basis
        assert abs(p_m / p_u - 1) <= 0.08 and 0.17 <= 1 - s_m / s_u <= 0.23
