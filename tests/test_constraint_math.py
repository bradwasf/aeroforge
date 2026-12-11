"""Regression tests for constraint verdicts (D6), unit checks (D8), expression limits (D11),
and the smaller fixes D5, D7, D9 from the service verification report.

Reference values are analytic (stated per test) or come from an exact oracle: expressions
built only from ``+ − × ÷``, integer powers, ``abs``, ``min`` and ``max`` are evaluated
exactly with ``fractions.Fraction`` at sample points of the input box; the interval
enclosure must contain every such exact value (inclusion property, Moore, Kearfott & Cloud
2009, Thm 5.1). No tolerance is needed: both sides are exact rationals.
"""

from __future__ import annotations

import json
from fractions import Fraction
from itertools import product

import pytest
import service_toy_plugins as TP
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.model.aircraft import Constraint, output_names
from aeroforge.model.units import unit_def
from aeroforge.service import AeroForgeService
from aeroforge.service.constraint_math import (
    Interval,
    Unbounded,
    UnitMismatch,
    expression_dimension,
    interval_evaluate,
)
from aeroforge.service.service import LINEARISED_LABEL, evaluate_constraint


def inp(name, value, u, *, prov="analytical", validity="unvalidated"):
    return {"name": name, "value": value, "total_uncertainty": u, "provenance": prov,
            "validity": validity}


def verdict(expr, comp, bound, boxes):
    names = sorted(output_names(expr))
    c = Constraint(expression=expr, comparator=comp, bound=bound)
    return evaluate_constraint(c, [inp(n, x, u) for n, (x, u) in zip(names, boxes, strict=True)])


# =========================================================================================
# D6: verdicts come from a rigorous enclosure
# =========================================================================================
@pytest.mark.parametrize("expr,comp,bound,boxes,expected", [
    # exact range [0, 1] (abs over [-1, 1]); bound inside → indeterminate
    ("abs(a.x)", "<=", 0.5, [(0.0, 1.0)], "indeterminate"),
    # abs over [-1, 1] ⊂ [0, 1]: ≤ 1 holds everywhere → met (abs handled exactly)
    ("abs(a.x)", "<=", 1.0, [(0.0, 1.0)], "met"),
    # x**2 over [-1, 1] is exactly [0, 1] (even power handled exactly) → ≥ 0 met
    ("a.x ** 2", ">=", 0.0, [(0.0, 1.0)], "met"),
    # x**2 over [2, 4] = [4, 16] → ≤ 3 violated everywhere
    ("a.x ** 2", "<=", 3.0, [(3.0, 1.0)], "violated"),
    # x**3 over [-2, 0] = [-8, 0] → ≤ 0 met (odd power monotone)
    ("a.x ** 3", "<=", 0.0, [(-1.0, 1.0)], "met"),
    # 1/x with x ∈ [-0.1, 1.1] contains a pole → indeterminate, never met
    ("1 / a.x", "<=", 10.0, [(0.5, 0.6)], "indeterminate"),
    # 1/x with x ∈ [0.5, 1.5] = [2/3, 2] → ≤ 10 met
    ("1 / a.x", "<=", 10.0, [(1.0, 0.5)], "met"),
    # sqrt of an interval reaching below 0 → indeterminate
    ("sqrt(a.x)", ">=", 0.0, [(0.0, 0.5)], "indeterminate"),
    # sqrt over [4, 9] = [2, 3] → ≥ 2 met (edge exact)
    ("sqrt(a.x)", ">=", 2.0, [(6.5, 2.5)], "met"),
    # min(x, y) over x ∈ [1, 3], y ∈ [2, 4] = [1, 3] → ≥ 1 met (edge), ≥ 1.5 indeterminate
    ("min(a.x, b.y)", ">=", 1.0, [(2.0, 1.0), (3.0, 1.0)], "met"),
    ("min(a.x, b.y)", ">=", 1.5, [(2.0, 1.0), (3.0, 1.0)], "indeterminate"),
    # max(x, y) over the same box = [2, 4] → < 2 impossible: ≤ 1.9 violated
    ("max(a.x, b.y)", "<=", 1.9, [(2.0, 1.0), (3.0, 1.0)], "violated"),
    # x*y over x, y ∈ [1, 2] = [1, 4] → ≥ 1 met
    ("a.x * b.y", ">=", 1.0, [(1.5, 0.5), (1.5, 0.5)], "met"),
    # non-integer power of a positive interval: x**1.5 over [1, 4] = [1, 8] → ≤ 8.1 met
    ("a.x ** 1.5", "<=", 8.1, [(2.5, 1.5)], "met"),
    # non-integer power of an interval reaching 0 → indeterminate
    ("a.x ** 1.5", "<=", 8.1, [(0.5, 0.5)], "indeterminate"),
])
def test_interval_verdicts(expr, comp, bound, boxes, expected):
    r = verdict(expr, comp, bound, boxes)
    assert r["basis"] == "within_uncertainty" and r["method"] == "interval_arithmetic"
    assert r["status"] == expected, r


