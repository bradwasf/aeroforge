"""Fix round 1 of PR #41 (verifier defects VA-1…VA-18): the implementer's own tests of the new
rules. Tolerances are stated next to each check and were fixed before this file was first run;
the two set from an exploratory measurement made the same day (kink-ratio band, end-wedge
margins) say so and are recorded in validation/reports/airfoil-import.md."""

from __future__ import annotations

import math
import os

import numpy as np
import pytest
from airfoil_import_corpus import n0012, n2412, rot, rows, surfaces

from aeroforge.airfoil import AirfoilImportError, import_airfoil, normalise_coordinates
from aeroforge.airfoil.checks import (
    CAMBER_RESOLUTION,
    CheckSettings,
    end_wedges,
    geometry_properties,
)
from aeroforge.airfoil.edits import EditRejectedError, apply_edit, apply_edits, evaluate_constraints
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge
from aeroforge.airfoil.repanel import LE_KINK_RESOLUTION, _le_h_over_r, _le_resolved, repanel
from aeroforge.airfoil.service import AirfoilServiceError, import_airfoil_use_case
from aeroforge.geometry.airfoil import AirfoilError, naca, naca4, parse_dat

SEL_TEXT = f"NACA 2412\n{rows(n2412())}\n"


def _code(text: str | bytes, **kw) -> str:
    with pytest.raises(AirfoilImportError) as e:
        import_airfoil(text, **kw)
    return e.value.code


# ======================================================================================
# VA-1, VA-2, VA-13: columns, headers, ISES domain line, decimal commas
# ======================================================================================
@pytest.mark.parametrize("extra", [" 0.0", " 0.0 0.0", " 0.0 0.0 0.0"])
def test_extra_columns_refused_never_reinterpreted(extra):
    text = "NACA 2412\n" + "\n".join(r + extra for r in rows(n2412()).split("\n")) + "\n"
    assert _code(text) == "extra_columns"


def test_ises_domain_line_needs_its_exact_form():
    body = rows(n0012())
    assert import_airfoil(f"N\n -2.0 3.0 -2.5 3.0\n{body}\n").format == "ises"
    assert import_airfoil(f"N\n -2.0 3.0 -2.5 3.0 1\n{body}\n").format == "ises"
    # XINL > XOUT: not a domain line, and not a point either → refused, never guessed
    assert _code(f"N\n 3.0 -2.0 -2.5 3.0\n{body}\n") == "extra_columns"
    # six numbers: not a domain line
    assert _code(f"N\n -2 3 -2.5 3 1 1\n{body}\n") == "extra_columns"


@pytest.mark.parametrize("header", ["x yu x yl", "xu yu xl yl", "x yl x yu", "xl yl xu yu"])
def test_four_column_headers_read_each_surface_with_its_x(header):
    up, lo = surfaces(n2412())
    a, b = (up, lo) if header in ("x yu x yl", "xu yu xl yl") else (lo, up)
    text = header + "\n" + "\n".join(f"{p:.8f} {q:.8f} {s:.8f} {t:.8f}"
                                     for (p, q), (s, t) in zip(a, b, strict=True)) + "\n"
    r = import_airfoil(text)
    assert "table_upper_lower_xy_columns" in r.codes()
    ref = import_airfoil(SEL_TEXT)
    # identical points (8-decimal text both ways) → identical normalised result to 1e-12
    assert np.max(np.abs(r.coordinates - ref.coordinates)) <= 1e-12


@pytest.mark.parametrize("header", ["x y yu", "x yu yu", "x y z", "xu yu yl", "x yu x"])
def test_unknown_or_ambiguous_header_refused(header):
    """A header starts with an x column and names a y column (otherwise it is a title line);
    a header whose layout is not one of the supported ones is refused."""
    ncol = len(header.split())
    text = header + "\n" + "\n".join(" ".join(["0.5"] * ncol) for _ in range(20)) + "\n"
    assert _code(text, format="table") == "table_header_unknown"


