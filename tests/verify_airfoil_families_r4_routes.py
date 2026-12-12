"""Round-4 re-check (report Part E.A.3, V2): the route table of the extended VD-16 probe.

One entry per public callable with a numeric parameter in ``aeroforge.airfoil`` and per numeric
slot: ``"<callable>.<slot>": (kind, call)``, where ``kind`` is ``scalar``, ``array`` or ``count``
and ``call(value)`` makes a valid call with ``value`` in that slot. ``COVERED`` lists the public
callables the table covers; ``test_R4_V2_route_table_covers_every_public_numeric_callable`` checks
it against an introspection of the package, so a new public function cannot be missed. No tests
here; the matrix runs in ``verify_airfoil_families_r4_contracts.py``.
"""

from __future__ import annotations

import warnings
from decimal import Decimal

import numpy as np

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil import types as ty
from aeroforge.airfoil.families import bspline as bs
from aeroforge.airfoil.families import cst
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.families import parsec as pa

X = np.linspace(0.05, 0.95, 5)
UP = np.column_stack([X, 0.05 + 0 * X])
LO = np.column_stack([X, -0.05 + 0 * X])
CTRL = (0.02, 0.06, 0.07, 0.05, 0.02, 0.001)
BSURF = bs.BSplineSurface(CTRL)
BAF = bs.BSplineAirfoil(BSURF, bs.BSplineSurface(tuple(-c for c in CTRL)))
W = (0.17, 0.16, 0.15, 0.14)
CAF = cst.CSTAirfoil(W, tuple(-w for w in W), 0.001, -0.001)
PU = (0.35, 0.062, -0.45, 0.0012, -0.18, 0.0145)
PL = (0.30, -0.055, 0.50, -0.0008, -0.05, 0.0145)
PSURF = pa.ParsecSurface(*PU, upper=True)
PAF = pa.ParsecAirfoil(PSURF, pa.ParsecSurface(*PL, upper=False))
TF = n6.thickness_form("64", 0.12)
FDM = nm.four_digit_modified(0.12, 4.0, 0.5)
XF = np.linspace(0.0, 1.0, 21)
ZF = np.asarray(PSURF(XF))
PARSEC_NAMES = ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius")


def _parsec(i: int):
    def call(v):
        p = list(PU)
        p[i] = v
        return pa.ParsecSurface(*p, upper=True)

    return call


def _sec_kw(fn, *args, **kw):
    """Routes for a section generator's keyword slots (scalars) and its ``stations``."""
    return lambda name: lambda v: fn(*args, **{**kw, name: v})


