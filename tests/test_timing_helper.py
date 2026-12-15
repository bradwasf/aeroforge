"""tests/_timing.py on a coarse clock (#240): Windows' time.process_time steps by 1/64 s, a
quarter of the big-integer reference workload, and one run of it measured that coarsely set
the host-speed factor up to 25 % low. Simulated here with a clock that only moves in steps."""

from __future__ import annotations

import math

import pytest
from _timing import MIN_STEPS, clock_step, per_run, slowdown

STEP = 1 / 64  # Windows process_time


class CoarseClock:
    """A CPU clock that reads true time rounded down to ``STEP``; ``work(s)`` spends ``s`` of
    true time, and every reading spends 1 µs (so a spin on the clock ends)."""

    def __init__(self, phase: float = 0.0) -> None:
        self.t = phase

    def __call__(self) -> float:
        self.t += 1e-6
        return math.floor(self.t / STEP) * STEP

    def work(self, s: float) -> None:
        self.t += s


def test_clock_step_is_the_clock_step():
    assert clock_step(CoarseClock()) == pytest.approx(STEP)


@pytest.mark.parametrize("phase", [0.0, 0.003, 0.0101, 0.0155])
def test_a_coarse_clock_does_not_set_the_factor(phase):
    clk = CoarseClock(phase)
    run_s = 0.0547  # 3.5 steps: one reading is 3 or 4 steps
    t = per_run(lambda: clk.work(run_s), clk)
    assert abs(t / run_s - 1) < 1 / MIN_STEPS + 1e-3
    f = slowdown(lambda: clk.work(run_s), 0.05, clock=clk)
    assert f == pytest.approx(run_s / 0.05, rel=1 / MIN_STEPS + 1e-3)


def test_a_fine_clock_measures_one_run():
    clk = CoarseClock()
    runs = []
    t = per_run(lambda: (runs.append(1), clk.work(0.2)), clk, step=1e-7)
    assert len(runs) == 1 and t == pytest.approx(0.2, abs=STEP)