def test_decimal_comma_three_column_table():
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 41)))
    from aeroforge.geometry.airfoil import naca_thickness

    yt = naca_thickness(x, 0.12)
    rows3 = [f"{a:.8f};{b:.8f};{-b:.8f}".replace(".", ",") for a, b in zip(x, yt, strict=True)]
    text = "x;yu;yl\n" + "\n".join(rows3) + "\n"
    assert _code(text) == "comma_decimal_suspected"
    r = import_airfoil(text, decimal_comma=True)
    assert r.ok and abs(r.properties.max_thickness - 0.12) <= 1e-4  # 41 stations


# ======================================================================================
# VA-18: arc-length round-off
# ======================================================================================
def test_near_duplicate_points_merged():
    a = n2412()
    b = np.insert(a, 41, a[40] + np.array([3e-14, 0.0]), axis=0)  # the first of a pair is kept
    r = import_airfoil(f"N\n{rows(b, f=lambda v: f'{v:.17g}')}\n")
    assert "near_duplicate_points_merged" in r.codes()
    r0 = import_airfoil(f"N\n{rows(a, f=lambda v: f'{v:.17g}')}\n")
    assert np.array_equal(r.raw_coordinates, r0.raw_coordinates)


def test_loop_spline_refuses_non_increasing_arc_length():
    # segment 1 (length 0.9 > 0) vanishes in the cumulative sum 1e16 + 0.9 == 1e16
    p = np.array([[0.0, 0.0], [1e16, 0.0], [1e16, 0.9], [1e16, 1.8], [0.0, 1.8]])
    with pytest.raises(AirfoilImportError) as e:
        LoopSpline(p)
    assert e.value.code == "degenerate_spacing"


# ======================================================================================
# VA-3, VA-4: geometric plausibility
# ======================================================================================
@pytest.mark.parametrize("kind", ["mirror", "rot165", "rot180", "rot195"])
@pytest.mark.parametrize("code", ["0006", "2412", "4415", "23012"])
def test_backwards_section_refused(code, kind):
    s = naca(code, 60).selig()
    pts = {"mirror": np.column_stack([1 - s[:, 0], s[:, 1]]), "rot165": rot(s, 165),
           "rot180": rot(s, 180), "rot195": rot(s, 195)}[kind]
    # fix round 2 (VB-6): the chord-frame LE-start split refuses a round far end before the
    # checks run, so a backwards file is refused by either code; both are typed refusals
    assert _code(f"N\n{rows(pts, f=lambda v: f'{v:.10f}')}\n") in (
        "backwards_section", "ambiguous_order")


def test_backwards_check_can_be_disabled_and_spares_symmetric_shapes():
    s = rot(naca4("2412", 60).selig(), 180)
    text = f"N\n{rows(s, f=lambda v: f'{v:.10f}')}\n"
    r = import_airfoil(text, checks=CheckSettings(max_end_wedge_ratio=None))
    assert r.ok
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 41)))
    y = 0.1 * x * (1 - x)
    bic = np.vstack([np.column_stack([x, y])[::-1], np.column_stack([x, -y])[1:]])
    assert import_airfoil(f"biconvex\n{rows(bic)}\n").ok  # ratio 1: the x rule stands


@pytest.mark.parametrize("code", ["0006", "0012", "0024", "2412", "4415", "6409", "9412",
                                  "23012", "23021"])
@pytest.mark.parametrize("n", [12, 40, 120])
def test_end_wedge_ratio_separates_forward_and_backward(code, n):
    """Margins inside the measured ranges (forward ≤ 0.42, backward ≥ 2.43 over 146 sections,
    exploratory measurement of fix round 1): forward ≤ 0.5, mirrored ≥ 2.0; threshold 1.6."""
    s = normalise_coordinates(naca(code, n).selig())[0]
    w_te, w_le = end_wedges(s)
    assert w_te <= 0.5 * w_le
    # a backwards file assembles into a loop cut at the round nose (the true TE in the middle)
    j = int(np.argmin(s[:, 0]))
    back = np.vstack([s[j:], s[:j]])
    w_te, w_le = end_wedges(back)
    assert w_te >= 2.0 * w_le


@pytest.mark.parametrize(("first", "code"), [("1 2", "te_gap_implausible"),
                                             ("1.0 0.5", "te_gap_implausible"),
                                             ("0.5 1", "ambiguous_order")])
def test_two_number_first_line_spike_refused(first, code):
    """Where the order rule accepts the loop (first point near the TE x), the TE-gap check
    refuses it; otherwise the order rule already does."""
    assert _code(first + "\n" + rows(n2412()) + "\n") == code


