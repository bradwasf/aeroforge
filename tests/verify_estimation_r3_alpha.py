# ruff: noqa: RUF001, RUF002, RUF003
"""Round-3 re-check of ba3866f: α is required (report §15, item 1).

Expectations were committed before these tests were run (report §15.1, 1a–1e).
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import pickle
import re
from pathlib import Path

import numpy as np
import pytest

from aeroforge.estimation import MerweScaledSigmaPoints, UnscentedKalmanFilter

ROOT = Path(__file__).resolve().parents[1]
MSG = r"alpha is required.*D-035.*docs/modules/estimation\.md §1\.4"


@pytest.mark.parametrize(
    "build",
    [
        lambda: MerweScaledSigmaPoints(2),
        lambda: MerweScaledSigmaPoints(2, None),
        lambda: MerweScaledSigmaPoints(n=2, beta=2.0, kappa=0.0),
        lambda: UnscentedKalmanFilter(np.zeros(2), np.eye(2)),
        lambda: UnscentedKalmanFilter(np.zeros(2), np.eye(2), None),
        lambda: UnscentedKalmanFilter(np.zeros(2), np.eye(2), alpha=None),
        lambda: UnscentedKalmanFilter(np.zeros(2), np.eye(2), points=None, alpha=None),
    ],
)
def test_every_constructor_path_without_alpha_raises(build):
    """1a: no constructor path supplies a silent α."""
    with pytest.raises(TypeError, match=MSG):
        build()


def test_copies_and_serialisation_keep_the_callers_alpha():
    """1a: replace/copy/deepcopy/pickle never re-create the points with a default α."""
    pts = MerweScaledSigmaPoints(3, 0.37, beta=1.5, kappa=0.5)
    clones = [
        dataclasses.replace(pts),
        dataclasses.replace(pts, beta=2.0),
        copy.copy(pts),
        copy.deepcopy(pts),
        pickle.loads(pickle.dumps(pts)),
    ]
    assert all(c.alpha == 0.37 for c in clones)
    ukf = UnscentedKalmanFilter(np.zeros(3), np.eye(3), alpha=0.37)
    for c in (copy.deepcopy(ukf), pickle.loads(pickle.dumps(ukf))):
        assert c.points.alpha == 0.37
        np.testing.assert_array_equal(c._wm, ukf._wm)
    with pytest.raises(TypeError, match=MSG):  # replace cannot smuggle in a None either
        dataclasses.replace(pts, alpha=None)


def _ukf_calls(path: Path):
    """Every call of MerweScaledSigmaPoints / UnscentedKalmanFilter in a Python file, with
    whether α is supplied (positionally, by keyword, or via points=/third positional)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = (
            fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
        )
        kws = {k.arg for k in node.keywords}
        if name not in ("MerweScaledSigmaPoints", "UnscentedKalmanFilter"):
            continue
        if None in kws:  # **kwargs: cannot decide statically; report it
            yield path, node.lineno, name, None
        elif name == "MerweScaledSigmaPoints":
            yield path, node.lineno, name, len(node.args) >= 2 or "alpha" in kws
        elif name == "UnscentedKalmanFilter":
            yield path, node.lineno, name, len(node.args) >= 3 or bool(kws & {"alpha", "points"})


def test_no_call_site_in_the_repository_relies_on_a_default_alpha():
    """1a: package, tests, validation scripts and any service/MCP/CLI surface (none exists on
    this branch: the only Python package is aeroforge.estimation)."""
    files = [
        p
        for d in ("python", "tests", "validation", "scripts", "data")
        for p in (ROOT / d).rglob("*.py")
        if ".venv" not in p.parts
    ]
    calls = [c for f in files for c in _ukf_calls(f)]
    # The two definitions-of-record that intentionally omit α to test the error are allowed.
    allowed = {"verify_estimation_r3_alpha.py", "test_estimation_filters.py"}
    bad = [c for c in calls if c[3] is not True and c[0].name not in allowed]
    assert len(calls) > 30  # the scan actually sees the call sites
    assert bad == []
    pkg = ROOT / "python" / "aeroforge"
    surfaces = sorted(p.name for p in pkg.iterdir() if (p / "__init__.py").is_file())
    # Written when estimation was the only package. Since the merge into main (PR #21) other
    # packages exist; the call scan above covers every file under python/, so every package,
    # including any service/MCP/CLI surface, is checked for a default α.
    assert "estimation" in surfaces
    assert all(any(f.is_relative_to(pkg / name) for f in files) for name in surfaces)


# --- 1b: the two §1.4 tables against the study's raw output ------------------------------------
_NUM = r"([0-9.]+(?:e[0-9+-]+)?)"
_CELL = re.compile(_NUM + r" \[" + _NUM + ", " + _NUM + r"\]( ✗)?")


def _half_unit(s: str) -> float:
    mant, _, exp = s.partition("e")
    dec = len(mant.split(".")[1]) if "." in mant else 0
    return 0.5 * 10.0 ** (int(exp or 0) - dec)


