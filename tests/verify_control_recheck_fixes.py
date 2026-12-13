"""Re-check of the individual fixes D4, D5, D6 and the optional control-extra packaging/licence change.

Expectations (fixed before running)
-----------------------------------
* D4: ``analyse`` raises ``ValueError`` for each of: an unknown measured channel, an actuator
  the plant does not have, and a step pair naming a missing input or output. No false
  positive on any of the seven autopilot workflow specs.
* D5: a discrete pole at ``z = 0`` gives ``zeta = 1``, ``wn = inf`` and ``time_constant = 0``.
  This is the limit of ``ln(z)/dt`` from **any** direction, checked numerically along four
  rays. ``summary()['min_damping']`` and the Monte Carlo ``min_damping`` are finite.
* D6: the default altitude-hold design with autothrottle carries a structured
  ``trim_at_limit`` flag (severity ``error``) for the throttle, and ``status ==
  "unvalidated"``. Passing a mid-range throttle trim removes the flag.
  ``trim_policy="raise"`` refuses.
* Optional ``control`` extra (python-control + matplotlib):
  - ``import aeroforge`` loads neither ``control`` nor ``matplotlib`` (fresh interpreter).
  - ``import aeroforge.control`` with python-control unavailable raises ``ImportError`` naming
    ``aeroforge[control]``.
  - python-control is not a base dependency, only the ``control`` extra.
  - ``THIRD_PARTY_NOTICES.md`` gives every package of matplotlib's dependency closure scope
    ``extra:control`` and none of them ``runtime``.
  - The control path does not load ``matplotlib._qhull``, whose not being loaded is part of the
    acceptance evidence.
  - Every licence ID on the review list that comes from matplotlib's expression occurs in the
    matplotlib expression.
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import numpy as np
import pytest
from control_models import lateral, longitudinal

from aeroforge.control import autopilot
from aeroforge.control.analysis import analyse
from aeroforge.control.lti import modes_from_poles

ROOT = Path(__file__).resolve().parents[1]
TS = 0.02


# --------------------------------------------------------------------------------------
# D4
# --------------------------------------------------------------------------------------
def _pid(measured, output, ref=None):
    return {"type": "pid", "id": f"b_{output}", "measured": measured,
            "reference": ref or {"constant": 0.0}, "gains": {"kp": -0.5}, "ts": TS,
            "output": output}


def _spec(*blocks):
    return {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": list(blocks)}


@pytest.mark.parametrize("spec,pairs,msg", [
    (_spec(_pid("nz", "elevator")), (), "does not output"),
    (_spec(_pid("theta", "flap")), (), "not plant"),
    (_spec(_pid("theta", "elevator", {"channel": "cmd_theta"})), [("cmd_typo", "theta")],
     "external input"),
    (_spec(_pid("theta", "elevator", {"channel": "cmd_theta"})), [("cmd_theta", "nz")],
     "not a plant output"),
])
def test_d4_channel_errors(spec, pairs, msg):
    m = longitudinal()
    with pytest.raises(ValueError, match=msg):
        analyse(m, spec, step_pairs=pairs)


@pytest.mark.parametrize("fn,mdl", [
    (autopilot.pitch_damper, longitudinal), (autopilot.pitch_attitude_hold, longitudinal),
    (autopilot.altitude_hold, longitudinal), (autopilot.airspeed_hold_throttle, longitudinal),
    (autopilot.yaw_damper, lateral), (autopilot.roll_attitude_hold, lateral),
    (autopilot.heading_hold, lateral)])
def test_d4_no_false_positive_on_workflows(fn, mdl):
    d = fn(mdl(), ts=TS)
    analyse(mdl(), d.spec)  # must not raise


# --------------------------------------------------------------------------------------
# D5
# --------------------------------------------------------------------------------------
def test_d5_deadbeat_pole_is_the_limit_from_every_direction():
    (m0,) = modes_from_poles([0.0], dt=TS)
    assert (m0.zeta, m0.wn, m0.time_constant) == (1.0, math.inf, 0.0)
    # limit check: z = r e^{j phi}, r -> 0, along four rays (incl. the negative real axis)
    for phi in (0.0, 1.0, 2.5, math.pi):
        zs = [r * complex(math.cos(phi), math.sin(phi)) for r in (1e-50, 1e-200, 1e-300)]
        zetas = [modes_from_poles([z], dt=TS)[0].zeta for z in zs]
        # exact: s = (ln r + j phi)/dt -> zeta = |ln r| / sqrt(ln^2 r + phi^2) -> 1 as r -> 0
        exact = [abs(math.log(abs(z))) / math.hypot(math.log(abs(z)), phi) for z in zs]
        assert zetas == pytest.approx(exact, rel=1e-12)
        assert 1 - zetas[-1] <= 1 - zetas[0] and 1 - zetas[-1] < 1.1e-5


def test_d5_summary_and_monte_carlo_min_damping_finite():
    from aeroforge.control.robustness import Normal, monte_carlo
    spec = _spec({"type": "pid", "id": "pd", "measured": "q", "reference": {"constant": 0.0},
                  "gains": {"kp": 0.1, "kd": 0.01}, "ts": TS, "output": "elevator",
                  "derivative": {"source": "measurement", "tf": 0.0}})
    an = analyse(longitudinal(), spec)
    assert np.any(an.poles_z == 0) or np.min(np.abs(an.poles_z)) < 1e-12
    assert math.isfinite(an.summary()["min_damping"])

    def build(p):
        return longitudinal()

    res = monte_carlo(build, spec, {"x": Normal(0.0, 1.0)}, n=3, seed=1)
    assert np.all(np.isfinite(res.min_damping))


# --------------------------------------------------------------------------------------
# D6
# --------------------------------------------------------------------------------------
def test_d6_default_throttle_trim_flagged_and_policy():
    m = longitudinal()
    d = autopilot.altitude_hold(m, ts=TS)
    flags = [f for f in d.analysis.flags if f["code"] == "trim_at_limit"]
    assert any(f["channel"] == "throttle" and f["severity"] == "error" for f in flags)
    assert d.analysis.status == "unvalidated" and d.analysis.summary()["status"] == "unvalidated"
    with pytest.raises(ValueError, match="throttle"):
        analyse(m, d.spec, trim_policy="raise")
    d2 = autopilot.altitude_hold(m, ts=TS, trim={"throttle": 0.5})
    assert not [f for f in d2.analysis.flags if f["channel"] == "throttle"]
    assert d2.analysis.status == "ok"


# --------------------------------------------------------------------------------------
# Optional control extra (python-control + matplotlib)
# --------------------------------------------------------------------------------------
def _run(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True,
                          text=True, check=False)


def test_control_extra_base_import_is_lean():
    # On this branch the only base modules are aeroforge and its Rust extension _core.
    out = _run("""
        import sys, aeroforge, aeroforge._core
        print(sorted(m for m in sys.modules if m.split('.')[0] in ('control', 'matplotlib')))
    """)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_control_extra_missing_extra_message():
    out = _run("""
        import builtins, sys
        real = builtins.__import__
        def imp(name, *a, **k):
            if name == "control" or name.startswith("control."):
                raise ModuleNotFoundError("No module named 'control'")
            return real(name, *a, **k)
        builtins.__import__ = imp
        try:
            import aeroforge.control
        except ImportError as e:
            print("MSG", e)
            print("CAUSE", type(e.__cause__).__name__)
    """)
    assert "aeroforge[control]" in out.stdout and "optional 'control' extra" in out.stdout, out.stdout + out.stderr
    assert "CAUSE ModuleNotFoundError" in out.stdout


def test_control_extra_pyproject_extra():
    py = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert not any(d.startswith("control") for d in py["project"]["dependencies"])
    assert any(d.startswith("control") for d in py["project"]["optional-dependencies"]["control"])


def test_control_extra_notices_scope_matches_closure():
    txt = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    rows = {m.group(1): m.group(2) for m in re.finditer(r"^\| (\S+) \| \S+ \| ([^|]+) \|", txt,
                                                         re.M)}
    closure = ["control", "matplotlib", "contourpy", "cycler", "fonttools", "kiwisolver",
               "pillow", "pyparsing", "python-dateutil", "packaging", "tzdata"]
    for p in closure:
        assert "extra:control" in rows[p], (p, rows[p])
        assert "runtime" not in rows[p], (p, rows[p])
    assert "runtime" in rows["numpy"] and "runtime" in rows["scipy"]


def test_control_extra_control_path_does_not_load_qhull():
    out = _run("""
        import sys, warnings
        warnings.simplefilter('ignore')
        import control as ct
        from aeroforge.control import lti, autopilot
        from control_models import longitudinal
        s = ct.tf('s')
        lti.loop_margins(ct.ss(4 / ((s + 1) * (s + 2) * (s + 3))))
        autopilot.altitude_hold(longitudinal(), ts=0.02)
        print('QHULL', 'matplotlib._qhull' in sys.modules, 'matplotlib.tri' in sys.modules)
    """.replace("from control_models", f"sys.path.insert(0, {str(ROOT / 'tests')!r}); "
                "from control_models"))
    assert "QHULL False" in out.stdout, out.stdout + out.stderr


def test_control_extra_review_ids_come_from_matplotlib_expression():
    pol = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text())
    mpl = next(o for o in pol["override"] if o["name"] == "matplotlib")
    assert mpl.get("accepted") is True and mpl["status"] == "resolved"
    added = ["LicenseRef-Matplotlib", "LicenseRef-BaKoMa-Fonts", "LicenseRef-Gist-Yorick",
             "Bitstream-Charter", "MIT-Modern-Variant", "Qhull"]
    for lid in added:
        assert lid in pol["review"]["ids"] and lid in mpl["expression"]
        allowed = {i for cat in pol["allowed"].values() for i in cat["ids"]}
        assert lid not in allowed
