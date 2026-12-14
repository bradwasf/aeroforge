"""Host-speed scaling for the few tests that bound a duration.

A timing bound written on one machine is a statement about that machine. These tests assert an
algorithmic property first (bounded exact work, no exact error evaluation, warm caches), and then a
timing sanity bound fixed in advance on the **reference host** (Apple M5 Pro, macOS, Accelerate,
CPython 3.13) and multiplied here by :func:`slowdown`: how much slower this host runs a fixed
reference workload of the kind that dominates the test, measured just before. The factor is never
below 1, so the bound on the reference host and on faster ones is the original. It depends on
this host's measured speed only, never on the duration being bounded.

The workloads use no aeroforge code, so a regression in the code under test cannot raise its own
allowance.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from collections.abc import Callable
from functools import cache

import numpy as np

#: A reading of a clock is off by up to one step of it, so a duration is measured over at least
#: this many steps: its error is then under 1/MIN_STEPS = 2 %. It matters where a clock is
#: coarse: ``time.process_time`` on Windows steps by 1/64 s (15.625 ms, from
#: ``GetProcessTimes``), a quarter of the 0.062 s big-integer reference workload, so one run of
#: it read 3 or 4 steps and the fastest of three runs set a factor up to 25 % low (#240).
MIN_STEPS = 50


def clock_step(clock: Callable[[], float] = time.perf_counter, samples: int = 3) -> float:
    """The step of ``clock`` [s]: the largest of ``samples`` observed increments from one
    reading to the next different one (each after a change, so a full step)."""
    steps = []
    for _ in range(samples):
        t0 = clock()
        t1 = clock()
        while t1 == t0:
            t1 = clock()
        t2 = clock()
        while t2 == t1:
            t2 = clock()
        steps.append(t2 - t1)
    return max(steps)


def per_run(
    workload: Callable[[], object],
    clock: Callable[[], float] = time.perf_counter,
    *,
    step: float | None = None,
) -> float:
    """The time of one run of ``workload`` on ``clock`` [s]: the mean over as many runs as take
    at least :data:`MIN_STEPS` steps of the clock (one run where the clock is fine)."""
    step = clock_step(clock) if step is None else step
    n = 0
    t0 = clock()
    while True:
        workload()
        n += 1
        t = clock() - t0
        if t >= MIN_STEPS * step:
            return t / n


def slowdown(
    workload: Callable[[], object],
    reference_seconds: float,
    *,
    clock: Callable[[], float] = time.perf_counter,
    repeats: int = 3,
) -> float:
    """``max(1, t / reference_seconds)``, ``t`` the fastest of ``repeats`` measurements of one
    run of ``workload`` on ``clock`` (the fastest: the least disturbed by other load, as the
    reference was). Each measurement spans at least :data:`MIN_STEPS` steps of the clock
    (:func:`per_run`), so a coarse clock does not set the factor."""
    step = clock_step(clock)
    best = min(per_run(workload, clock, step=step) for _ in range(repeats))
    return max(1.0, best / reference_seconds)


@cache
def _bigint_matrix() -> tuple[tuple[int, ...], ...]:
    rng = random.Random(20261213)
    n, bits = 16, 1000
    a = [[rng.getrandbits(bits) for _ in range(n)] for _ in range(n)]
    return tuple(
        tuple(a[i][j] + a[j][i] + ((2 * n) << bits if i == j else 0) for j in range(n))
        for i in range(n)
    )


def bigint_elimination() -> int:
    """Fraction-free (Bareiss) elimination of a fixed diagonally dominant 16 × 16 matrix of
    1000-bit integers: CPython big-integer products and exact divisions up to about 16,000 bits
    (past CPython's switch to its subquadratic division), the arithmetic of the exact PSD test.
    Reference host: 0.062 s CPU."""
    z = [list(r) for r in _bigint_matrix()]
    n, prev = len(z), 1
    for k in range(n - 1):
        p = z[k][k]
        zk = z[k]
        for i in range(k + 1, n):
            zi, f = z[i], z[i][k]
            for j in range(k + 1, n):
                zi[j] = (p * zi[j] - f * zk[j]) // prev
        prev = p
    return z[-1][-1]


BIGINT_REFERENCE_CPU_S = 0.062


@cache
def _complex_stack() -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(20261213)
    m = rng.normal(size=(100, 20, 20)) + 1j * rng.normal(size=(100, 20, 20))
    r = rng.normal(size=(100, 20, 1)) + 0j
    return m, r


def batched_complex_solves() -> None:
    """40 calls of ``np.linalg.solve`` on a stack of 100 complex 20 × 20 systems (LAPACK
    ``zgesv`` through NumPy's batched loop), the operation that dominates the frequency-response
    evaluation. Reference host: 0.0125 s wall."""
    m, r = _complex_stack()
    for _ in range(40):
        np.linalg.solve(m, r)


BATCHED_SOLVES_REFERENCE_S = 0.0125


@cache
def _nested_document() -> dict:
    rng = random.Random(20261213)

    def node(depth: int) -> object:
        if depth == 0:
            return rng.choice([rng.random(), rng.getrandbits(20), f"s{rng.getrandbits(16)}", None])
        return {f"k{i}": node(depth - 1) for i in range(4)} | {"l": [node(depth - 1)] * 2}

    return {"root": node(6)}


def _canon(x: object) -> object:
    if isinstance(x, dict):
        return {str(k): _canon(v) for k, v in sorted(x.items())}
    if isinstance(x, (list, tuple)):
        return [_canon(v) for v in x]
    if isinstance(x, float):
        return float.hex(x)
    return x


def canonical_digest() -> str:
    """Recursive canonicalisation (isinstance dispatch, sorted dicts), ``json.dumps`` and SHA-256
    of a fixed nested document of about 65,000 nodes: interpreter-bound work of the kind that
    computing node identities is made of. Reference host: 0.0129 s wall."""
    doc = _canon(_nested_document())
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


CANONICAL_DIGEST_REFERENCE_S = 0.0129