def test_dependency_problem_is_conservative_never_a_false_met():
    """x*x over [-1, 1]: interval multiplication gives [-1, 1] (true range [0, 1]); the
    verdict for ≥ 0 is therefore indeterminate (over-wide), never violated/met wrongly."""
    r = verdict("a.x * a.x", ">=", 0.0, [(0.0, 1.0)])
    assert r["status"] == "indeterminate"
    assert r["value"]["interval"] == [-1.0, 1.0]


def test_secant_estimate_is_reported_but_never_decides():
    """The verifier's counterexample: abs(x), x = 0 ± 1. The old secant half-width is 0
    (reported as the labelled linearised estimate), the rigorous half-width is 1."""
    r = verdict("abs(a.x)", "<=", 0.5, [(0.0, 1.0)])
    assert r["status"] == "indeterminate"
    assert r["linearised_estimate"] == {"uncertainty": 0.0, "unit": "1", "label": LINEARISED_LABEL}
    assert r["value"]["uncertainty"] == 1.0 and r["value"]["interval"] == [0.0, 1.0]
    assert r["margin"]["interval"] == [-0.5, 0.5]


def test_pole_gives_indeterminate_with_no_numbers_and_a_reason():
    r = verdict("1 / a.x", "<=", 10.0, [(0.5, 0.6)])
    assert r["value"]["interval"] is None and r["value"]["uncertainty"] is None
    assert "division by an interval containing zero" in r["reason"]
    json.dumps(r, allow_nan=False)  # no inf/nan reaches JSON


def test_overflow_is_indeterminate_not_inf():
    r = verdict("a.x * 1e300 * 1e10", ">=", 0.0, [(1.0, 0.5)])
    assert r["status"] == "error"  # the nominal value itself overflows to inf
    r = verdict("a.x ** 2", ">=", 0.0, [(1e200, 1e199)])
    assert r["status"] in ("error", "indeterminate")
    json.dumps(r, allow_nan=False)


def test_unquantified_inputs_keep_nominal_only():
    c = Constraint(expression="a.x * b.y", comparator=">=", bound=0.0)
    r = evaluate_constraint(c, [inp("a.x", 1.0, 0.1), inp("b.y", 1.0, None)])
    assert r["basis"] == "nominal_only" and r["method"] == "nominal"
    assert r["value"]["interval"] is None and r["linearised_estimate"] is None


def test_input_box_and_linear_ops_are_exact():
    """0.7 − 0.7 = 0 exactly over the box [1 − 0.3, …] − […, 0.5 + 0.2] (exact rationals of
    the given floats): the met edge is not lost to rounding (verifier LINEAR_CASES[5])."""
    iv = Interval.around(1.0, 0.3) - Interval.around(0.5, 0.2)
    assert iv.lo == Fraction(1.0) - Fraction(0.3) - Fraction(0.5) - Fraction(0.2)
    lo, hi = iv.floats()
    assert Fraction(lo) <= iv.lo and Fraction(hi) >= iv.hi


def test_reported_float_endpoints_round_outward():
    iv = Interval.point(1.0) / Interval.point(3.0)  # 1/3 is not a float
    lo, hi = iv.floats()
    assert Fraction(lo) < Fraction(1, 3) < Fraction(hi)


_LEAVES = st.sampled_from(["a.x", "b.y", "2", "0.5", "3"])


def _exprs():
    return st.recursive(
        _LEAVES,
        lambda sub: st.one_of(
            st.tuples(sub, st.sampled_from(["+", "-", "*", "/"]), sub).map(
                lambda t: f"({t[0]} {t[1]} {t[2]})"),
            st.tuples(sub, st.sampled_from([2, 3])).map(lambda t: f"({t[0]}) ** {t[1]}"),
            sub.map(lambda e: f"abs({e})"),
            sub.map(lambda e: f"(-{e})"),
            st.tuples(sub, sub).map(lambda t: f"min({t[0]}, {t[1]})"),
            st.tuples(sub, sub).map(lambda t: f"max({t[0]}, {t[1]})"),
        ),
        max_leaves=6,
    )


def _exact(expr: str, env: dict[str, Fraction]) -> Fraction:
    import ast

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return Fraction(float(n.value))
        if isinstance(n, ast.Attribute):
            return env[f"{n.value.id}.{n.attr}"]
        if isinstance(n, ast.UnaryOp):
            return -ev(n.operand)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            return {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b,
                    ast.Div: lambda: a / b, ast.Pow: lambda: a ** int(b)}[type(n.op)]()
        args = [ev(x) for x in n.args]
        return {"abs": lambda: abs(args[0]), "min": lambda: min(args),
                "max": lambda: max(args)}[n.func.id]()

    return ev(ast.parse(expr, mode="eval"))


