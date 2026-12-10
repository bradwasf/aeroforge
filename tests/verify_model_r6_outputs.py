"""Round-6 re-check: stored outputs after fix round 5 (R5-3a, R5-3b, R5-4, R5-6).

Expectations, fixed in writing before the first run (report, "Round-6 re-check", C/D/E/G):
a produced output is seen bit-identically (types at every level, dict key order, float bits,
private state) by a fresh consumer (thread and process), a cache-hit consumer, a consumer in
a restarted process and ``result()``, or the node fails loudly at the boundary and nothing
is stored. Every store read is bound to the key asked for. All checks are exact.
A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r6_out_nodes as O
import pytest

import aeroforge.graph.engine as engine_mod
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, MemoryStore, NodeSpec
from aeroforge.graph.engine import OutputRoundTripError
from aeroforge.project import CorruptResultError, ResultStore

HERE = Path(__file__).parent

RESTART = r"""
import json, sys
from pathlib import Path
import _verify_model_r6_out_nodes as O
from aeroforge.graph import Engine
from aeroforge.graph.engine import restore_outputs
from aeroforge.project import ResultStore
name, store = sys.argv[1:3]
eng = Engine(O.graph(name, 2), ResultStore(Path(store)), model_loader=None)
r = eng.run({})
rec = eng.result({}, "up")
served = restore_outputs(O.VARIANTS[name], rec.outputs)
print(json.dumps({"up": r.outcomes["up"], "c": r.outcomes["c"], "consumer": r.records["c"].outputs,
                  "result": {"sig": O.sig(served), "total": O.total(served)}}))
