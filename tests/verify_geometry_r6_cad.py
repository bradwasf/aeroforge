"""Round-6 verifier (§17): the R5-G3 B-rep step face (B1–B3, B5).

Each case runs ``validation/scripts/verify_geometry_r6_cad_obs.py`` in a fresh ``python -I``
process (OCP can SIGSEGV; exit 139 is reported as a failure of that case, never a crash of
pytest). Exact reference: |D₁ △ D₂| of the mesh's own C₁, C₂ rings
(``verify_geometry_r6_oracle.sym_diff_area``). Criteria fixed in §17.1.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import verify_geometry_r3_numerics as V

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "validation/scripts/verify_geometry_r6_cad_obs.py"

pytestmark = pytest.mark.skipif(importlib.util.find_spec("OCP") is None, reason="no OCP")


def _case(name: str, scale: float = 1.0, level: int = 0, strip: bool = False) -> dict:
    args = [sys.executable, "-I", str(WORKER), name, repr(scale), str(level)]
    r = subprocess.run(args + (["strip"] if strip else []), capture_output=True, text=True,
                       timeout=900)  # fmt: skip
    assert r.returncode == 0, (name, scale, level, r.returncode, r.stderr[-1500:])
    (line,) = [x for x in r.stdout.splitlines() if x.startswith("{")]
    return json.loads(line)


def _stepped(r: dict) -> bool:
    return not any(w.startswith("CadStepFaceWarning") for w in r["warnings"])


@pytest.mark.parametrize(("name", "scale", "level"), [
    ("A4 kink 150", 1.0, 0), ("A3 kink 120", 1.0, 1), ("A9 kink down -60", 1.0, 0),
    ("X1 kink 160", 1.0, 0), ("X3 kink 90 chord 2->0.3 jump", 1.0, 0),
    ("A6s same, symmetric root on y=0, dihedral 6", 1.0, 0),
    ("P2 36deg kink, twist -28.6 (RC2)", 1.0, 1), ("A4 kink 150", 1e3, 0),
    ("A4 kink 150", 1e-3, 0),
])  # fmt: skip
def test_b1_b2_step_face_area_and_solid(name, scale, level):
    """B1: every joint's CAD step-face area equals the exact exposed area of the mesh rings
    within the wing's reported area error. B2: one valid shell without free edges."""
    r = _case(name, scale, level)
    assert r["build_error"] is None and _stepped(r), r["warnings"]
    for s in r["solids"]:
        assert s["valid"] and s["shells"] == 1 and s["free_wires"] == 0, s
        assert abs(s["volume_1e-12"] - s["volume_1e-13"]) <= 1e-9 * abs(s["volume_1e-12"])
    assert r["joints"]
    for j in r["joints"]:
        assert abs(j["cad"] - j["exact"]) <= r["area_err"], (j, r["area_err"])


def test_b2_step_face_adds_no_volume_and_cad_volume_matches_the_documented_surface():
    """The stepped solid's volume equals the strip solid's (the step face is planar, in the
    joint plane) to 1e-8 relative; and the CAD volume lies within the reported volume error
    of the documented surface's volume (r3 oracle V_spec), closer than the mesh's (§17.3 B2:
    the CAD and the mesh differ by about the mesh's own error, so 'CAD within the error of
    the mesh' fails by up to 1.4× although the CAD is the better approximation)."""
    st, fb = _case("A4 kink 150"), _case("A4 kink 150", strip=True)
    assert _stepped(st) and not _stepped(fb)
    v, vs = st["solids"][0]["volume_1e-12"], fb["solids"][0]["volume_1e-12"]
    assert abs(v / vs - 1) <= 1e-8
    o = V._oracle(*V.CASES["A4 kink 150"], nt=64, nu=32, te_steps=16000)
    assert abs(v - o["V_spec"]) <= st["vol_err"]
    assert abs(v - o["V_spec"]) < abs(st["mesh_volume"] - o["V_spec"])


@pytest.mark.parametrize("name", ["A9 kink down -60", "A6 kink 50, twist+taper+sweep+blend"])
def test_b3_b5_small_scale_falls_back_with_a_warning_to_a_valid_strip_solid(name):
    """At 1e-3 scale (spans of a few mm) these joints do not sew into one closed shell
    (2 free edges): the documented fallback (warning, ruled strip, valid solid). Recorded as
    a limitation (§17.3 B5), not a defect: the fallback is warned and the solid is valid."""
    r = _case(name, 1e-3, 0)
    assert not _stepped(r) and r["build_error"] is None
    assert any("2 free edges" in w for w in r["warnings"]), r["warnings"]
    assert all(s["valid"] and s["shells"] == 1 and s["free_wires"] == 0 for s in r["solids"])