@settings(max_examples=300, deadline=None)
@given(expr=_exprs(), x=st.floats(-4, 4), ux=st.floats(0, 2), y=st.floats(-4, 4),
       uy=st.floats(0, 2), t=st.floats(0, 1), s=st.floats(0, 1))
def test_enclosure_contains_every_exact_value(expr, x, ux, y, uy, t, s):
    if "a.x" not in expr and "b.y" not in expr:
        return
    box = {"a.x": Interval.around(x, ux), "b.y": Interval.around(y, uy)}
    try:
        iv = interval_evaluate(expr, box)
    except Unbounded:
        return  # a pole/domain edge in the box: reported indeterminate
    xs = [box["a.x"].lo, box["a.x"].hi, box["a.x"].lo + Fraction(t) * (box["a.x"].hi - box["a.x"].lo)]
    ys = [box["b.y"].lo, box["b.y"].hi, box["b.y"].lo + Fraction(s) * (box["b.y"].hi - box["b.y"].lo)]
    for px, py in product(xs, ys):
        try:
            v = _exact(expr, {"a.x": px, "b.y": py})
        except ZeroDivisionError:
            pytest.fail(f"enclosure {iv} for {expr} although the box contains a pole")
        assert iv.lo <= v <= iv.hi, (expr, px, py, v, iv)


# =========================================================================================
# D8: dimensional analysis through the expression tree
# =========================================================================================
M = unit_def("m").dim
KG = unit_def("kg").dim


def _dims(**kw):
    return {f"n.{k}": v for k, v in kw.items()}


@pytest.mark.parametrize("expr,dims,expected", [
    ("n.len * n.len", _dims(len=M), "m^2"),
    ("n.len ** 2 - 1", _dims(len=M), "m^2"),            # bare number takes the SI unit
    ("sqrt(n.len * n.len)", _dims(len=M), "m"),
    ("n.len / n.other - 1", _dims(len=M, other=M), "1"),
    ("2 * n.len + 3 * n.other", _dims(len=M, other=M), "m"),
    ("abs(n.len) + max(n.len, 1)", _dims(len=M), "m"),
    ("(n.vol) ** (1/3)", {"n.vol": tuple(3 * e for e in M)}, "m"),
])
def test_consistent_expressions_have_the_expected_dimension(expr, dims, expected):
    from aeroforge.model.quantity import parse_unit_expression
    from aeroforge.model.units import DIMENSIONLESS

    want = DIMENSIONLESS if expected == "1" else parse_unit_expression(expected)[1]
    assert expression_dimension(expr, dims) == want


@pytest.mark.parametrize("expr,dims,needle", [
    ("n.len + n.mass", _dims(len=M, mass=KG), "cannot add"),
    ("n.len - n.mass", _dims(len=M, mass=KG), "cannot subtract"),
    ("min(n.len, n.mass)", _dims(len=M, mass=KG), "min()"),
    ("sqrt(n.len)", _dims(len=M), "fractional dimension"),
    ("n.len ** n.other", _dims(len=M, other=M), "exponent must be dimensionless"),
    ("n.len ** n.ratio", {"n.len": M, "n.ratio": (0, 0, 0, 0, 0, 0)}, "constant number"),
    ("n.len ** 0.3", _dims(len=M), "fractional dimension"),
])
def test_inconsistent_expressions_are_rejected_with_a_clear_message(expr, dims, needle):
    with pytest.raises(UnitMismatch, match=None) as ei:
        expression_dimension(expr, dims)
    assert needle in str(ei.value), str(ei.value)


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.mark.parametrize("expr,bound,status_is_error", [
    ("planform.area + loading.wing_loading", "1 m^2", True),   # m² + kg/m²
    ("planform.area * 2", "1 m^2", False),
    ("planform.area * 2", "1 m", True),                         # m² vs bound m
    ("sqrt(planform.area)", "1 m", False),
])
def test_compound_unit_check_in_compliance(svc, expr, bound, status_is_error):
    me = svc.local_session("alice")
    m = TP.model_dict()
    m["constraints"] = {"C-X": {"expression": expr, "comparator": ">=", "bound": bound}}
    pid = svc.create_project("U", model=m, template="toy-fixed-wing", by=me)["id"]
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    c = svc.check_constraints(pid)["constraints"][0]
    assert (c["status"] == "error") is status_is_error, c
    if status_is_error:
        assert "unit mismatch" in c["reason"] and c["value"] is None


