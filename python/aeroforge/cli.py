"""``aeroforge`` command line: project init, status, run, report, diff, export,
approve, settings, ui.

The CLI is a human-facing client: it acts in-process as a verified session for the OS user
running it (no HTTP, so it needs no API token). ``aeroforge ui`` reads the running server's
token file to open the web IDE.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, NoReturn

from aeroforge.portable.console import is_terminal
from aeroforge.textsafe import printable

__all__ = ["main"]


def _say(*args: Any, file: Any = None, sep: str = " ", flush: bool = False,
         multiline: bool = False) -> None:
    """``print`` for terminal output that may carry project text (names, paths, values,
    error messages): control characters are escaped (``aeroforge.textsafe``), newlines
    too, so a field cannot forge a second row. ``multiline`` keeps newlines, only for
    ``json.dumps`` output, whose strings already escape theirs."""
    print(printable(sep.join(str(a) for a in args), newlines=multiline), file=file, flush=flush)


def _print(obj: Any, as_json: bool) -> None:
    if as_json:
        _say(json.dumps(obj, indent=2, sort_keys=True, default=str), multiline=True)


def _fmt_q(q: dict[str, Any]) -> str:
    v = q["value"]
    val = f"array[{len(v)}]" if isinstance(v, list) else f"{v:.6g}"
    unc = q.get("total_uncertainty")
    pm = f" ± {unc:.3g}" if unc is not None else " ± unquantified"
    return f"{val}{pm} {q['unit']}  [{q['provenance']}, {q['validity']}]"


_SUFFIX = {"": 1, "B": 1, "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4}


def _bytes(text: str) -> int | None:
    """Parse ``8GiB``, ``512 MiB``, ``1024`` or ``none``; exit 2 with a message otherwise."""
    t = text.strip().upper().replace(" ", "")
    if t in ("NONE", "NULL", ""):
        return None
    num = t.rstrip("KMGTIB")
    unit = t[len(num):]
    if unit not in _SUFFIX:
        _usage(f"unknown size unit {unit!r} in --memory-budget (use B, KiB, MiB, GiB, TiB)")
    try:
        value = float(num)
    except ValueError:
        _usage(f"invalid --memory-budget {text!r} (examples: 8GiB, 512MiB, none)")
    if not math.isfinite(value) or value < 0:
        _usage(f"invalid --memory-budget {text!r}: must be a finite, non-negative size")
    return int(value * _SUFFIX[unit])


_DURATION = {"S": 1.0, "SEC": 1.0, "MIN": 60.0, "H": 3600.0}


_TRUE = ("true", "yes", "on", "1")
_FALSE = ("false", "no", "off", "0")


def _setting_value(f: Any, text: str | None) -> Any:
    """Parse a ``settings set`` VALUE for field ``f`` by the setting's registry type (see
    ``aeroforge settings --help``): a text setting keeps the text as typed (``123`` stays the
    string "123"); numbers, sizes, durations, switches and lists are parsed as such; ``none``
    clears a setting that may be empty. The API key is never taken from the command line."""
    if f.type == "secret":
        if text not in (None, "-"):
            if text.strip().lower() in ("none", "null"):
                return None
            _usage(f"settings set {f.key}: the key is not accepted on the command line, where "
                   "it would stay in your shell history and be visible in the process list. "
                   f"Run 'aeroforge settings set {f.key} -' and type it at the prompt, or pipe "
                   "it on standard input")
        if is_terminal(sys.stdin):  # not a NUL device on Windows
            import getpass

            return getpass.getpass(f"{f.label}: ") or None
        return sys.stdin.readline().strip() or None
    if text is None:
        _usage(f"settings set {f.key}: give a value")
    t = text.strip()
    if f.nullable and t.lower() in ("none", "null"):
        return None

    def bad(example: str) -> NoReturn:
        _usage(f"settings set {f.key}: {text!r} is not {example}")

    if f.type in ("string", "path"):
        return text
    if f.type == "enum":
        return t
    if f.type == "bool":
        if t.lower() in _TRUE:
            return True
        if t.lower() in _FALSE:
            return False
        bad("true or false")
    if f.type in ("int", "bytes"):
        if t.lstrip("-").isdigit():
            return int(t)
        if f.type == "bytes":
            return _bytes(t)
        bad("a whole number")
    if f.type in ("float", "duration"):
        up = t.upper().replace(" ", "")
        mult = 1.0
        if f.type == "duration":
            for suf, m in sorted(_DURATION.items(), key=lambda kv: -len(kv[0])):
                if up.endswith(suf):
                    up, mult = up[: -len(suf)], m
                    break
        if up.lstrip("-").isdigit() and mult == 1.0:
            return int(up)
        try:
            v = float(up) * mult
        except ValueError:
            bad("a number" + (" of seconds (for example 90, 10min or 2h)"
                              if f.type == "duration" else ""))
        return int(v) if v.is_integer() and math.isfinite(v) and abs(v) < 2**53 else v
    if f.type in ("path_list", "string_list", "project_list"):
        if t.startswith("["):
            try:
                v = json.loads(t)
            except ValueError:
                bad('a JSON list such as ["a", "b"]')
            if not isinstance(v, list):
                bad('a JSON list such as ["a", "b"]')
            return v
        return [] if t == "" else [text]
    if f.type == "unit_map":
        try:
            v = json.loads(t)
        except ValueError:
            bad('a JSON object such as {"length": "ft"}')
        return v
    return text  # pragma: no cover - every registry type is handled above


def _settings_command(svc: Any, me: Any, a: argparse.Namespace) -> int:
    from aeroforge.service.settings_manager import ConfirmationRequiredError
    from aeroforge.service.settings_schema import field_by_key

    if a.action == "get":
        out = svc.get_settings()
        values = out["values"]
        if a.key:
            if a.key not in values:
                _usage(f"unknown setting {a.key!r}")
            _say(json.dumps(values[a.key], sort_keys=True), multiline=True)
            return 0
        if a.json:
            _print(out, True)
            return 0
        for k, v in values.items():
            _say(f"{k} = {json.dumps(v, sort_keys=True)}")
        for e in out["errors"]:
            _say(f"problem in {e['section']}: {e['message']} ({e['effect']})", file=sys.stderr)
        return 0
    if not a.key:
        _usage(f"settings {a.action}: give a setting key")
    f = field_by_key(a.key)
    sections = ("execution", "agent", "assistant", "imports", "ui")
    if a.action == "repair" and a.key not in sections:
        _usage(f"settings repair takes a section: {', '.join(sections)}")
    if f is None and not (a.action in ("reset", "repair") and a.key in sections):
        _usage(f"unknown setting {a.key!r}")
    changes: dict[str, Any] = {}
    reset: list[str] = []
    repair: list[str] = []
    if a.action == "repair":
        if a.value:
            _usage("settings repair takes one section")
        repair = [a.key]
    elif a.action == "reset":
        if a.value:
            _usage("settings reset takes one key or section")
        reset = [a.key]
        if f is not None and f.type == "secret":
            changes, reset = {a.key: None}, []
    else:
        # KEY VALUE [KEY VALUE ...]: one write, validated together (a custom endpoint's URL
        # and model need each other); a lone last key is allowed for the API key (prompted)
        tokens = [a.key, *a.value]
        pairs = [(tokens[i], tokens[i + 1] if i + 1 < len(tokens) else None)
                 for i in range(0, len(tokens), 2)]
        changes, reset = {}, []
        for key, text in pairs:
            fk = field_by_key(key)
            if fk is None:
                _usage(f"unknown setting {key!r}")
            if key in changes:
                _usage(f"settings set: {key} is given twice")
            changes[key] = _setting_value(fk, text)
    try:
        out = svc.apply_settings(changes, by=me, reset=reset, repair=repair,
                                 confirm_loosen=a.yes)
    except ConfirmationRequiredError as e:
        for x in (e.details or {}).get("fields", []):
            _say(f"{x['label']}: {json.dumps(x['old'])} -> {json.dumps(x['new'])}. "
                 f"{x['consequence']}", file=sys.stderr)
        if not is_terminal(sys.stdin):  # stdin from NUL on Windows is no terminal either
            _say("aeroforge: confirmation_required: this raises an AI agent limit; run again "
                 "with --yes to confirm", file=sys.stderr)
            return 2
        if input("Raise this limit? [y/N] ").strip().lower() not in ("y", "yes"):
            _say("not changed", file=sys.stderr)
            return 1
        out = svc.apply_settings(changes, by=me, reset=reset, repair=repair,
                                 confirm_loosen=True)
    if a.json:
        _print(out, True)
    elif a.action == "set":
        for key in changes:
            _say(f"{key} = {json.dumps(out['values'][key], sort_keys=True)}")
    elif a.action == "repair":
        gone = (out.get("repaired") or {}).get(a.key)
        _say(f"{a.key}: removed {', '.join(gone)}" if gone else f"{a.key}: nothing to repair")
    elif f is not None:
        _say(f"{a.key} = {json.dumps(out['values'][a.key], sort_keys=True)}")
    else:
        _say(f"{a.key}: reset to the defaults")
    return 0


def _usage(message: str) -> NoReturn:
    _say(f"aeroforge: error: {message}", file=sys.stderr)
    raise SystemExit(2)


def _other_ports_hint(port: int, state_dir: Path | None) -> str:
    """Where to look when no service answers on ``port``: the ports of other servers that left
    a token in the same state folder, and how to name one. The desktop app may run its service
    on another port than 47610 (it falls back to a free one) and shows it in Settings → About."""
    from aeroforge.server.security import token_file

    folder = token_file(port, state_dir).parent
    others = sorted({int(n) for f in folder.glob("api-token-*")
                     if (n := f.name.removeprefix("api-token-")).isdigit() and int(n) != port})
    found = (f" A server token exists for port{'s' if len(others) > 1 else ''} "
             f"{', '.join(map(str, others))}: try aeroforge ui --port {others[0]}."
             if others else "")
    return (f"{found} If the service runs on another port (the desktop app shows its port in "
            "Settings → About), pass --port PORT, and --state-dir DIR for its state folder.")


def _open_ui(port: int, state_dir: Path | None) -> int:
    """Open the web IDE signed in, without the token ever appearing in a URL or on a command
    line. Reads the running server's token file, mints a single-use launch code from it
    offline (``mint_launch_code``: an HMAC under a key derived from the token, so no network
    client is needed and the code does not reveal the token), and points the browser at an
    owner-only local redirect page holding the launch URL (other users can read process
    arguments). The UI exchanges the code for the token once; a copy is then worthless.

    The page targets the origin the server recorded (``ui-origin-<port>``). Without that file
    it refuses (exit 2) instead of guessing a default origin: a guess could hand the code to
    whatever process holds that port."""
    import os
    import webbrowser

    from aeroforge.server.security import (
        launch_origin_file,
        launch_url,
        mint_launch_code,
        read_launch_origin,
        read_token,
        token_file,
    )

    try:
        token = read_token(port, state_dir)
    except FileNotFoundError:
        _say(f"aeroforge: no server token for port {port} ({token_file(port, state_dir)}); "
             f"is aeroforge-server running?{_other_ports_hint(port, state_dir)}",
             file=sys.stderr)
        return 2
    except PermissionError as e:
        _say(f"aeroforge: {e}", file=sys.stderr)
        return 2
    origin = read_launch_origin(port, state_dir)
    if origin is None:
        _say(f"aeroforge: the server on port {port} has not recorded its web UI origin "
              f"({launch_origin_file(token_file(port, state_dir))} is missing or invalid), so "
              "no launch link was made. Restart aeroforge-server and run `aeroforge ui` again.",
              file=sys.stderr)
        return 2
    url = launch_url(origin, mint_launch_code(token))
    page = token_file(port, state_dir).with_name(f"open-ui-{port}.html")
    page.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(page, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("<!doctype html><meta charset=utf-8><meta name=referrer content=no-referrer>"
                 f"<script>location.replace({json.dumps(url)})</script>")
    if not webbrowser.open(page.as_uri()):
        _say(f"aeroforge: could not start a browser; open {page} yourself", file=sys.stderr)
        return 1
    _say(f"opened the web IDE ({origin}) via {page}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    from aeroforge.project.fsutil import ProjectWriteError
    from aeroforge.project.store import (
        ApprovalIntegrityError,
        LogIntegrityError,
        RevisionNotFoundError,
        RevisionUnreadableError,
    )
    from aeroforge.service import AeroForgeService, ServiceError
    from aeroforge.service.errors import from_store_error

    ap = argparse.ArgumentParser(prog="aeroforge", description="AeroForge engineering CLI")
    ap.add_argument("--home", help="AeroForge home (default: $AEROFORGE_HOME or <repo>/.aeroforge)")
    ap.add_argument("--json", action="store_true", help="print JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="create a project")
    p.add_argument("name")
    p.add_argument("--id", help="project id (default: slug of name)")
    initial = p.add_mutually_exclusive_group()
    initial.add_argument("--model", type=Path, help="aircraft JSON file for the initial revision")
    initial.add_argument("--example", choices=["navion", "navion-unassisted"],
                         help="bundled Navion model and graph, with or without NASA aileron yaw data")
    p.add_argument("--template", help="graph template name, or 'auto'")

    sub.add_parser("list", help="list projects")

    for name, hlp in (("status", "analysis graph status"), ("results", "fresh results"),
                      ("check", "constraint and requirement compliance")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("project")
        p.add_argument("--revision")

    p = sub.add_parser("run", help="bring analyses up to date")
    p.add_argument("project")
    p.add_argument("--revision")
    p.add_argument("--targets", nargs="+")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--override-budget", action="store_true",
                   help="keep graph limits above the execution defaults (limits stay "
                        "enforced; the memory budget is never lifted)")

    p = sub.add_parser(
        "settings", help="show or change settings (the same ones as the Settings screen)",
        description="aeroforge settings get [KEY] | set KEY VALUE [KEY VALUE ...] [--yes] | "
        "reset KEY | repair SECTION. Several pairs are written at once, all or nothing. Keys as "
        "in GET /api/settings, e.g. agent.max_cases_per_run. VALUE is read by the setting's "
        "type: text as typed, numbers, true/false, sizes with KiB/MiB/GiB, durations with "
        "s/min/h, lists as JSON ([\"/data\"]) or one item; none clears a setting that may be "
        "empty. The API key (assistant.custom.api_key) is never taken from the command line: "
        "give - and type it without echo, or pipe it on standard input. repair drops only the "
        "keys of a section that do not validate and keeps the others.")
    p.add_argument("action", nargs="?", choices=["get", "set", "reset", "repair"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="*",
                   help="the value; for set, more KEY VALUE pairs may follow and are written "
                   "together (e.g. assistant.custom.base_url URL assistant.custom.model NAME)")
    p.add_argument("--yes", action="store_true",
                   help="confirm raising an AI agent limit (otherwise asked on a terminal)")
    p.add_argument("--state-dir", type=Path, default=None,
                   help="state directory that holds a saved API key (default: "
                   "$AEROFORGE_STATE_DIR or the per-user platform directory); give the one "
                   "your server uses, shown in Settings, e.g. the desktop app's")
    p.add_argument("--max-workers", type=int)
    p.add_argument("--memory-budget", help="bytes, or with suffix KiB/MiB/GiB; 'none' clears")

    p = sub.add_parser("report", help="generate the engineering report")
    p.add_argument("project")
    p.add_argument("--revision")
    p.add_argument("--compare-to")

    p = sub.add_parser("diff", help="compare two revisions")
    p.add_argument("project")
    p.add_argument("a")
    p.add_argument("b")

    p = sub.add_parser("export", help="export model or results")
    p.add_argument("project")
    p.add_argument("what", choices=["model", "results"])
    p.add_argument("--revision")
    p.add_argument("--format", choices=["json", "csv", "parquet"], default="json")
    p.add_argument("-o", "--output", type=Path, help="output file (default: stdout / name)")

    p = sub.add_parser("approve", help="approve a revision (human only)")
    p.add_argument("project")
    p.add_argument("revision")
    p.add_argument("--note", default="")
    p.add_argument("--no-head", action="store_true", help="do not move the head to it")

    p = sub.add_parser("ui", help="open the web IDE signed in to the running aeroforge-server")
    p.add_argument("--port", type=int, default=47610, help="API port (default 47610)")
    p.add_argument("--state-dir", type=Path, default=None,
                   help="state directory of the server (default: $AEROFORGE_STATE_DIR or "
                   "the per-user platform directory)")

    from aeroforge.airfoil import cli as airfoil_cli
    from aeroforge.components import cli as components_cli
    from aeroforge.io.cli import add_import_parser

    add_import_parser(sub)  # aeroforge import (geometry files)
    airfoil_cli.register(sub)  # aeroforge airfoil import|formats
    # aeroforge components … (the same grammar as aeroforge-components): the consented install
    # path that aeroforge.optional's ComponentRequiredError offers, e.g. for the cad component
    components_cli.register(sub)

    a = ap.parse_args(argv)
    if a.cmd == "components":  # store-only: no service or home directory needed
        return components_cli.run(a)
    if a.cmd == "ui":
        return _open_ui(a.port, a.state_dir)
    if a.cmd == "import":  # takes a project directory (--project), not a service project id
        return int(a.func(a))
    if a.cmd == "airfoil":  # project-free: no service or home directory needed
        return airfoil_cli.dispatch(a)
    svc = AeroForgeService(a.home, state_dir=a.state_dir if a.cmd == "settings" else None)
    try:
        # inside the try: in an AI-agent process no human session can be minted, and the
        # refusal is reported like every other error (exit status 2)
        me = svc.local_session()
        if a.cmd == "init":
            model = json.loads(a.model.read_text(encoding="utf-8")) if a.model else None
            out = svc.create_project(a.name, project_id=a.id, model=model, template=a.template,
                                     example=a.example, by=me)
            _print(out, a.json) if a.json else _say(f"created {out['id']} at {svc.projects_dir / out['id']}")
        elif a.cmd == "list":
            out = svc.list_projects()
            if a.json:
                _print(out, True)
            for pr in [] if a.json else out:
                if "error" in pr:  # an unreadable project says so, with its reason
                    _say(f"{pr['id']:24} unreadable: {pr['error']}")
                    continue
                _say(f"{pr['id']:24} {pr.get('name', '')!s:30} head={str(pr.get('head'))[:12]} ({pr.get('head_status')})")
        elif a.cmd == "status":
            out = svc.graph_status(a.project, a.revision)
            if a.json:
                _print(out, True)
            else:
                for n in out["nodes"]:
                    why = "; ".join(r["kind"] + (":" + ",".join(r["paths"]) if r["paths"] else "") for r in n["reasons"])
                    _say(f"{n['node']:24} {n['state']:12} {n['detail'] or why}")
        elif a.cmd == "results":
            out = svc.get_results(a.project, a.revision)
            if a.json:
                _print(out, True)
            else:
                for r in out["results"]:
                    _say(f"{r['node']} ({r['node_type']}): {r['state']}")
                    for q in r["quantities"]:
                        _say(f"    {q['path']:30} {_fmt_q(q)}")
        elif a.cmd == "check":
            out = svc.check_constraints(a.project, a.revision)
            if a.json:
                _print(out, True)
            else:
                for r in out["requirements"]:
                    _say(f"{r['id']:16} {r['status']:14} {r.get('basis') or ''} {r['validity']}")
                for c in out["constraints"]:
                    _say(f"  {c['id']:14} {c['status']:14} {c.get('reason', '')}")
        elif a.cmd == "settings" and a.action is not None:
            return _settings_command(svc, me, a)
        elif a.cmd == "settings":
            changes: dict[str, Any] = {}
            if a.max_workers is not None:
                changes["max_workers"] = a.max_workers
            if a.memory_budget is not None:
                changes["memory_budget_bytes"] = _bytes(a.memory_budget)
            out = svc.update_settings(changes, by=me) if changes else svc.get_settings()
            if not a.json:  # the legacy short form: execution settings and hardware
                out = {k: out[k] for k in ("execution", "hardware")}
            _print(out, a.json) if a.json else _say(json.dumps(out, indent=2), multiline=True)
        elif a.cmd == "run":
            job = svc.run_analyses(
                a.project, a.revision, targets=a.targets, by=me, override_budget=a.override_budget
            )
            _say(f"run {job['id']} started (Ctrl-C cancels)", file=sys.stderr)
            try:
                job = svc.wait_run(job["id"], a.timeout)
            except KeyboardInterrupt:
                svc.cancel_run(job["id"])
                job = svc.wait_run(job["id"], 30)
            if job["state"] == "running":
                svc.cancel_run(job["id"])
                job = svc.wait_run(job["id"], 30)
            if a.json:
                _print(job, True)
            else:
                for n, o in (job.get("result") or {}).get("outcomes", {}).items():
                    _say(f"{n:24} {o}")
                _say(f"run {job['state']}" + (f": {job['error']}" if job["error"] else ""))
            return 0 if job["state"] == "completed" and (job["result"] or {}).get("ok") else 1
        elif a.cmd == "report":
            out = svc.generate_report(a.project, a.revision, compare_to=a.compare_to, by=me)
            _print(out, a.json) if a.json else _say(f"report {out['id']}: {out['path']}/report.html")
        elif a.cmd == "diff":
            out = svc.compare_revisions(a.project, a.a, a.b)
            if a.json:
                _print(out, True)
            else:
                for c in out["changes"]:
                    _say(f"{c['kind']:8} {c['path']}: {c['old']} -> {c['new']} {c['unit'] or ''}")
                for n, rs in out["invalidated"].items():
                    _say(f"invalidates {n}: {', '.join(r['kind'] for r in rs)}")
        elif a.cmd == "export":
            if a.what == "model":
                data, _, name = svc.export_model(a.project, a.revision)
            else:
                data, _, name = svc.export_results(a.project, a.revision, a.format)
            if a.output:
                a.output.write_bytes(data)
                _say(f"wrote {a.output}", file=sys.stderr)
            elif a.format == "parquet":
                Path(name).write_bytes(data)
                _say(f"wrote {name}", file=sys.stderr)
            else:
                sys.stdout.write(data.decode("utf-8"))
        elif a.cmd == "approve":
            out = svc.approve_revision(a.project, a.revision, by=me, note=a.note, set_head=not a.no_head)
            _print(out, a.json) if a.json else _say(f"approved {out['id']} (head: {out['is_head']})")
    except ServiceError as e:
        _say(f"aeroforge: {e.code}: {e.message}", file=sys.stderr)
        if e.details:
            _say(json.dumps(e.details, indent=2, default=str), file=sys.stderr, multiline=True)
        return 2
    except (ProjectWriteError, RevisionUnreadableError, RevisionNotFoundError,
            LogIntegrityError, ApprovalIntegrityError) as e:
        # the same codes and messages as the HTTP API and MCP
        typed = from_store_error(e)
        assert typed is not None
        _say(f"aeroforge: {typed.code}: {typed.message}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
