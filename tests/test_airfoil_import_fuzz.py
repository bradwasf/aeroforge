"""Fuzzing for ``import_airfoil`` (T22-06): malformed, truncated and mutated input must never
crash or hang.

Contract checked on every example: the call either returns an :class:`ImportResult` or raises
:class:`AirfoilImportError` (any other exception is a crash), and it finishes within the
hypothesis deadline. Deadline: 5 s per example, fixed before running; the largest legal input
(``ImportLimits`` defaults: 2 MB, 10 000 points) imports in well under a second on the
development machine, so 5 s only trips on a pathological slow path, not on load noise.

Inputs are bytes so they are never interpreted as a path.
"""

from __future__ import annotations

import time

import numpy as np
import pytest
from airfoil_import_corpus import FIXTURES
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.airfoil import AirfoilImportError, ImportLimits, ImportResult, import_airfoil
from aeroforge.airfoil.importer import FORMATS
from aeroforge.geometry.airfoil import naca4

FUZZ = settings(
    max_examples=300,
    deadline=5000,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
CORPUS = sorted(p for p in FIXTURES.iterdir() if p.is_file())
CORPUS_BYTES = [p.read_bytes() for p in CORPUS]


def _check(data: bytes, **kw) -> None:
    try:
        r = import_airfoil(data, **kw)
    except AirfoilImportError as e:
        assert e.code and isinstance(e.code, str)
        assert e.diagnostics and e.diagnostics[-1].severity == "error"
        return
    assert isinstance(r, ImportResult)
    if r.ok:
        c = np.asarray(r.coordinates)
        assert c.ndim == 2 and c.shape[1] == 2 and np.all(np.isfinite(c))
    r.to_dict()  # serialisable whatever the outcome


OPTIONS = st.fixed_dictionaries(
    {},
    optional={
        "format": st.sampled_from(FORMATS),
        "decimal_comma": st.booleans(),
        "surface_order": st.sampled_from(["auto", "loop", "split"]),
        "element": st.integers(1, 3),
        "normalise_mode": st.sampled_from(["chord_line", "xfoil_norm"]),
        "repanel_points": st.sampled_from([None, 11, 61]),
        "spacing": st.sampled_from(["cosine", "curvature"]),
        "raise_on_error": st.booleans(),
    },
)


@FUZZ
@given(data=st.binary(max_size=4096), kw=OPTIONS)
def test_random_bytes(data, kw):
    _check(data, **kw)


NUMBERISH = st.text(alphabet="0123456789.-+eEdD ,;\t\n#!x y{}[]\":nai\r", max_size=2000)


@FUZZ
@given(text=NUMBERISH, kw=OPTIONS)
def test_numberish_text(text, kw):
    _check(text.encode(), **kw)


@st.composite
def mutated_corpus(draw):
    data = bytearray(draw(st.sampled_from(CORPUS_BYTES)))
    for _ in range(draw(st.integers(1, 6))):
        op = draw(st.sampled_from(["truncate", "flip", "delete", "insert", "dup_line"]))
        if not data:
            break
        i = draw(st.integers(0, len(data) - 1))
        if op == "truncate":
            del data[i:]
        elif op == "flip":
            data[i] = draw(st.integers(0, 255))
        elif op == "delete":
            del data[i : i + draw(st.integers(1, 40))]
        elif op == "insert":
            data[i:i] = draw(st.binary(min_size=1, max_size=40))
        else:
            lines = bytes(data).split(b"\n")
            j = i % len(lines)
            lines.insert(j, lines[j])
            data = bytearray(b"\n".join(lines))
    return bytes(data)


@settings(FUZZ, max_examples=1500)
@given(data=mutated_corpus(), kw=OPTIONS)
def test_mutated_corpus(data, kw):
    _check(data, **kw)


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.name)
def test_every_truncation_of_corpus_file(path):
    data = path.read_bytes()
    step = max(1, len(data) // 64)
    for k in range(0, len(data) + 1, step):
        _check(data[:k])


def test_limit_sized_inputs_finish():
    """Inputs at and just over the default limits: refused or imported, never slow."""
    lim = ImportLimits()
    c = naca4("2412", lim.max_points // 2 - 1).selig()
    text = "big\n" + "\n".join(f"{x:.8f} {y:.8f}" for x, y in c) + "\n"
    t0 = time.perf_counter()
    _check(text.encode(), repanel_points=161)
    big_ok = time.perf_counter() - t0
    for data in (
        b"1 0\n" * (lim.max_lines + 1),
        b"0" * (lim.max_line_length + 1) + b"\n1 0\n",
        b" " * (lim.max_bytes + 1),
        b"[" * 10_000 + b"]" * 10_000,
        b"{\"coordinates\": " + b"[" * 10_000 + b"]" * 10_000 + b"}",
    ):
        t0 = time.perf_counter()
        _check(data)
        assert time.perf_counter() - t0 < 5.0
    assert big_ok < 5.0, f"{len(c)}-point import took {big_ok:.2f} s"