# =========================================================================================
# D11: size limits at validation time
# =========================================================================================
def _balanced(levels: int) -> str:
    return "a.x" if levels == 0 else f"({_balanced(levels - 1)}+{_balanced(levels - 1)})"


@pytest.mark.parametrize("expr,needle", [
    ("-" * 70 + "a.x", "nested deeper"),
    ("a.x" + " + a.x" * 70, "nested deeper"),            # a left-associative sum nests
    (_balanced(8), "more than"),                         # 256 terms, shallow, < 2000 chars
    ("a.x + " + "1" * 2000, "longer than"),
    ("min(a.x)", "at least 2 arguments"),
    ("abs(a.x, b.y)", "one argument"),
    ("a.x + True", "numeric constants"),
    ("min(*a.x, b.y)", "disallowed syntax|unpacking"),
])
def test_expression_limits(expr, needle):
    with pytest.raises(ValueError, match=needle):
        Constraint(expression=expr, comparator="<=", bound=1.0)


def test_realistic_expressions_stay_valid():
    for e in ("stability.static_margin", "performance.range - 1.2e6",
              "sqrt(a.x ** 2 + b.y ** 2) / max(c.z, 1e-6)", "-" * 30 + "a.x",
              " + ".join(f"n{i}.x" for i in range(50)),     # a 50-term sum
              "(" * 60 + "a.x" + ")" * 60):  # redundant parentheses add no AST depth
        Constraint(expression=e, comparator="<=", bound=1.0)


# =========================================================================================
# D5: get_run respects the project allow-list without disclosing other projects' runs
# =========================================================================================
def test_get_run_allowlist_and_no_disclosure(svc):
    from aeroforge.service.errors import NotFoundError
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    me = svc.local_session("alice")
    for name in ("Demo", "Other"):
        svc.create_project(name, model=TP.model_dict(), template="toy-fixed-wing", by=me)
    mine = svc.run_analyses("demo", by=me, wait=True, timeout=60)
    theirs = svc.run_analyses("other", by=me, wait=True, timeout=60)
    g = AgentGateway(svc, permissions=AgentPermissions(projects=["demo"]))
    assert g.call("get_run", {"run_id": mine["id"]})["id"] == mine["id"]
    errs = []
    for rid in (theirs["id"], "0" * 32):
        with pytest.raises(NotFoundError) as ei:
            g.call("get_run", {"run_id": rid})
        errs.append(ei.value.message.replace(rid, "<id>"))
    assert errs[0] == errs[1]  # an existing foreign run looks exactly like a missing one
    assert AgentGateway(svc).call("get_run", {"run_id": theirs["id"]})["id"] == theirs["id"]


# =========================================================================================
# D7: benchmark evidence by exact solver id from structured metadata
# =========================================================================================
def test_benchmark_attribution_uses_exact_ids_only(tmp_path, monkeypatch):
    from aeroforge.service.report import _benchmarks_for

    root = tmp_path / "bench"
    (root / "toy-solver").mkdir(parents=True)
    (root / "toy-solver" / "notes.md").write_text("toy-solver results")        # not structured
    (root / "toy-solver" / "other.json").write_text(json.dumps({"solver": "x"}))
    (root / "renamed.json").write_text(json.dumps({"solver": "toy-solver"}))   # path says nothing
    (root / "obj.json").write_text(json.dumps({"adapter": {"id": "toy-solver"}}))
    (root / "case.json").write_text(json.dumps({"solver": "Toy-Solver"}))      # not exact
    (root / "sub.json").write_text(json.dumps({"solver": "toy-solver-v2"}))
    (root / "list.json").write_text(json.dumps([{"solver": "toy-solver"}]))
    monkeypatch.setenv("AEROFORGE_BENCHMARKS", str(root))
    assert [b["path"] for b in _benchmarks_for("toy-solver")] == ["obj.json", "renamed.json"]


# =========================================================================================
# D9: malformed --memory-budget is a usage error (exit 2, message, no traceback)
# =========================================================================================
@pytest.mark.parametrize("value", ["abc", "GiB", "1.2.3GiB", "inf", "nan", "-1GiB", "1e999"])
def test_cli_memory_budget_errors_exit_2(tmp_path, value, capsys):
    from aeroforge.cli import main

    with pytest.raises(SystemExit) as ei:
        main(["--home", str(tmp_path / "h"), "settings", "--memory-budget", value])
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert "--memory-budget" in err and "Traceback" not in err


def test_cli_memory_budget_still_parses_valid_sizes(tmp_path, capsys):
    from aeroforge.cli import main

    assert main(["--home", str(tmp_path / "h"), "--json", "settings",
                 "--memory-budget", "1 GiB"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["execution"]["memory_budget_bytes"] == 1024**3
