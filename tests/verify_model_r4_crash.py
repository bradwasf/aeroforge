"""Round-4 re-check: crash consistency of the project store at every write step (D-019).

Expectations, fixed in writing before the first run (also in the report, "Round-4 re-check"):

C1  Recovery adopts nothing outside the crash window: after a crash and a reopen, the log is
    the pre-operation log, then a prefix of the lines the interrupted operation was writing
    (identical bytes: the clock is fixed and the project id is the same), plus
    ``log_recovered`` records, and nothing else.
C2  No effect without its event: every revision file has its ``revision_created``;
    ``project.json`` ``head`` is the pre-operation head or the target of a ``head_moved``
    the operation logged; no approval is reported without its ``revision_approved``, and an
    approval file never makes ``status()`` raise after a crash.
C3  No unrecorded repair: no complete line present after the crash is removed or changed;
    a torn tail is either completed into the next line or recorded by a ``log_recovered``
    event (``torn_sha256``/``torn_bytes`` of exactly those bytes). For reseal, the archive
    named in the final ``log_resealed`` holds exactly the damaged log.
C4  After an ordinary write or a recovery the project opens, verifies and is writable with no
    human step; after a crash inside ``reseal-log`` one more ``reseal-log`` completes it and
    keeps exactly the prefix the uninterrupted reseal keeps.

Crash points: see ``_verify_model_r4_crash`` (system-call level, temporary-file leftovers,
1-byte / mid-UTF-8 / half / no-newline appends). A second crash during the recovery of each
crash state (``test_crash_during_recovery_of_a_crash``) is checked with the same oracle.

A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r4_crash as H
import pytest

from aeroforge.project.store import LogIntegrityError

HERE = Path(__file__).parent
ORDINARY = [op for op in H.OPS if op not in H.RESEAL_OPS and op != "create"]


def _prepared(op: str, base: Path) -> tuple[Path, dict[str, Any]]:
    """The operation's precondition, built once per test; every run works on a copy, so all
    runs share one project id and their log lines are byte-identical up to the crash."""
    root = base / f"pre-{op}"
    if not root.exists():
        ctx = H.OPS[op][0](root)
        (base / f"pre-{op}.ctx.json").write_text(json.dumps(ctx))
    return root, json.loads((base / f"pre-{op}.ctx.json").read_text())


def _copy(op: str, base: Path, tag: str) -> tuple[Path, dict[str, Any]]:
    src, ctx = _prepared(op, base)
    dst = base / tag
    H.copy_tree(src, dst)
    return dst, ctx


def _intended(op: str, base: Path) -> tuple[bytes, list[dict[str, Any]], str | None]:
    """(pre-operation log bytes, events the uninterrupted operation appends, pre head)."""
    root, ctx = _copy(op, base, f"intended-{op}")
    pre = H.read_log(root)
    pre_head = H.Project(root).head if (root / "project.json").exists() else None
    H.OPS[op][1](root, ctx)
    new = H.entries(H.read_log(root))[len(H.complete_lines(pre)) :]
    return pre, new, pre_head


def _nonrec(evs: list[dict[str, Any]], strip: bool = False) -> list[dict[str, Any]]:
    drop = ("project", "prev") if strip else ()
    return [
        {k: v for k, v in e.items() if k not in drop}
        for e in evs
        if e.get("event") != "log_recovered"
    ]


def _check_ordinary(
    root: Path,
    pre: bytes,
    intended: list[dict[str, Any]],
    crash_states: list[bytes],
    pre_head: str | None,
    strip: bool = False,
) -> list[str]:
    """C1-C4 for a crash state at ``root``; returns the violated expectations."""
    bad: list[str] = []
    try:
        p = H.Project.open(root, clock=H.clock)
        evs = list(p.events())
    except LogIntegrityError as e:
        return [f"C4 open/verify: {str(e)[:90]}"]
    final = H.read_log(root)
    pre_lines, fin_lines = H.complete_lines(pre), H.complete_lines(final)
    if fin_lines[: len(pre_lines)] != pre_lines:
        bad.append("C3 a pre-operation line was removed or changed")
    new = evs[len(pre_lines) :]
    got = _nonrec(new, strip)
    want = _nonrec(intended, strip)
    if got != want[: len(got)]:
        bad.append(
            f"C1 adopted {[e.get('event') for e in got]} not a prefix of {[e['event'] for e in want]}"
        )
    recs = [e for e in new if e.get("event") == "log_recovered"]
    for data in [pre, *crash_states]:
        lines, t = H.complete_lines(data), H.tail(data)
        if fin_lines[: len(lines)] != lines and data is not pre:
            bad.append("C3 a complete line of a crash state was removed or changed")
        if (
            t
            and t not in fin_lines
            and not any(
                r.get("torn_sha256") == H.sha256(t) and r.get("torn_bytes") == len(t) for r in recs
            )
        ):
            bad.append(f"C3 torn tail of {len(t)} bytes removed without a record")
    # C2
    created = {e.get("revision") for e in evs if e.get("event") == "revision_created"}
    files = {
        x.stem for x in (root / "revisions").glob("*.json") if H.store_mod._REV_ID.match(x.stem)
    }
    if files - created:
        bad.append("C2 revision file without revision_created")
    head = p.head
    moved = [e for e in new if e.get("event") == "head_moved"]
    if head != pre_head and head not in {e.get("revision") for e in moved}:
        bad.append("C2 project.json head moved without head_moved")
    approved = {e.get("revision") for e in evs if e.get("event") == "revision_approved"}
    for rid in files:
        try:
            st = p.status(rid)
        except Exception as e:
            bad.append(f"C2 status({rid[:8]}) raised {type(e).__name__}")
            continue
        if st == "approved" and rid not in approved:
            bad.append("C2 approved without revision_approved")
    for f in (root / "approvals").glob("*.json"):
        if f.stem not in approved:
            bad.append("C2 approval file without revision_approved")
    # C4: writable, and a fresh open verifies
    try:
        p.log_event("after_crash")
        H.Project.open(root, clock=H.clock).verify_log()
    except Exception as e:
        bad.append(f"C4 not writable: {type(e).__name__}")
    return bad


def _run_crash(op: str, base: Path, step: int, mode: str, tag: str) -> tuple[Path, dict[str, Any]]:
    root, ctx = _copy(op, base, tag)
    inj = H.Injector(step, mode)
    inj.install()
    try:
        H.OPS[op][1](root, ctx)
    except H.Crash:
        pass
    finally:
        inj.uninstall()
    return root, ctx


def _ordinary_violations(op: str, base: Path) -> dict[str, list[str]]:
    pre, intended, pre_head = _intended(op, base)
    out: dict[str, list[str]] = {}
    for step, mode in H.crash_points(op, base):
        root, _ = _run_crash(op, base, step, mode, f"{op}-{step}-{mode}")
        bad = _check_ordinary(root, pre, intended, [H.read_log(root)], pre_head)
        if bad:
            out[f"{step}:{mode}"] = bad
    return out


@pytest.mark.parametrize("op", ORDINARY)
def test_crash_at_every_system_call_step(op, tmp_path):
    assert _ordinary_violations(op, tmp_path) == {}


def test_crash_points_cover_every_write(tmp_path):
    """The harness really interposes on every write: the traced primitive calls of each
    operation match the documented protocol (announce, append, move for each event)."""
    calls = H.trace("commit_approve", tmp_path)
    files = [f for _, f, _ in calls]
    assert files == [
        "log.head",
        "log.jsonl",
        "log.head",  # revision_created
        files[3],  # revisions/<id>.json (write_once)
        "log.head",
        "log.jsonl",
        "log.head",
        "project.json",  # head_moved, effect
        "log.head",
        "log.jsonl",
        "log.head",
        files[11],  # revision_approved, approval copy
    ]
    assert files[3].endswith(".json") and files[11] == files[3]
    n = sum(len(H.modes_for(p, line)) for p, _, line in calls)
    assert n == len(H.crash_points("commit_approve", tmp_path))


def _create_violations(base: Path) -> dict[str, list[str]]:
    _, intended, _ = _intended("create", base)
    out: dict[str, list[str]] = {}
    for step, mode in H.crash_points("create", base):
        root, _ = _run_crash("create", base, step, mode, f"create-{step}-{mode}")
        if not (root / "project.json").exists():
            if (root / "log.jsonl").exists():
                out[f"{step}:{mode}"] = ["C2 log without project.json"]
            else:
                H.Project.create(root, "x", clock=H.clock)  # C4: can simply be re-created
            continue
        bad = _check_ordinary(root, b"", intended, [H.read_log(root)], None, strip=True)
        first = H.entries(H.read_log(root))[:1]
        if not first or first[0].get("event") != "project_created":
            bad.append("C2 project.json exists without a project_created event")
        if bad:
            out[f"{step}:{mode}"] = bad
    return out


def test_create_crash_states_pinned(tmp_path):
    """Pins the current behaviour of a crash inside ``Project.create``: ``project.json`` is
    written before the log, so a crash between them leaves a project without its
    ``project_created`` event (an effect without its event); it opens, verifies and is
    writable, and its first event is then whatever is logged next. See R4-6."""
    got = _create_violations(tmp_path)
    assert got and all(
        v == ["C2 project.json exists without a project_created event"] for v in got.values()
    )
    # exactly the crash points after the project.json rename (step 0) and before the
    # project_created line is complete (step 2; "nonl" is completed by recovery). The
    # torn cases (2:b1, 2:half) also start the log with a log_recovered record.
    assert sorted(got) == ["0:after", "1:after", "1:before", "1:tmp", "2:b1", "2:before", "2:half"]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-6: Project.create writes project.json before its "
    "project_created event; a crash in between leaves the effect without the event",
)
def test_create_is_write_ahead(tmp_path):
    assert _create_violations(tmp_path) == {}


# --- reseal ------------------------------------------------------------------------------
def _reseal_violations(op: str, base: Path) -> dict[str, list[str]]:
    pre, _, _ = _intended(op, base)
    kept_root = base / f"intended-{op}"
    kept = H.complete_lines(H.read_log(kept_root))[:-1]
    out: dict[str, list[str]] = {}
    for step, mode in H.crash_points(op, base):
        root, _ = _run_crash(op, base, step, mode, f"{op}-{step}-{mode}")
        bad: list[str] = []
        p = H.Project.open(root, clock=H.clock)
        try:
            p.verify_log()
            done = True
        except LogIntegrityError:
            done = False
        if not done:
            try:
                p.reseal_log(H.cap())
                p.verify_log()
            except Exception as e:
                out[f"{step}:{mode}"] = [f"C4 second reseal failed: {type(e).__name__}: {e}"[:120]]
                continue
        lines = H.complete_lines(H.read_log(root))
        if lines[:-1] != kept:
            bad.append(f"C1 kept {len(lines) - 1} lines, uninterrupted reseal keeps {len(kept)}")
        ev = json.loads(lines[-1])
        if ev.get("event") != "log_resealed":
            bad.append("C3 last event is not log_resealed")
        else:
            arc = root / ev["archived_log"]
            if (
                not arc.exists()
                or arc.read_bytes() != pre
                or H.sha256(arc.read_bytes()) != ev["archived_sha256"]
            ):
                bad.append("C3 archive does not hold the damaged log")
        try:
            p.log_event("after_reseal")
            H.Project.open(root).verify_log()
        except Exception as e:
            bad.append(f"C4 not writable after reseal: {type(e).__name__}")
        if bad:
            out[f"{step}:{mode}"] = bad
    return out


@pytest.mark.parametrize("op", H.RESEAL_OPS)
def test_crash_at_every_step_of_reseal(op, tmp_path):
    assert _reseal_violations(op, tmp_path) == {}


# --- a crash during the recovery of a crash ----------------------------------------------
NESTED = ["commit_approve", "approve", "log_event", "recover_torn", "recover_unterminated"]


@pytest.mark.parametrize("op", NESTED)
def test_crash_during_recovery_of_a_crash(op, tmp_path):
    pre, intended, pre_head = _intended(op, tmp_path)
    bad: dict[str, list[str]] = {}
    n_states = 0
    for step, mode in H.crash_points(op, tmp_path):
        first, _ = _run_crash(op, tmp_path, step, mode, f"{op}-{step}-{mode}")
        s1 = H.read_log(first)
        # recovery calls this crash state needs
        probe = tmp_path / f"probe-{op}-{step}-{mode}"
        H.copy_tree(first, probe)
        inj = H.Injector(None, None)
        inj.install()
        try:
            H.proj(probe).recover_log()
        finally:
            inj.uninstall()
        for j, (prim, _, line) in enumerate(inj.calls):
            for m2 in H.modes_for(prim, line):
                root = tmp_path / f"n-{op}-{step}-{mode}-{j}-{m2}"
                H.copy_tree(first, root)
                inj2 = H.Injector(j, m2)
                inj2.install()
                try:
                    H.proj(root).recover_log()
                except H.Crash:
                    pass
                finally:
                    inj2.uninstall()
                n_states += 1
                v = _check_ordinary(root, pre, intended, [s1, H.read_log(root)], pre_head)
                if v:
                    bad[f"{step}:{mode}/{j}:{m2}"] = v
    assert n_states > 0
    assert bad == {}


# --- a real process death ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("op", "step", "mode"),
    [
        ("commit_approve", 0, "tmp"),
        ("commit_approve", 1, "utf8"),
        ("commit_approve", 3, "tmp"),
        ("approve", 1, "half"),
        ("recover_torn", 1, "tmp"),
        ("recover_unterminated", 0, "tmp"),
    ],
)
def test_os_exit_matches_the_in_process_crash(op, step, mode, tmp_path):
    """The same crash point with a real ``os._exit`` leaves the same files (temporary files
    included) as the in-process simulation, so the in-process results stand for real deaths.
    (Reseal is not compared: its archive name, and so its line, carries the wall-clock time.)"""
    prim, _, line = H.trace(op, tmp_path)[step]
    assert mode in H.modes_for(prim, line)
    a, ctx = _run_crash(op, tmp_path, step, mode, "inproc")
    (tmp_path / "child").mkdir()
    b, _ = _copy(op, tmp_path, "child/p")
    (b.parent / "ctx.json").write_text(json.dumps(ctx))
    code = "import _verify_model_r4_crash as H; H.child_main()"
    r = subprocess.run(
        [sys.executable, "-c", code, str(b), op, str(step), mode],
        cwd=HERE,
        env={**os.environ, "PYTHONPATH": str(HERE)},
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr

    def snapshot(root: Path) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in sorted(root.rglob("*")):
            if f.is_file() and f.name != ".lock" and "broken-" not in f.name:
                rel = str(f.relative_to(root))
                key = (
                    rel.split(".tmp")[0].rsplit(".", 1)[0] + ".tmp" if rel.endswith(".tmp") else rel
                )
                out[key] = f.read_bytes() if not rel.endswith(".tmp") else len(f.read_bytes())
        return out

    sa, sb = snapshot(a), snapshot(b)
    # timestamps differ only in reseal archive names (excluded above); revision ids and
    # log lines are identical because the clock is fixed
    assert sa == sb


def test_oracle_detects_planted_violations(tmp_path):
    """The oracle is not vacuous: violations planted by hand in a crash state are reported."""
    pre, intended, pre_head = _intended("commit", tmp_path)
    # a torn append (step 1, half), whose tail is then removed by hand without a record
    root, _ = _run_crash("commit", tmp_path, 1, "half", "planted-torn")
    s1 = H.read_log(root)
    (root / "log.jsonl").write_bytes(s1[: s1.rfind(b"\n") + 1])
    assert any(
        v.startswith("C3 torn tail") for v in _check_ordinary(root, pre, intended, [s1], pre_head)
    )
    # an effect without its event: project.json head moved by hand to a logged revision
    root, ctx = _run_crash("set_head", tmp_path, 0, "before", "planted-head")
    doc = json.loads((root / "project.json").read_text())
    doc["head"] = ctx["r0"]
    (root / "project.json").write_text(json.dumps(doc))
    pre2, int2, head2 = _intended("set_head", tmp_path)
    assert "C2 project.json head moved without head_moved" in _check_ordinary(
        root, pre2, int2, [H.read_log(root)], head2
    )
