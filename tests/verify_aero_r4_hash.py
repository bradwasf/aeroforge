"""Round-4 re-check, N2: does every change that alters a result change ``inputs_hash``?

Independent reviewer. Expectations were committed before running
(validation/reports/aero-adapters-verification.md, "Round-4 re-check", N2 items (a)–(h)).
Each test makes one change with ``monkeypatch``, builds the same small aero table before and
after, checks that the table output did change (sanity, asserted first where the change is
meant to alter a result) and then requires a different ``inputs_hash``. Defects are strict
xfails named Q1, Q2, … (report table).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

KW = dict(alpha=[0.0, 0.05], beta=[0.0], mach=[0.1], damping=False)


def _native():
    """Small native AeroSandbox wing (rectangular, NACA 2412, AR 8), mirrored, root off y = 0
    so no N3 handling applies."""
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")
    xs = [asb.WingXSec(xyz_le=[0, 0.0, 0], chord=1.0, airfoil=af),
          asb.WingXSec(xyz_le=[0, 4.0, 0], chord=1.0, airfoil=af)]
    return asb.Airplane(name="r4", xyz_ref=[0.25, 0, 0],
                        wings=[asb.Wing(name="w", symmetric=True, xsecs=xs)],
                        s_ref=8.0, b_ref=8.0, c_ref=1.0)


def _table(adapter="asb.aerobuildup", **kw):
    from aeroforge.solvers.aero.database import build_aero_table

    return build_aero_table(adapter, _native(), **{**KW, **kw})


def _h(t):
    return t["provenance"]["inputs_hash"]


def _cl(t):
    return np.asarray(t["base"]["CL"], dtype=float)


def test_n2a_method_bytecode_change_changes_hash(monkeypatch):
    """(a) A behaviour change in an adapter method (bytecode) changes the hash."""
    from aeroforge.solvers.aero import asb3d

    t0 = _table()
    orig = asb3d.AsbAeroBuildupAdapter._prepare_airplane

    def patched(self, ap):  # different bytecode, same behaviour
        out = orig(self, ap)
        return out

    monkeypatch.setattr(asb3d.AsbAeroBuildupAdapter, "_prepare_airplane", patched)
    t1 = _table()
    assert np.allclose(_cl(t0), _cl(t1), rtol=0, atol=0)
    assert _h(t0) != _h(t1)


def test_n2h_settings_enter_the_hash():
    """(h) Options, steps and the grid are part of the hash."""
    t0 = _table("asb.vlm")
    t1 = _table("asb.vlm", options={"chordwise_resolution": 12})
    t2 = _table("asb.vlm", alpha=[0.0, 0.06])
    assert len({_h(t0), _h(t1), _h(t2)}) == 3


# Round-5 fix (implementer): Q1, Q2 and Q3 pass unchanged; their strict xfail markers were
# removed (the fingerprint now keys dataclass values such as the Manifest, function defaults
# and closures, every reachable AeroForge module, and the solver distributions).
# Q1 (round 4): the adapter's validity domain is not in the hash. The table's "validity" block
# is computed from ``adapter.manifest.valid_domain`` (database.py, ``dom = …``), but the
# fingerprint skips non-scalar constants (``_member_key`` returns None for the Manifest and for
# the DomainBound tuples ``_VLM_DOMAIN``/``_BUILDUP_DOMAIN``). An edit of the domain changes the
# table with the same inputs_hash.
def test_q1_domain_change_changes_hash(monkeypatch):
    """(c) Narrow the AeroBuildup alpha domain as a source edit would; the table's validity
    changes, so the hash must change."""
    import dataclasses

    from aeroforge.solvers.aero import asb3d

    t0 = _table(alpha=[0.0, 0.05])
    man = asb3d.AsbAeroBuildupAdapter.manifest
    dom = tuple(dataclasses.replace(b, hi=0.04) if b.variable == "alpha" else b
                for b in man.valid_domain)
    monkeypatch.setattr(asb3d.AsbAeroBuildupAdapter, "manifest",
                        dataclasses.replace(man, valid_domain=dom))
    t1 = _table(alpha=[0.0, 0.05])
    print("validity", t0["validity"]["alpha"], "->", t1["validity"]["alpha"])
    assert t0["validity"] != t1["validity"]  # the output did change (sanity)
    assert _h(t0) != _h(t1)


# Q2 (round 4): default argument values are not in the fingerprint (``_code_key`` hashes
# co_code, co_names, co_varnames and co_consts; defaults live in ``__defaults__`` /
# ``__kwdefaults__``). #18's graph key /6 hashes defaults. Latent: no result-affecting default
# is reached with its default value in the current adapter code paths found by the reviewer, but
# an edit such as ``def kink_trim_length(..., n=101)`` → ``n=201`` would be invisible.
def test_q2_default_argument_edit_changes_fingerprint(monkeypatch):
    from aeroforge.solvers.aero import _asb, asb3d

    ad = asb3d.AsbAeroBuildupAdapter()
    f0 = _asb.implementation_fingerprint(ad)
    monkeypatch.setattr(_asb.atmosphere, "__defaults__", (10.0,))
    f1 = _asb.implementation_fingerprint(ad)
    assert f0 != f1


# Q3 (round 4): NeuralFoil is not in the hash. AeroBuildup and LiftingLine evaluate every
# section with NeuralFoil (aerosandbox kulfan_airfoil.py ``import neuralfoil as nf``), a separate
# distribution (0.3.3 here) that can be upgraded without AeroSandbox; ``solver_version`` is the
# AeroSandbox version only. A NeuralFoil change (simulated: new version string and a 1 % change
# of its CL) changes the table with the same inputs_hash.
def test_q3_neuralfoil_change_changes_hash(monkeypatch):
    import importlib.metadata as md

    import neuralfoil as nf

    t0 = _table()
    orig = nf.get_aero_from_kulfan_parameters

    def scaled(*a, **k):
        out = dict(orig(*a, **k))
        out["CL"] = out["CL"] * 1.01
        return out

    real_version = md.version
    monkeypatch.setattr(nf, "get_aero_from_kulfan_parameters", scaled)
    monkeypatch.setattr(md, "version",
                        lambda d: "9.9.9" if d == "neuralfoil" else real_version(d))
    t1 = _table()
    print("CL", _cl(t0).ravel(), "->", _cl(t1).ravel())
    assert not np.allclose(_cl(t0), _cl(t1), rtol=1e-4, atol=0)  # sanity: output changed
    assert _h(t0) != _h(t1)


def test_n2f_asb_package_contents_not_in_hash_recorded(monkeypatch):
    """(f) Characterisation (limitation, not counted as a defect: needs a modified install with
    an unchanged version): patching AeroSandbox's VLM kernel changes VLM results but not the
    hash. #18's graph key covers installed distributions by RECORD hash and module digest."""
    from aerosandbox.aerodynamics.aero_3D import vortex_lattice_method as vm

    t0 = _table("asb.vlm")
    orig = vm.calculate_induced_velocity_horseshoe

    def k(*a, **kw):
        u, v, w = orig(*a, **kw)
        return 1.01 * u, 1.01 * v, 1.01 * w

    monkeypatch.setattr(vm, "calculate_induced_velocity_horseshoe", k)
    t1 = _table("asb.vlm")
    changed = not np.allclose(_cl(t0), _cl(t1), rtol=1e-6, atol=0)
    print("VLM CL changed:", changed, "hash equal:", _h(t0) == _h(t1))
    assert changed and _h(t0) == _h(t1)