# ======================================================================================
# VA-11: LE radius estimator and its derived domain
# ======================================================================================
@pytest.mark.parametrize("code", ["0006", "0012", "0018", "0030"])
@pytest.mark.parametrize("n", [100, 200, 400])
def test_le_radius_kink_error_matches_derivation(code, n):
    """E_k = −0.509·h/√(2r) (docs, "LE radius"): measured/predicted within 5 % (exploratory
    measurement: 0.973–0.999)."""
    t = int(code[2:]) / 100
    r = (5 * t * 0.2969) ** 2 / 2  # y = 5t·0.2969·√x + … → r = a²/2 [NACA-R460]
    p = normalise_coordinates(naca(code, n).selig())[0]
    g = geometry_properties(p)
    assert g.le_radius_method == "poly6"
    # the derivation's h: the spacing at the LE node (mean of its two panels). Since fix round
    # 2 (VB-2) `_le_h_over_r` returns the longest panel of the 7-node stencil instead, the h
    # of the resolution bound, which is ≥ this one on cosine-spaced input.
    j = find_leading_edge(p, LoopSpline(p)).index
    h = 0.5 * (math.dist(p[j], p[j - 1]) + math.dist(p[j + 1], p[j]))
    assert h <= _le_h_over_r(p, r) * r * (1 + 1e-12)  # equal on uniform LE spacing
    pred = -0.509 * h / math.sqrt(2 * r)
    assert abs((g.le_radius / r - 1) / pred - 1) <= 0.05


@pytest.mark.slow
def test_le_radius_claim_holds_in_the_derived_domain():
    """Where `resolved` (h/r ≤ 0.2, h ≤ 0.0211·√(2r) and |b/a| ≤ 0.45 since fix round 2, input
    and output): change ≤ 2 %
    (claim); symmetric sections also ≤ 1.86 % from the exact radius (derived accuracy bound)."""
    bad, n_res = [], 0
    for code in ["0006", "0012", "0024", "2412", "4406", "4415", "23012", "9412"]:
        r_ex = (5 * int(code[2:]) / 100 * 0.2969) ** 2 / 2 if code.startswith("00") else None
        for nin in (100, 200, 280):
            p = normalise_coordinates(naca(code, nin).selig())[0]
            for spacing in ("cosine", "curvature"):
                for n in (121, 122, 161, 241):
                    rp = repanel(p, n, spacing)
                    le = rp.preserved["le_radius"]
                    if not le["resolved"]:
                        assert not le["ok"]
                        continue
                    n_res += 1
                    if abs(le["delta"]) > 0.02:
                        bad.append((code, nin, spacing, n, "delta", le["delta"]))
                    for g in (rp.before, rp.after):
                        if r_ex and abs(g.le_radius / r_ex - 1) > 0.0186:
                            bad.append((code, nin, spacing, n, "acc", g.le_radius / r_ex - 1))
    assert not bad, bad
    # floor 100 under the round-1 domain; the round-2 domain (VB-1…VB-3) resolves 84 of these
    # 192 cases (measured), so the floor is 80, set after that measurement
    assert n_res >= 80, n_res


def test_le_resolved_domain_is_both_conditions():
    r = 0.0158
    assert _le_resolved(0.2, r) and not _le_resolved(0.2001, r)
    # large radius: the kink condition h ≤ LE_KINK_RESOLUTION·√(2r) governs (fix round 2,
    # VB-1: the constant was re-derived off-node, 0.0338 → 0.0211)
    r = 0.5
    k = LE_KINK_RESOLUTION
    assert not _le_resolved(0.1, r) and _le_resolved(k / r, r) and not _le_resolved(1.01 * k / r, r)


