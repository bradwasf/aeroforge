"""Round-4 verification of R3-L2 (SPDX coverage, program_licence) and R3-W1 (CasADi pairing)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

ABSENT = object()


def notice_problems(
    expr: str, entries: list[tuple[str, str]], program: object = ABSENT
) -> list[str]:
    """binscan.check_notices on a minimal payload: COPYING, one licence file L for every entry."""
    d = Path(tempfile.mkdtemp())
    try:
        (d / "COPYING").write_text("x")
        (d / "L").write_text("x")
        doc = {
            "format": "aeroforge-notices/1",
            "licence": expr,
            "licence_files": ["COPYING"],
            "static_libraries": [
                {"name": n, "licence": lic, "licence_files": ["L"]} for n, lic in entries
            ],
            "bundled_libraries": [],
        }
        if program is not ABSENT:
            doc["program_licence"] = program
        (d / "NOTICES.json").write_text(json.dumps(doc))
        return binscan.check_notices(d, {"COPYING", "L", "NOTICES.json"}, [])
    finally:
        shutil.rmtree(d)


GPL, BSD = "GPL-2.0-or-later", "BSD-3-Clause"


# =============================================================================================
# SPDX parsing (R3-L2 fix): precedence, WITH, parentheses, refs; case fails closed
# =============================================================================================
def test_spdx_precedence_with_and_refs() -> None:
    p = binscan.parse_spdx
    assert p("A OR B AND C") == ("or", [("leaf", "A"), ("and", [("leaf", "B"), ("leaf", "C")])])
    assert p("(A OR B) AND C") == ("and", [("or", [("leaf", "A"), ("leaf", "B")]), ("leaf", "C")])
    assert p("GPL-3.0-or-later WITH GCC-exception-3.1 AND LicenseRef-x") == (
        "and",
        [("leaf", "GPL-3.0-or-later WITH GCC-exception-3.1"), ("leaf", "LicenseRef-x")],
    )
    assert p("DocumentRef-a:LicenseRef-b") == ("leaf", "DocumentRef-a:LicenseRef-b")
    for bad in (
        "MIT WITH",
        "WITH MIT",
        "MIT WITH X WITH Y",
        "(MIT",
        "MIT)",
        "MIT AND",
        "",
        "MIT and BSD-3-Clause",
    ):
        assert p(bad) is None, bad


@pytest.mark.parametrize(
    "expr,entry,program",
    [
        (f"{GPL} AND {BSD}", "bsd-3-clause", GPL),  # id case differs
        (
            f"{GPL} AND GPL-3.0-or-later WITH GCC-exception-3.1",
            "GPL-3.0-or-later",
            GPL,
        ),  # WITH dropped
        (f"{GPL} and {BSD}", BSD, GPL),  # lower-case operator
    ],
    ids=["id-case", "with-dropped", "lower-case-and"],
)
def test_near_misses_fail_closed(expr: str, entry: str, program: str) -> None:
    assert notice_problems(expr, [("e", entry)], program) != []


def test_one_or_alternative_is_enough_and_every_and_operand_is_needed() -> None:
    assert notice_problems(f"{GPL} AND (MIT OR Apache-2.0)", [("m", "Apache-2.0")], GPL) == []
    probs = notice_problems(f"{GPL} AND (MIT AND Apache-2.0)", [("m", "Apache-2.0")], GPL)
    assert any("licence MIT " in p for p in probs), probs


# =============================================================================================
# The kept R3-L2 'order' xfail, under the rule round 3 introduced (both halves hold today)
# =============================================================================================
def test_order_case_under_the_program_licence_rule() -> None:
    """'BSD AND GPL' with an entry for GPL only. Without program_licence the manifest is refused
    (whichever term comes first); with the program's licence named, BSD is reported."""
    assert any(
        "program_licence (the program's own licence) is not named" in p
        for p in notice_problems(f"{BSD} AND {GPL}", [("prog", GPL)])
    )
    assert any(
        f"licence {BSD} " in p for p in notice_problems(f"{BSD} AND {GPL}", [("prog", GPL)], GPL)
    )
    # the mirror image, which the round-3 non-xfail test requires to be clean, is clean once named
    assert notice_problems(f"{GPL} AND {BSD}", [("lapack", BSD)], GPL) == []


# =============================================================================================
# R4-L5: program_licence may name third-party licences
# =============================================================================================
R4_L5 = (
    "R4-L5: program_licence need only be 'part of' the expression (its ids a subset), so it may "
    "name the whole expression, an AND with a third-party licence, or an OR naming one; every "
    "licence it names then needs no notice entry, and the R2-L1 coverage rule (LAPACK's "
    "BSD-3-Clause in AVL) passes with no LAPACK entry. Nothing ties program_licence to the "
    "component definition's own licence either (BSD named as the program's passes with a GPL entry)"
)


@pytest.mark.xfail(strict=True, reason=R4_L5)
@pytest.mark.parametrize(
    "program",
    [f"{GPL} AND {BSD}", f"{BSD} AND {GPL}", f"{GPL} OR {BSD}"],
    ids=["whole-expression", "reordered-and", "or-with-third-party"],
)
def test_program_licence_cannot_exempt_third_party_licences(program: str) -> None:
    probs = notice_problems(f"{GPL} AND {BSD}", [], program)
    assert any(BSD in p for p in probs), probs


# =============================================================================================
# R3-W1: each CasADi plugin exception pairs one plugin with its own vendor library
# =============================================================================================
def _exceptions() -> list[dict[str, str]]:
    return json.loads((ROOT / "packaging/components/neuralfoil.json").read_text())["build"][
        "binscan_exceptions"
    ]


P, S = "site-packages/casadi/", " does not resolve inside the payload"


@pytest.mark.parametrize(
    "finding",
    [
        "libcasadi_nlpsol_knitro.dylib: @rpath/libipopt.3.dylib",
        "libcasadi_conic_mosek.dylib: @rpath/libxprs.dylib",
        "libcasadi_nlpsol_ccopt.dylib: @rpath/libknitro.dylib",
        "libcasadi_nlpsol_knitro.3.8.dylib: @rpath/libknitro.dylib",
        "libcasadi_nlpsol_knitro.dylib: @rpath/libknitro.dylibX",
        "libmatlab_ipc.dylib: @rpath/libipopt.dylib",
        "sub/libcasadi_nlpsol_knitro.dylib: @rpath/libknitro.dylib",
    ],
)
def test_cross_pairs_and_near_misses_are_not_excepted(finding: str) -> None:
    prob = P + finding + S
    assert binscan.apply_exceptions([prob], _exceptions())[0] == [prob]


@pytest.mark.parametrize(
    "plugin,lib",
    [
        ("conic_mosek", "libmosek64"),
        ("conic_xpress", "libxprs"),
        ("linsol_ma27", "libhsl"),
        ("nlpsol_ccopt", "libMad"),
        ("nlpsol_madnlp", "libMad"),
        ("nlpsol_conopt", "libconopt.4"),
        ("nlpsol_knitro", "libknitro"),
        ("nlpsol_snopt", "libsnopt7"),
    ],
)
def test_each_vendor_plugin_is_excepted_under_both_names(plugin: str, lib: str) -> None:
    """The pairs measured with binscan on the real casadi plugins (round-4 report)."""
    probs = [f"{P}libcasadi_{plugin}{v}.dylib: @rpath/{lib}.dylib{S}" for v in ("", ".3.7")]
    assert binscan.apply_exceptions(probs, _exceptions())[0] == []
