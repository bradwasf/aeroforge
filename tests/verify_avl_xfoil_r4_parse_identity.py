"""Round-4 re-check: D8c output parsing (fuzz), K1 solver identity, O2 neutral point.

Expectations R4-4, R4-5 and R4-7 in validation/reports/avl-xfoil-verification.md §18.1, written
before these checks ran.

* D8c: a real AVL record (conventional aircraft with elevator, aileron and rudder; two
  conditions; derivatives, strips and hinge moments) is mutated one token at a time with every
  form gfortran's ``ES23.15`` can print (NaN, ±Infinity, E-less three-digit exponents), and one
  line at a time is deleted. Pass: ``SolverError``, an unchanged output (the token is not used),
  or a changed finite output for a finite token (a correct parse). Fail: any other exception, or
  a non-finite value in ``values`` without a flag naming it.
* K1: digest re-hashed after an in-place rewrite; AVL results and tables that depend on the
  XFOIL binary (NACA 5-digit ordinates) must identify it too (new K1b).
* O2: the |CN_α| threshold is dimensionless (invariant to geometric scale) and leaves a
  barely-lifting surface's neutral point defined and consistent at β = 0.
"""

from __future__ import annotations

import copy
import hashlib
import math
import os
import random
import re
import shutil

import numpy as np
import pytest
from aero_canonical import conventional

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute, execution
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import FLAG_NP_UNDEFINED, AvlAdapter
from aeroforge.solvers.aero.xfoil import XfoilAdapter
from aeroforge.solvers.base import SolverError

R = math.radians
ADAPTER = AvlAdapter()
needs_avl = pytest.mark.skipif(not ADAPTER.detect().available,
                               reason="AVL binary not built: run scripts/build_avl.sh")
needs_xfoil = pytest.mark.skipif(not XfoilAdapter().detect().available,
                                 reason="XFOIL binary not built: run scripts/build_xfoil.sh")
GENERIC = {"avl.no_experimental_benchmark", "avl.lattice_unconverged",
           "avl.lattice_not_assessed"}


# ============================================================================ D8c fuzz
@pytest.fixture(scope="module")
def record():
    cap = {}
    orig = AvlAdapter.normalize

    def spy(self, raw, case):
        cap["raw"], cap["case"] = raw, case
        return orig(self, raw, case)

    AvlAdapter.normalize = spy
    try:
        ref = execute(ADAPTER, conventional(), {
            "conditions": [FlightCondition(velocity=30.0, alpha=R(a)) for a in (2.0, 4.0)],
            "derivatives": True, "strips": True, "hinge_moments": True,
            "convergence": False, "options": {"nchord": 8, "nspan": 16}})
    finally:
        AvlAdapter.normalize = orig
    return cap["raw"], cap["case"], ref


#: an ES23.15 field as gfortran prints it (two-digit E exponent or E-less three-digit one)
_ES = re.compile(r"^-?\d\.\d{15}(E[-+]\d\d|[-+]\d{3})$")
_NONFINITE = ("NaN", "Infinity", "-Infinity")
_TOKENS = (*_NONFINITE, "1.234000000000000+100", "-1.500000000000000-120")


def _same(o, ref):
    if set(o.values) != set(ref.values):
        return False
    for k, v in ref.values.items():
        a, b = np.asarray(o.values[k]), np.asarray(v)
        if a.shape != b.shape:
            return False
        if a.dtype.kind == "f" or b.dtype.kind == "f":
            if not np.array_equal(a.astype(float), b.astype(float), equal_nan=True):
                return False
        elif not np.array_equal(a, b):
            return False
    return True


def _verdict(raw, case, ref, nonfinite_token):
    """'' when acceptable (§18.1 R4-4), else the reason."""
    try:
        o = ADAPTER.normalize(raw, case)
    except SolverError:
        return ""
    except Exception as e:  # raw exception: a mapping defect
        return f"raw {type(e).__name__}: {str(e)[:80]}"
    if _same(o, ref):
        return ""
    named = {q for f in o.flags if f.code not in GENERIC for q in f.quantities}
    bad = [k for k, v in o.values.items()
           if np.asarray(v).dtype.kind == "f" and not k.endswith(("_num_err", "_num_order"))
           and not np.all(np.isfinite(np.asarray(v, float)))
           and np.all(np.isfinite(np.asarray(ref.values.get(k, 0.0), float)))]
    if [k for k in bad if k not in named]:
        return f"unflagged non-finite {bad[:4]}"
    if nonfinite_token and not bad:
        return "non-finite token changed a finite output"
    return ""