# ======================================================================================
# VA-12: x of max camber below the camber resolution
# ======================================================================================
def test_symmetric_x_max_camber_undefined_and_not_compared():
    p = normalise_coordinates(naca4("0012", 100).selig())[0]
    g = geometry_properties(p)
    assert not g.x_max_camber_defined and g.x_max_camber == 0.0
    assert abs(g.max_camber) <= CAMBER_RESOLUTION
    rp = repanel(p, 122, "cosine")
    xc = rp.preserved["x_max_camber"]
    assert xc["compared"] is False and xc["ok"] is True
    (res,) = evaluate_constraints(p, [{"kind": "camber_max_x", "max": 0.5}])
    assert not res.ok and "undefined" in res.message
    with pytest.raises(EditRejectedError) as e:
        apply_edit(p, {"op": "move_highpoints", "x_camber": 0.4})
    assert e.value.code == "invalid_edit"
    assert geometry_properties(normalise_coordinates(naca4("2412", 100).selig())[0]
                               ).x_max_camber_defined


# ======================================================================================
# VA-5…VA-10, VA-17: every failure path is typed
# ======================================================================================
@pytest.mark.parametrize("text", [
    '{"coordinates": [[1' + "0" * 400 + ", 0], [0, 0], [1, 1]]}",
    '{"generator": {"family": "naca4", "params": {"m": 1e308, "p": 0.4, "t": 0.12}}}',
    '{"generator": {"family": "naca4", "params": {"m": true, "p": 0.4, "t": 0.12}}}',
    "N\n1e999 1e999\n" + rows(n2412()) + "\n",
    "N\n" + rows(1e200 * n2412()) + "\n",
    "N\n-2 3 a 1.0D-3 5\n" + rows(n2412()) + "\n",
])
def test_extreme_values_raise_typed_errors(text):
    _code(text)


def test_service_lone_surrogate_typed():
    with pytest.raises(AirfoilServiceError):
        import_airfoil_use_case({"text": "N\ud800\n" + rows(n2412()) + "\n"})


def test_path_errors_typed(tmp_path):
    assert _code(tmp_path / "a\x00b.dat") == "invalid_source"
    f = tmp_path / "locked.dat"
    f.write_text(SEL_TEXT)
    f.chmod(0)
    try:
        if os.access(f, os.R_OK):  # pragma: no cover - running as root
            pytest.skip("file readable despite mode 000 (root)")
        assert _code(f) == "file_unreadable"
    finally:
        f.chmod(0o600)


def test_dos_eof_then_nul_padding_is_text():
    r = import_airfoil((SEL_TEXT + "\x1a").encode() + b"\x00" * 64)
    assert r.ok and "dos_eof" in r.codes()
    assert _code(b"N\x00" + SEL_TEXT.encode() + b"\x1a") == "binary_file"  # NUL before EOF


@pytest.mark.parametrize("call", [
    lambda p: apply_edit(p, {"op": "scale", "factor": 10**400}),
    lambda p: apply_edit(p, {"op": "set_thickness", "value": 1e300}),
    lambda p: apply_edit(p, {"op": "scale", "factor": True}),
    lambda p: apply_edits(p, None),
    lambda p: evaluate_constraints(p, [{"kind": "thickness_max", "min": "a"}]),
    lambda p: evaluate_constraints(p, [{"kind": "thickness_at", "x": 10**400, "min": 0}]),
    lambda p: evaluate_constraints(p, "thickness_max"),
    lambda p: apply_edit(np.full((10, 2), np.nan), {"op": "normalise"}),
])
def test_edit_and_constraint_validation_typed(call):
    p = normalise_coordinates(naca4("2412", 60).selig())[0]
    with pytest.raises(EditRejectedError) as e:
        call(p)
    assert e.value.code in ("invalid_edit", "invalid_constraint")


# ======================================================================================
# VA-16: legacy parse_dat keeps its grammar
# ======================================================================================
@pytest.mark.parametrize("text", [
    "NACA 2412\n# c\n" + rows(n2412()) + "\n",
    "NACA 2412\n! c\n" + rows(n2412()) + "\n",
    "2412\n" + rows(n2412()) + "\n",
    "\nNACA 2412\n" + rows(n2412()) + "\n",
    "NACA 2412\n" + rows(n2412()) + " # c\n",
    "N\n1e999 1e999\n" + rows(n2412()) + "\n",
])
def test_legacy_parse_dat_refusals(text):
    with pytest.raises(AirfoilError):
        parse_dat(text)


def test_legacy_parse_dat_accepts_as_before():
    n, c, f = parse_dat(SEL_TEXT)
    assert (n, f) == ("NACA 2412", "selig") and c.shape == n2412().shape