R: dict[str, tuple[str, object]] = {
    # types
    "finite_array.x": ("array", lambda v: ty.finite_array("x", v)),
    "require_finite.x": ("array", lambda v: ty.require_finite(x=v)),
    "require_scalar.x": ("scalar", lambda v: ty.require_scalar(x=v)),
    "finite_scalar.x": ("scalar", lambda v: ty.finite_scalar("x", v)),  # added with VD-21 (#44)
    "require_int.n": ("count", lambda v: ty.require_int(0, n=v)),
    "resolve_stations.stations": ("array", ty.resolve_stations),
    "resolve_stations[count].stations": ("count", ty.resolve_stations),
    "monotonicity_warnings.stations": ("array", lambda v: ty.monotonicity_warnings(v, UP, LO)),
    "monotonicity_warnings.upper": ("array", lambda v: ty.monotonicity_warnings(X, v, LO)),
    "monotonicity_warnings.lower": ("array", lambda v: ty.monotonicity_warnings(X, UP, v)),
    "cosine_stations.n": ("count", ty.cosine_stations),
    "combine_normal.x": ("array", lambda v: ty.combine_normal(v, X, X, X)),
    "combine_normal.yt": ("array", lambda v: ty.combine_normal(X, v, X, X)),
    "combine_normal.yc": ("array", lambda v: ty.combine_normal(X, X, v, X)),
    "combine_normal.dyc": ("array", lambda v: ty.combine_normal(X, X, X, v)),
    "NumericalError.value": ("scalar", lambda v: ty.NumericalError("q", v, "c", "m")),
    "SectionCoordinates.stations": ("array", lambda v: ty.SectionCoordinates("s", v, UP, LO)),
    "SectionCoordinates.upper": ("array", lambda v: ty.SectionCoordinates("s", X, v, LO)),
    "SectionCoordinates.lower": ("array", lambda v: ty.SectionCoordinates("s", X, UP, v)),
    # naca6
    "thickness_form.thickness": ("scalar", lambda v: n6.thickness_form("64", v)),
    "thickness_form.rtol": ("scalar", lambda v: n6.thickness_form("64", 0.12, rtol=v)),
    "thickness_form.max_iter": ("count", lambda v: n6.thickness_form("64", 0.12, max_iter=v)),
    "ThicknessForm.half_thickness.x": ("array", TF.half_thickness),
    "ThicknessForm.upper_curve.n": ("count", TF.upper_curve),
    "mean_line_a.x": ("array", lambda v: n6.mean_line_a(v, 0.8, 0.2)),
    "mean_line_a.a": ("scalar", lambda v: n6.mean_line_a(X, v, 0.2)),
    "mean_line_a.cl_i": ("scalar", lambda v: n6.mean_line_a(X, 0.8, v)),
    "mean_line_6a_modified.x": ("array", lambda v: n6.mean_line_6a_modified(v, 0.2)),
    "mean_line_6a_modified.cl_i": ("scalar", lambda v: n6.mean_line_6a_modified(X, v)),
    "mean_lines_combined.x": ("array", lambda v: n6.mean_lines_combined(v, [(0.8, 0.2)])),
    "mean_lines_combined.a": ("scalar", lambda v: n6.mean_lines_combined(X, [(v, 0.2)])),
    "mean_lines_combined.cl_i": ("scalar", lambda v: n6.mean_lines_combined(X, [(0.8, v)])),
    "naca6_section.thickness": ("scalar", lambda v: n6.naca6_section("64", v, [(0.8, 0.2)])),
    "naca6_section.a": ("scalar", lambda v: n6.naca6_section("64", 0.12, [(v, 0.2)])),
    "naca6_section.cl_i": ("scalar", lambda v: n6.naca6_section("64", 0.12, [(0.8, v)])),
    "naca6_section.stations": ("array", lambda v: n6.naca6_section("64", 0.12, stations=v)),
    "naca6_section[count].stations": ("count", lambda v: n6.naca6_section("64", 0.12, stations=v)),
    "naca6a_section.thickness": ("scalar", lambda v: n6.naca6a_section("64A", v, 0.2)),
    "naca6a_section.cl_i": ("scalar", lambda v: n6.naca6a_section("64A", 0.12, v)),
    "naca6a_section.stations": ("array", lambda v: n6.naca6a_section("64A", 0.12, 0.2, stations=v)),
    "naca6.stations": ("count", lambda v: n6.naca6("64-212", stations=v)),
    # B-spline
    "clamped_knots.n_control": ("count", lambda v: bs.clamped_knots(v, 3)),
    "clamped_knots.degree": ("count", lambda v: bs.clamped_knots(6, v)),
    "basis_matrix.u": ("array", lambda v: bs.basis_matrix(v, 6)),
    "basis_matrix.n_control": ("count", lambda v: bs.basis_matrix(X, v)),
    "basis_matrix.degree": ("count", lambda v: bs.basis_matrix(X, 6, v)),
    "BSplineSurface.control": ("array", lambda v: bs.BSplineSurface(v)),
    "BSplineSurface.degree": ("count", lambda v: bs.BSplineSurface(CTRL, v)),
    "BSplineSurface.__call__.x": ("array", BSURF),
    "BSplineAirfoil.section.stations": ("array", BAF.section),
    "BSplineAirfoil.section[count].stations": ("count", BAF.section),
    "fit_bspline_surface.x": ("array", lambda v: bs.fit_bspline_surface(v, X, 4)),
    "fit_bspline_surface.z": ("array", lambda v: bs.fit_bspline_surface(X, v, 4)),
    "fit_bspline_surface.n_control": ("count", lambda v: bs.fit_bspline_surface(X, X, v)),
    "fit_bspline_surface.degree": ("count", lambda v: bs.fit_bspline_surface(X, X, 4, v)),
    # CST
    "class_function.psi": ("array", cst.class_function),
    "class_function.n1": ("scalar", lambda v: cst.class_function(X, v)),
    "class_function.n2": ("scalar", lambda v: cst.class_function(X, 0.5, v)),
    "bernstein.psi": ("array", lambda v: cst.bernstein(v, 3)),
    "bernstein.order": ("count", lambda v: cst.bernstein(X, v)),
    "cst_basis.psi": ("array", lambda v: cst.cst_basis(v, 3)),
    "cst_basis.order": ("count", lambda v: cst.cst_basis(X, v)),
    "cst_basis.n1": ("scalar", lambda v: cst.cst_basis(X, 3, v)),
    "cst_basis.n2": ("scalar", lambda v: cst.cst_basis(X, 3, 0.5, v)),
    "cst_surface.psi": ("array", lambda v: cst.cst_surface(v, W)),
    "cst_surface.weights": ("array", lambda v: cst.cst_surface(X, v)),
    "cst_surface.te_offset": ("scalar", lambda v: cst.cst_surface(X, W, v)),
    "cst_surface.n1": ("scalar", lambda v: cst.cst_surface(X, W, n1=v)),
    "cst_surface.n2": ("scalar", lambda v: cst.cst_surface(X, W, n2=v)),
    "CSTAirfoil.upper": ("array", lambda v: cst.CSTAirfoil(v, W)),
    "CSTAirfoil.lower": ("array", lambda v: cst.CSTAirfoil(W, v)),
    "CSTAirfoil.te_upper": ("scalar", lambda v: cst.CSTAirfoil(W, W, te_upper=v)),
    "CSTAirfoil.te_lower": ("scalar", lambda v: cst.CSTAirfoil(W, W, te_lower=v)),
    "CSTAirfoil.n1": ("scalar", lambda v: cst.CSTAirfoil(W, W, n1=v)),
    "CSTAirfoil.n2": ("scalar", lambda v: cst.CSTAirfoil(W, W, n2=v)),
    "CSTAirfoil.surfaces.psi": ("array", CAF.surfaces),
    "CSTAirfoil.section.stations": ("array", CAF.section),
    "CSTAirfoil.section[count].stations": ("count", CAF.section),
    "fit_cst_surface.psi": ("array", lambda v: cst.fit_cst_surface(v, X, 2)),
    "fit_cst_surface.zeta": ("array", lambda v: cst.fit_cst_surface(X, v, 2)),
    "fit_cst_surface.order": ("count", lambda v: cst.fit_cst_surface(X, X, v)),
    "fit_cst_surface.te_offset": ("scalar", lambda v: cst.fit_cst_surface(X, X, 2, te_offset=v)),
    "fit_cst_surface.n1": ("scalar", lambda v: cst.fit_cst_surface(X, X, 2, n1=v)),
    "fit_cst_surface.n2": ("scalar", lambda v: cst.fit_cst_surface(X, X, 2, n2=v)),
    "fit_cst.x": ("array", lambda v: cst.fit_cst(v, XF, -XF, 2, fit_te=True)),
    "fit_cst.upper": ("array", lambda v: cst.fit_cst(XF, v, -XF, 2, fit_te=True)),
    "fit_cst.lower": ("array", lambda v: cst.fit_cst(XF, XF, v, 2, fit_te=True)),
    "fit_cst.order": ("count", lambda v: cst.fit_cst(XF, XF, -XF, v, fit_te=True)),
    "fit_cst.n1": ("scalar", lambda v: cst.fit_cst(XF, XF, -XF, 2, fit_te=True, n1=v)),
    "fit_cst.n2": ("scalar", lambda v: cst.fit_cst(XF, XF, -XF, 2, fit_te=True, n2=v)),
    # 4-digit-modified, 16-series, reflexed 5-digit
    "a0_from_le_index.index": ("scalar", nm.a0_from_le_index),
    "FourDigitModified.half_thickness.x": ("array", FDM.half_thickness),
    "four_digit_modified.thickness": ("scalar", lambda v: nm.four_digit_modified(v)),
    "four_digit_modified.le_index": ("scalar", lambda v: nm.four_digit_modified(0.12, v)),
    "four_digit_modified.x_max": ("scalar", lambda v: nm.four_digit_modified(0.12, 6.0, v)),
    "four_digit_modified.a0": ("scalar", lambda v: nm.four_digit_modified(0.12, a0=v)),
    "four_digit_modified.d1": ("scalar", lambda v: nm.four_digit_modified(0.12, d1=v)),
    "naca4_half_thickness.x": ("array", lambda v: nm.naca4_half_thickness(v, 0.12)),
    "naca4_half_thickness.thickness": ("scalar", lambda v: nm.naca4_half_thickness(X, v)),
    "k2_over_k1.p": ("scalar", lambda v: nm.k2_over_k1(v, 0.2)),
    "k2_over_k1.m": ("scalar", lambda v: nm.k2_over_k1(0.15, v)),
    "reflexed_mean_line.x": ("array", lambda v: nm.reflexed_mean_line(v, 0.15, 0.2, 15.0)),
    "reflexed_mean_line.p": ("scalar", lambda v: nm.reflexed_mean_line(X, v, 0.2, 15.0)),
    "reflexed_mean_line.m": ("scalar", lambda v: nm.reflexed_mean_line(X, 0.15, v, 15.0)),
    "reflexed_mean_line.k1": ("scalar", lambda v: nm.reflexed_mean_line(X, 0.15, 0.2, v)),
    "naca4_modified_section.thickness": ("scalar", lambda v: nm.naca4_modified_section(v)),
    "naca4_modified_section.le_index": ("scalar", lambda v: nm.naca4_modified_section(0.12, v)),
    "naca4_modified_section.x_max": ("scalar", lambda v: nm.naca4_modified_section(0.12, 6.0, v)),
    "naca4_modified_section.a0": ("scalar", lambda v: nm.naca4_modified_section(0.12, a0=v)),
    "naca4_modified_section.d1": ("scalar", lambda v: nm.naca4_modified_section(0.12, d1=v)),
    "naca4_modified_section.stations": (
        "array", lambda v: nm.naca4_modified_section(0.12, stations=v)),
    "naca16_section.thickness": ("scalar", lambda v: nm.naca16_section(v, 0.2)),
    "naca16_section.cl_i": ("scalar", lambda v: nm.naca16_section(0.12, v)),
    "naca16_section.stations": ("array", lambda v: nm.naca16_section(0.12, 0.2, stations=v)),
    "naca16_section[count].stations": (
        "count", lambda v: nm.naca16_section(0.12, 0.2, stations=v)),
    "te_blend_weight.s": ("array", nm.te_blend_weight),
    "sixteen_te_min_monotone_length.thickness": (
        "scalar", lambda v: nm.sixteen_te_min_monotone_length(v, 0.2)),
    "sixteen_te_min_monotone_length.cl_i": (
        "scalar", lambda v: nm.sixteen_te_min_monotone_length(0.12, v)),
    "sixteen_te_blend_length.thickness": ("scalar", lambda v: nm.sixteen_te_blend_length(v, 0.2)),
    "sixteen_te_blend_length.cl_i": ("scalar", lambda v: nm.sixteen_te_blend_length(0.12, v)),
    "naca5_reflexed_section.stations": (
        "count", lambda v: nm.naca5_reflexed_section("23112", stations=v)),
    "naca_modified.stations": ("count", lambda v: nm.naca_modified("0012-64", stations=v)),
    # PARSEC
    "basis.x": ("array", pa.basis),
    "basis.derivative": ("count", lambda v: pa.basis(X, v)),
    **{f"ParsecSurface.{n}": ("scalar", _parsec(i)) for i, n in enumerate(PARSEC_NAMES)},
    "ParsecSurface.__call__.x": ("array", PSURF),
    "ParsecSurface.__call__.derivative": ("count", lambda v: PSURF(X, v)),
    "ParsecAirfoil.section.stations": ("array", PAF.section),
    "ParsecAirfoil.section[count].stations": ("count", PAF.section),
    "recover_parameters.coefficients": ("array", pa.recover_parameters),
    "fit_parsec_surface.x": ("array", lambda v: pa.fit_parsec_surface(v, ZF)),
    "fit_parsec_surface.z": ("array", lambda v: pa.fit_parsec_surface(XF, v)),
}  # fmt: skip
ROUTES = R