"""


def _restart(name: str, store: Path, env_extra: dict[str, str] | None = None) -> dict[str, Any]:
    env = {**os.environ, **(env_extra or {})}
    env["PYTHONPATH"] = os.pathsep.join([str(HERE), env.get("PYTHONPATH", "")])
    r = subprocess.run(
        [sys.executable, "-c", RESTART, name, str(store)],
        capture_output=True,
        text=True,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def _paths(name: str, root: Path) -> dict[str, Any]:
    """What each path saw, as (signature, left-to-right total)."""
    model = O.VARIANTS[name]
    expected = {"sig": O.sig(O._make(name)), "total": O.total(O._make(name))}
    st = ResultStore(root / "results")
    r1 = Engine(O.graph(name, 0), st, model_loader=None).run({})
    if r1.outcomes["up"] != "executed":
        err = r1.records["up"].error
        return {"boundary_error": err.type if err else r1.outcomes["up"]}
    rp = Engine(O.graph(name, 10, proc=True), MemoryStore(), model_loader=None).run({})
    e2 = Engine(O.graph(name, 1), st, model_loader=None)
    r2 = e2.run({})
    assert (r2.outcomes["up"], r2.outcomes["c"]) == ("cached", "executed")
    served = engine_mod.restore_outputs(model, e2.result({}, "up").outputs)
    rs = _restart(name, root / "results")
    assert (rs["up"], rs["c"]) == ("cached", "executed")
    return {
        "expected": expected,
        "fresh consumer": r1.records["c"].outputs,
        "fresh process consumer": rp.records["c"].outputs,
        "cache-hit consumer": r2.records["c"].outputs,
        "restart consumer": rs["consumer"],
        "result() here": {"sig": O.sig(served), "total": O.total(served)},
        "result() after restart": rs["result"],
    }


def _diffs(got: dict[str, Any]) -> dict[str, Any]:
    exp = got["expected"]
    return {k: v for k, v in got.items() if k != "expected" and v != exp}


# =========================================================================================
# C: R5-3a dict order (and G: R5-6 models) on every path
# =========================================================================================
@pytest.mark.parametrize("name", list(O.VARIANTS))
def test_c_g_outputs_are_bit_identical_on_every_path(name, tmp_path):
    got = _paths(name, tmp_path)
    assert "boundary_error" not in got, got
    assert _diffs(got) == {}


def test_c_order_sensitive_total_is_the_produced_one():
    """Control: the order-sensitive sum really depends on order (1.0 produced, 0.0 sorted)."""
    big = O.BIG
    assert O.total(big) == 1.0
    assert O.total(dict(sorted(big.items()))) == 0.0


def test_c_dict_subclass_output_field_cannot_be_declared():
    """A ``dict`` subclass field needs ``arbitrary_types_allowed``; such a model has no JSON
    Schema, so a node cannot even declare it as ``produces`` (loud, at class creation)."""
    with pytest.raises(Exception, match="JsonSchema"):

        class N(AnalysisNode):
            type_id, version, produces = "r6o.dictsub", "1", O.DictSub

            def run(self, ctx):
                return O.DictSub(d=O.MyDict(O.BIG))


# --- integrity of the exact text --------------------------------------------------------
def _stored(tmp_path: Path, name: str) -> tuple[Engine, Path]:
    root = tmp_path / "results"
    eng = Engine(O.graph(name, 0), ResultStore(root), model_loader=None)
    key = eng.run({}).records["up"].key
    return eng, root / key[:2] / f"{key}.json"


def _rewrite(p: Path, edit: Any) -> None:
    env = json.loads(p.read_text())
    edit(env["record"]["outputs"])
    p.write_text(json.dumps(env, separators=(",", ":")))  # content_sha256 left unchanged


def _reorder(o: dict[str, Any]) -> None:
    o["d"]["q"] = dict(sorted(o["d"]["q"].items()))


def _nan(o: dict[str, Any]) -> None:
    o["d"]["q"]["a"] = float("nan")


@pytest.mark.parametrize(
    ("name", "edit"),
    [
        ("nested", _reorder),
        ("negzero", lambda o: o.__setitem__("x", 0.0)),
        ("negzero", lambda o: o["m"].__setitem__("a", -0.0)),
    ],
    ids=["nested key order", "-0.0 to 0.0", "0.0 to -0.0"],
)
def test_c_order_or_sign_edits_without_rehash_are_detected(name, edit, tmp_path):
    eng, p = _stored(tmp_path, name)
    _rewrite(p, edit)
    with pytest.raises(CorruptResultError):
        eng.run({})


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-6: NaN token not Corrupt")
def test_c_non_finite_token_without_rehash_raises_corrupt_result_error(tmp_path):
    eng, p = _stored(tmp_path, "nested")
    _rewrite(p, _nan)
    try:
        eng.run({})
    except CorruptResultError:
        return
    except Exception as e:
        raise AssertionError(f"raised {type(e).__name__}: {e}") from e
    raise AssertionError("served")


def test_c_hash_covers_the_parsed_exact_form_not_the_bytes_observation(tmp_path):
    """O-R6-c: whitespace added to the stored file changes no value and is accepted; the
    hash is over ``exact_json`` of the parsed record (key order and float bits included)."""
    eng, p = _stored(tmp_path, "nested")
    p.write_text(p.read_text().replace(",", ", "))
    r = eng.run({})
    assert r.outcomes["up"] == "cached"


# =========================================================================================
# D: R5-4 key binding on every path
# =========================================================================================
class _Boom(AnalysisNode):
    type_id, version, produces, reads = "r6o.boom", "1", O.Sig, ("/value",)

    def run(self, ctx):
        raise ValueError(f"boom {ctx.read('/value')}")


class _Reads(AnalysisNode):
    type_id, version, produces, reads = "r6o.reads", "1", O.Sig, ("/value",)

    def run(self, ctx):
        return O.Sig(sig="x", total=ctx.read("/value"))


def _swap(root: Path, sub: str, ka: str, kb: str) -> None:
    pa = root / sub / f"{ka}.json" if sub else root / ka[:2] / f"{ka}.json"
    pb = root / sub / f"{kb}.json" if sub else root / kb[:2] / f"{kb}.json"
    pb.parent.mkdir(parents=True, exist_ok=True)
    pb.write_text(pa.read_text().replace(f'"key":"{ka}"', f'"key":"{kb}"', 1))


def test_d_moved_success_record_rejected_by_run_result_and_status(tmp_path):
    root = tmp_path / "results"
    g = AnalysisGraph([NodeSpec("r", _Reads)])
    eng = Engine(g, ResultStore(root), model_loader=None)
    ka = eng.run({"value": 1.0}).records["r"].key
    kb = eng.compute_inputs({"value": 2.0})[0]["r"].key
    _swap(root, "", ka, kb)
    eng = Engine(g, ResultStore(root), model_loader=None)
    for call in (
        lambda: eng.run({"value": 2.0}),
        lambda: eng.result({"value": 2.0}, "r"),
        lambda: eng.status({"value": 2.0}),
        lambda: ResultStore(root).get(kb),
    ):
        with pytest.raises(CorruptResultError):
            call()


def test_d_moved_failure_record_is_rejected(tmp_path):
    root = tmp_path / "results"
    g = AnalysisGraph([NodeSpec("b", _Boom)])
    eng = Engine(g, ResultStore(root), model_loader=None)
    ka = eng.run({"value": 1.0}).records["b"].key
    kb = eng.run({"value": 2.0}).records["b"].key
    _swap(root, "failures", ka, kb)
    with pytest.raises(CorruptResultError):
        ResultStore(root).get_failure(kb)


# =========================================================================================
# E: R5-3b -0.0 (in the variants above) and time zones refused loudly, nothing stored
# =========================================================================================
@pytest.mark.parametrize("which", ["zoneinfo", "utc", "fixed"])
@pytest.mark.parametrize("executor", ["thread", "process"])
def test_e_zoned_datetimes_fail_loudly_and_store_nothing(which, executor, tmp_path):
    root = tmp_path / "results"
    node = O.TZ_PRODUCERS[(which, executor)]
    eng = Engine(AnalysisGraph([NodeSpec("t", node)]), ResultStore(root), model_loader=None)
    r = eng.run({})
    rec = r.records["t"]
    assert r.outcomes["t"] == "failed"
    assert rec.error is not None and rec.error.type == OutputRoundTripError.__name__
    ok_files = [p for p in root.glob("??/*.json")]
    assert ok_files == []
    assert ResultStore(root).get(rec.key) is None
    assert ResultStore(root).get_failure(rec.key) is not None
    assert eng.status({})["t"].state == "failed"
    assert eng.result({}, "t") is None


# =========================================================================================
# G: R5-6 validators once; model_post_init counts (documented: once per instance built)
# =========================================================================================
def test_g_validators_run_once_and_post_init_rederives_private_state(tmp_path, monkeypatch):
    count = tmp_path / "count.txt"
    monkeypatch.setenv("R6_POSTINIT", str(count))

    def lines() -> list[str]:
        return count.read_text().splitlines() if count.exists() else []

    st = ResultStore(tmp_path / "results")
    Engine(O.graph("privdep", 0), st, model_loader=None).run({})
    after_fresh = lines()
    e2 = Engine(O.graph("privdep", 1), st, model_loader=None)
    assert e2.run({}).outcomes["up"] == "cached"
    after_hit = lines()
    e2.result({}, "up")
    after_result = lines()
    rs = _restart("privdep", tmp_path / "results", {"R6_POSTINIT": str(count)})
    assert rs["up"] == "cached"
    after_restart = lines()
    counts = {
        "fresh": (after_fresh.count("validator"), after_fresh.count("PrivDep")),
        "hit": (after_hit.count("validator"), after_hit.count("PrivDep")),
        "result": (after_result.count("validator"), after_result.count("PrivDep")),
        "restart": (after_restart.count("validator"), after_restart.count("PrivDep")),
    }
    # validators: exactly once in total (the producing run); model_post_init: once per
    # instance built (recorded in the report)
    assert [v for v, _ in counts.values()] == [1, 1, 1, 1], counts
    assert all(
        p2 > p1
        for (_, p1), (_, p2) in zip(list(counts.values()), list(counts.values())[1:], strict=False)
    ), counts
    print(counts)