def _mutate(raw0, blk, i, j, tok):
    raw = copy.deepcopy(raw0)
    lines = raw.payload["base"][0][blk].splitlines()
    left, sep, right = lines[i].partition("|")
    t = left.split()
    t[j] = tok
    lines[i] = "  ".join(t) + (" " + sep + right if sep else "")
    raw.payload["base"][0][blk] = "\n".join(lines) + "\n"
    return raw


@needs_avl
@pytest.mark.parametrize("blk", ["ft", "st", "sb", "hm", "fs"])
def test_d8c_every_gfortran_number_form_in_every_block(record, blk):
    raw0, case, ref = record
    lines = raw0.payload["base"][0][blk].splitlines()
    pos = [(i, j) for i, ln in enumerate(lines)
           for j, t in enumerate(ln.split("|", 1)[0].split()) if _ES.match(t)]
    assert pos
    if blk == "fs":  # 1100+ strip fields: a fixed-seed sample of 300 (pre-registered)
        pos = sorted(random.Random(20261210).sample(pos, 300))
    bad = []
    for i, j in pos:
        for tok in _TOKENS:
            why = _verdict(_mutate(raw0, blk, i, j, tok), case, ref, tok in _NONFINITE)
            if why:
                bad.append((i, j, tok, lines[i][:60], why))
    assert not bad, bad[:5]


@needs_avl
@pytest.mark.parametrize("blk", ["ft", "st", "sb", "hm", "fs"])
def test_d8c_no_line_dropped_silently(record, blk):
    raw0, case, ref = record
    lines = raw0.payload["base"][0][blk].splitlines()
    bad = []
    for i in range(len(lines)):
        if blk == "fs" and lines[i] == "SURFACE":
            continue  # D8c-s, strict xfail below
        raw = copy.deepcopy(raw0)
        rest = lines[:i] + lines[i + 1:]
        raw.payload["base"][0][blk] = "\n".join(rest) + "\n"
        why = _verdict(raw, case, ref, True)
        if why:
            bad.append((i, lines[i][:60], why))
    # one accepted exception: deleting the ST "Neutral point Xnp" line leaves x_np_avl_struct
    # NaN, named by avl.neutral_point_undefined (whose message then misdescribes the cause,
    # nit D8c-m in §18.4); _verdict accepts it because the quantity is flagged
    assert not bad, bad[:5]


_D8CS = ("D8c-s (nit): FS strip rows before the first 'SURFACE' keyword are ignored and the "
         "'# surfaces' header is not cross-checked; with that keyword line missing in every "
         "condition the first surface's 16 strips vanish silently (64 of 80 returned); missing in "
         "one condition gives a raw ValueError. Not producible by AVL's fixed writes")


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_D8CS)
@pytest.mark.parametrize("conds", [(0,), (0, 1)])
def test_d8c_s_missing_surface_keyword_line(record, conds):
    raw0, case, ref = record
    raw = copy.deepcopy(raw0)
    for c in conds:
        lines = raw.payload["base"][c]["fs"].splitlines()
        k = lines.index("SURFACE")
        raw.payload["base"][c]["fs"] = "\n".join(lines[:k] + lines[k + 1:]) + "\n"
    try:
        o = ADAPTER.normalize(raw, case)
    except SolverError:
        return
    except Exception as e:
        raise AssertionError(f"raw {type(e).__name__}") from e
    n = np.asarray(o.values["strip_y_struct"]).shape
    assert n == np.asarray(ref.values["strip_y_struct"]).shape, n


# ============================================================================ K1
def test_k1_in_place_rewrite_is_rehashed(tmp_path):
    # same path, inode and size, mtime restored: ctime still moves, so the digest is recomputed
    p = tmp_path / "tool"
    p.write_bytes(b"A" * 4096)
    h1 = execution.executable_sha256(p)
    st = os.stat(p)
    with open(p, "r+b") as f:
        f.write(b"B" * 4096)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    st2 = os.stat(p)
    assert (st2.st_ino, st2.st_size, st2.st_mtime_ns) == (st.st_ino, st.st_size, st.st_mtime_ns)
    h2 = execution.executable_sha256(p)
    assert h1 != h2 == hashlib.sha256(b"B" * 4096).hexdigest()


