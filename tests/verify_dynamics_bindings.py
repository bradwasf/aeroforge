"""Independent verification of the ``aeroforge.dynamics`` Python bindings (verifier).

Checks the documented promises: errors from the Rust core surface as ``ValueError`` (never a
``PanicException`` or another type), non-finite inputs are rejected, and the GIL is released
during simulate / trim / linearise.

TOLERANCES / CRITERIA (fixed before the first run; report §1):
* T-PY-ERR: every invalid input listed below raises ``ValueError``.
* T-PY-GIL: while a call runs in a worker thread, a pure-Python counter thread must advance at
  >= 20 % of its free-running rate. With the GIL held for the whole call it would advance by at
  most a few switch intervals (5 ms each), i.e. ~0 % over a call lasting >= 0.2 s. Only
  ``simulate`` can be made long enough for this test; for ``trim`` and ``linearize`` (calls of
  ~1 ms) the release was checked by reading crates/aeroforge-py/src/dynamics.rs (``py.detach``).
"""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from aeroforge import dynamics as dyn

DATA = Path(__file__).resolve().parents[1] / "crates/aeroforge-dynamics/tests/data"
GA = DATA / "academic_ga.json"
LEVEL = {"airspeed": 50.0, "altitude": 1000.0}


def _sc(**kw):
    sc = {
        "initial": {"type": "trim", "spec": LEVEL},
        "dt": 0.01,
        "duration": 1.0,
    }
    sc.update(kw)
    return sc


@pytest.mark.parametrize(
    "call",
    [
        lambda: dyn.load_model('{"schema": "aeroforge.dynamics_model/1"}'),
        lambda: dyn.load_model("/nonexistent/model.json"),
        lambda: dyn.trim(GA, {"airspeed": -1.0, "altitude": 0.0}),
        lambda: dyn.trim(GA, json.dumps({"airspeed": math.nan, "altitude": 0.0})),
        lambda: dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0, "gamma": 0.3}),
        lambda: dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0, "bogus": 1}),
        lambda: dyn.linearize(GA, LEVEL, {"step": 0.5}),
        lambda: dyn.simulate(GA, _sc(dt=0.0)),
        lambda: dyn.simulate(GA, _sc(duration=1.005)),
        lambda: dyn.simulate(
            GA, _sc(inputs={"flaperon": [{"type": "step", "t0": 0, "amplitude": 1}]})
        ),
        lambda: dyn.simulate(
            GA,
            _sc(initial={"type": "state", "state": [0.0] * 17}),  # zero quaternion
        ),
        lambda: dyn.modes(np.array([[1.0, math.nan], [0.0, 1.0]])),
        lambda: dyn.modes(np.zeros((2, 3))),
        lambda: dyn.modes(np.eye(2), "bogus"),
    ],
)
def test_errors_map_to_value_error(call):
    with pytest.raises(ValueError):
        call()


def _counter_rate_during(fn) -> tuple[float, float, float]:
    """Return (counter increments per second while fn runs in a thread, free-running rate,
    duration of fn)."""
    stop = threading.Event()
    count = [0]

    def spin():
        while not stop.is_set():
            count[0] += 1

    # free-running rate
    t = threading.Thread(target=spin)
    t.start()
    time.sleep(0.2)
    stop.set()
    t.join()
    free = count[0] / 0.2

    stop.clear()
    count[0] = 0
    worker_done = threading.Event()
    elapsed = [0.0]

    def work():
        t0 = time.perf_counter()
        fn()
        elapsed[0] = time.perf_counter() - t0
        worker_done.set()

    w = threading.Thread(target=work)
    c = threading.Thread(target=spin)
    w.start()
    time.sleep(0.01)  # let the worker enter the native call
    c0 = count[0]
    c.start()
    worker_done.wait()
    n = count[0] - c0
    stop.set()
    c.join()
    w.join()
    return n / max(elapsed[0], 1e-9), free, elapsed[0]


def test_gil_released_during_simulate():
    # ~1e6 RK4 steps of the 17-state model (≈ 0.4 µs/step in release builds) so the call lasts
    # well over the 5 ms GIL switch interval
    sc = _sc(duration=10000.0, output_every=0)
    rate, free, dur = _counter_rate_during(lambda: dyn.simulate(GA, sc))
    print(f"T-PY-GIL simulate: {dur:.2f} s call, counter {rate:.3g}/s vs free {free:.3g}/s")
    assert dur >= 0.2, "call too short to test the GIL"
    assert rate >= 0.2 * free