def test_n2e_other_aeroforge_modules_not_in_fingerprint(monkeypatch):
    """(e) Characterisation: a change in ``aeroforge.solvers.base`` (shared by every adapter)
    does not change the fingerprint (recorded under Q2's family; the graph key covers the whole
    AeroForge package tree).

    Round-5 update (implementer): the round-5 Q2 fix requires ``aeroforge.solvers.base`` in the
    fingerprint, so the characterised gap is closed and the assertion is inverted (the same
    change must now change the fingerprint)."""
    from aeroforge.solvers import base
    from aeroforge.solvers.aero import _asb, asb3d

    ad = asb3d.AsbVlmAdapter()
    f0 = _asb.implementation_fingerprint(ad)
    orig = base.check_domain
    monkeypatch.setattr(base, "check_domain", lambda *a, **k: orig(*a, **k))
    assert _asb.implementation_fingerprint(ad) != f0


def test_n2_fingerprint_cost_is_small():
    """The fingerprint is recomputed on every result (settings) and twice per table; record its
    cost (min of 9). Not a correctness requirement; reported."""
    import time

    from aeroforge.solvers.aero import _asb, asb3d

    ad = asb3d.AsbVlmAdapter()
    ts = []
    for _ in range(9):
        t = time.perf_counter()
        _asb.implementation_fingerprint(ad)
        ts.append(time.perf_counter() - t)
    print(f"implementation_fingerprint: min {min(ts) * 1e3:.1f} ms")
    assert math.isfinite(min(ts))