@needs_xfoil
def test_k1_xfoil_identity_has_digest_and_banner():
    av = XfoilAdapter().detect()
    o = execute(XfoilAdapter(), {"naca": "0012"}, {"alpha": [0.0], "viscous": False})
    ident = o.settings["solver_identity"]
    assert ident == {"executable": av.location, "version": av.version,
                     "executable_sha256": hashlib.sha256(open(av.location, "rb").read())
                     .hexdigest()}


def _naca5_aircraft():
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-4 NACA 5-digit wing", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"w": {"role": "main_wing", "symmetric": True, "sections": [
            {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "n5"},
            {"leading_edge": [0, 4, 0], "chord": 1.0, "airfoil": "n5"}]}},
            "reference": {"area": 8.0, "span": 8.0, "chord": 1.0,
                          "moment_reference": [0.25, 0, 0]}},
        "airfoils": {"n5": {"naca": "23012"}}})


_K1B = ("K1b (low, latent): an AVL table (and AVL result) for NACA 5-digit sections depends on "
        "the XFOIL binary that generates the ordinates (database._naca5_generator, "
        "xfoil.naca_coordinates), but neither the table key nor solver_identity includes "
        "XFOIL's digest: a different XFOIL binary gives the same inputs_hash")


@needs_avl
@needs_xfoil
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_K1B)
def test_k1b_naca5_avl_table_key_identifies_the_xfoil_binary(monkeypatch, tmp_path):
    from aeroforge.solvers.aero import database

    kw = dict(alpha=[0.0], beta=[0.0], mach=[0.1], options={"nchord": 4, "nspan": 8})
    h1 = database.build_aero_table("avl", _naca5_aircraft(), **kw)["provenance"]["inputs_hash"]
    # a second tools dir: the same AVL file (same digest) and an XFOIL wrapper that runs the
    # same XFOIL (different digest, same banner, same ordinates)
    real_xfoil = XfoilAdapter().detect().location
    (tmp_path / "bin").mkdir()
    shutil.copy2(ADAPTER.detect().location, tmp_path / "bin" / "avl")
    w = tmp_path / "bin" / "xfoil"
    w.write_text(f'#!/bin/sh\nexec "{real_xfoil}" "$@"\n')
    w.chmod(0o755)
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    assert XfoilAdapter().detect().location == str(w)
    h2 = database.build_aero_table("avl", _naca5_aircraft(), **kw)["provenance"]["inputs_hash"]
    assert h1 != h2


# ============================================================================ O2
def _fin(s=1.0, dih=90.0):
    zt, yt = 1.5 * s * math.sin(R(dih)), 1.5 * s * math.cos(R(dih))
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-4 fin", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": False, "sections": [
            {"leading_edge": [0, 0, 0], "chord": s, "airfoil": "af"},
            {"leading_edge": [0.3 * s, yt, zt], "chord": 0.7 * s, "airfoil": "af"}]}},
            "reference": {"area": s * s, "span": s, "chord": s,
                          "moment_reference": [0.25 * s, 0, 0]}},
        "airfoils": {"af": {"naca": "0012"}}})


def _np(ac, beta):
    o = execute(ADAPTER, ac, {"conditions": [FlightCondition(velocity=30.0, alpha=R(2.0),
                                                             beta=R(beta))],
                              "derivatives": True, "convergence": False})
    return o, float(o.values["x_np_struct"][0]), float(o.values["x_np_avl_struct"][0])


@needs_avl
@pytest.mark.parametrize("scale", [0.01, 1.0, 100.0])
@pytest.mark.parametrize("beta", [0.0, 2.0, 10.0])
def test_o2_fin_alone_undefined_at_every_scale(scale, beta):
    o, x1, x2 = _np(_fin(scale), beta)
    assert math.isnan(x1) and math.isnan(x2)
    assert FLAG_NP_UNDEFINED in {f.code for f in o.flags}


@needs_avl
@pytest.mark.parametrize("dih", [89.9, 89.0])
def test_o2_barely_lifting_surface_keeps_a_consistent_neutral_point(dih):
    # CN_alpha 8.8e-6 and 8.8e-4 /rad (above 1e-6): defined, and the two estimates agree at
    # beta = 0 (measured 0.3562 m both) -- the threshold does not cut off a resolvable slope
    o, x1, x2 = _np(_fin(1.0, dih), 0.0)
    assert FLAG_NP_UNDEFINED not in {f.code for f in o.flags}
    assert abs(x1 - x2) <= 1e-3, (x1, x2)