# Public callables with numeric parameters that the table covers (module, name). Excluded:
# finite_cache and given (no numeric parameter), reflexed_line_from_designation (string only),
# FitResult, BSplineSurface.spline, the frozen result records' properties, and the dataclass
# records FourDigitModified / ThicknessForm, which the generators construct (their numeric fields
# are covered through four_digit_modified and thickness_form).
COVERED = {
    "types": {"finite_array", "finite_scalar", "require_finite", "require_scalar", "require_int",
              "resolve_stations", "monotonicity_warnings", "cosine_stations", "combine_normal",
              "NumericalError", "SectionCoordinates"},
    "naca6": {"thickness_form", "ThicknessForm", "mean_line_a", "mean_line_6a_modified",
              "mean_lines_combined", "naca6_section", "naca6a_section", "naca6"},
    "bspline": {"clamped_knots", "basis_matrix", "BSplineSurface", "BSplineAirfoil",
                "fit_bspline_surface"},
    "cst": {"class_function", "bernstein", "cst_basis", "cst_surface", "CSTAirfoil",
            "fit_cst_surface", "fit_cst"},
    "naca_modified": {"a0_from_le_index", "FourDigitModified", "four_digit_modified",
                      "naca4_half_thickness", "k2_over_k1", "reflexed_mean_line",
                      "naca4_modified_section", "naca16_section", "te_blend_weight",
                      "sixteen_te_min_monotone_length", "sixteen_te_blend_length",
                      "naca5_reflexed_section", "naca_modified"},
    "parsec": {"basis", "ParsecSurface", "ParsecAirfoil", "recover_parameters",
               "fit_parsec_surface"},
}  # fmt: skip
EXCLUDED = {"finite_cache", "given", "reflexed_line_from_designation", "FitResult"}