def test_section_1_4_tables_match_the_raw_study_output():
    doc = (ROOT / "docs/modules/estimation.md").read_text(encoding="utf-8")
    js = json.loads((ROOT / "validation/scripts/ukf_alpha_study3_results.json").read_text())
    js = js["benchmarks"]
    sec = doc[doc.index("*α has no default*") : doc.index("*Selection guidance")]
    tables = [t for t in sec.split("\n\n") if t.startswith("| benchmark")]
    assert len(tables) == 2
    checked, bad = 0, []
    for ti, table in enumerate(tables):
        rows = table.splitlines()[2:]
        assert len(rows) == 8
        for row in rows:
            cells = [c.strip() for c in row.strip("|").split("|")]
            b = js[cells[0].split(" (")[0]]
            assert len(cells) == 6
            for a, cell in enumerate(cells[1:]):
                for line_i, line in enumerate(cell.split("<br>")):
                    v, lo, hi, mark = _CELL.fullmatch(line).groups()
                    if ti == 0:
                        key = ("rmse_time", "rmse_first")[line_i]
                        ref = (b[key + "_ratio"][a], *b[key + "_ratio_ci"][a])
                    else:
                        ref = tuple(b[("anees_time_ci", "anees_first_ci")[line_i]][a])
                    for p, r in zip((v, lo, hi), ref, strict=True):
                        checked += 1
                        if abs(float(p) - r) > _half_unit(p) * (1 + 1e-9):
                            bad.append((ti, cells[0], a, line_i, p, r))
                    if ti == 1 and line_i == 0:
                        checked += 1
                        if (mark is not None) == b["admissible"][a]:
                            bad.append(("mark", cells[0], a))
    assert checked == 520
    assert bad == []


def test_ci_methods_are_across_independent_runs():
    """1c: the ANEES CI uses the per-run time means (N values), the RMSE-ratio CI resamples runs."""
    src = (ROOT / "validation/scripts/ukf_alpha_study3.py").read_text(encoding="utf-8")
    assert "net = " in src and "ne.mean(axis=2)" in src  # per-run time means
    assert '"anees_time_ci": [_ci(net[a])' in src
    assert "np.sqrt(per_run.size)" in src  # N = runs, not runs × epochs
    assert "idx = rng.integers(0, n_runs, (N_BOOT, n_runs))" in src  # resample runs, paired


def test_independent_reproduction_of_two_rows():
    """1d: my own UKF and seeds (validation/scripts/r3_alpha_reproduction.py) against §1.4.

    Pre-registered z ≤ 3 with se_pub := se_mine FAILED for RB-S40 time-averaged RMSE at
    α ≤ 0.5 (z 3.06–3.54; report §15.3). The diagnostic run of the same filter on the study's own
    random streams (r3_alpha_reproduction_study_seeds.json) reproduces those values to ≤ 1e-6
    relative and shows the published sample's standard error is 3× mine (heavier tail), so the
    gap is Monte-Carlo sampling. This test asserts the pre-registered criterion where it held,
    and the diagnostic where it did not; both are labelled.
    """
    pub = json.loads((ROOT / "validation/scripts/ukf_alpha_study3_results.json").read_text())
    pub = pub["benchmarks"]
    me = json.loads((ROOT / "validation/scripts/r3_alpha_reproduction_results.json").read_text())
    diag = json.loads(
        (ROOT / "validation/scripts/r3_alpha_reproduction_study_seeds.json").read_text()
    )
    failed_prereg = []
    for b in ("RB-S40", "UNGM"):
        p, m = pub[b], me[b]
        for a in range(5):
            for key in ("rmse_first", "rmse_time"):
                if b == "UNGM" and key == "rmse_time" and a <= 1:  # divergence: order of magnitude
                    assert 0.5 <= m[key][a] / p[key][a] <= 2.0
                    assert m[key + "_ratio"][a] > 100
                    continue
                z = abs(m[key][a] - p[key][a]) / (np.sqrt(2) * m[key + "_se"][a])
                if z > 3:
                    failed_prereg.append((b, key, a))
                    zd = abs(m[key][a] - p[key][a]) / np.hypot(
                        m[key + "_se"][a], diag[b][key + "_se"][a]
                    )
                    assert zd <= 3  # diagnostic (added after the run)
                    assert diag[b][key][a] == pytest.approx(p[key][a], rel=1e-5)
            for key, pk in (("anees_time", "anees_time_ci"), ("anees_first", "anees_first_ci")):
                mean, lo, hi = p[pk][a]
                z = abs(m[key][a] - mean) / np.hypot(m[key + "_se"][a], (hi - lo) / 3.92)
                assert z <= 3, (b, key, a, z)
    assert failed_prereg == [("RB-S40", "rmse_time", a) for a in range(4)]
    # qualitative conclusions
    rb = me["RB-S40"]
    assert [0.9 <= v <= 1.1 for v in rb["anees_time"]] == [False] * 4 + [True]
    assert rb["rmse_first_ratio"][4] > 2.0
    assert min(me["UNGM"]["rmse_time_ratio"][:2]) > 100


def test_ratio_ci_used_no_new_random_draws():
    """1e (i): the round-2 addition consumes no RNG and sits after the benchmark's draws."""
    src = (ROOT / "validation/scripts/ukf_alpha_study3.py").read_text(encoding="utf-8")
    body = src[src.index("def _ratio_ci") : src.index("def decide")]
    assert "rng" not in body and "random" not in body
    dec = src[src.index("def decide") :]
    assert dec.count("rng.integers") == 1
    assert dec.index("rng.integers") < dec.index("_ratio_ci(b_rmse1")