# Bad values per slot kind (E.A.3 V2)
SCALAR_BAD = {
    "None": None, "list1": [0.1], "2d": np.full((2, 2), 0.1), "str_num": "0.12", "str_nan": "nan",
    "bytes": b"1", "bool": True, "np_bool": np.bool_(True), "np_nan": np.float64("nan"),
    "int_huge": 10**400, "nan": float("nan"), "inf": float("inf"), "-inf": float("-inf"),
    "sNaN": Decimal("sNaN"), "complex": 1j, "object": object(),
}  # fmt: skip
ARRAY_BAD = {
    "None": None, "str_num": "0.12", "str_nan": "nan", "bytes": b"1", "bool": True,
    "np_bool": np.bool_(True), "bool_list": [True, False], "nan_in": [0.1, float("nan")],
    "inf_in": [0.1, float("inf")], "str_in": [0.1, "0.2"], "ragged": [[0.1], [0.2, 0.3]],
    "int_huge": 10**400, "nan": float("nan"), "sNaN": Decimal("sNaN"), "complex": 1j,
    "object": object(),
}  # fmt: skip
COUNT_BAD = {
    "None": None, "str_num": "3", "bool": True, "np_bool": np.bool_(True), "float": 2.5,
    "float_int": 3.0, "neg": -5, "np_neg": np.int64(-1), "int_2_63": 2**63, "int_huge": 10**400,
    "nan": float("nan"), "inf": float("inf"), "object": object(), "list1": [3],
}  # fmt: skip
BAD = {"scalar": SCALAR_BAD, "array": ARRAY_BAD, "count": COUNT_BAD}
# None is the documented "omitted" value of these optional parameters
NONE_IS_DEFAULT = {"fit_cst_surface.te_offset", "four_digit_modified.a0", "four_digit_modified.d1",
                   "naca4_modified_section.a0", "naca4_modified_section.d1"}  # fmt: skip


def _finite(obj) -> bool:
    if isinstance(obj, tuple):
        return all(_finite(o) for o in obj)
    if hasattr(obj, "upper") and hasattr(obj, "stations"):
        return _finite((obj.stations, obj.upper, obj.lower))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return bool(np.all(np.isfinite(np.asarray(obj, dtype=float))))
    except (TypeError, ValueError, OverflowError, ArithmeticError):
        return True  # a non-numeric (or unconvertible) record field: not a NaN/inf output


def classify(route: str, label: str, call, value) -> str:
    """``ok`` | ``unnamed`` | ``leak:<Type>`` | ``accepted`` | ``nonfinite`` (see the script)."""
    slot = route.rsplit(".", 1)[-1]
    if value is None and route in NONE_IS_DEFAULT:
        return "ok"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = call(value)
    except ValueError as exc:
        return "ok" if slot in str(exc) else "unnamed"
    except Exception as exc:
        return f"leak:{type(exc).__name__}"
    return "accepted" if _finite(r) else "nonfinite"


def matrix() -> dict[str, dict[str, str]]:
    return {route: {label: classify(route, label, call, v) for label, v in BAD[kind].items()}
            for route, (kind, call) in ROUTES.items()}  # fmt: skip
