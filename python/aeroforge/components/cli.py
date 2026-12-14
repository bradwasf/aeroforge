"""``aeroforge components …`` command line (design §8.2).

Shipped as ``aeroforge-components`` and ``python -m aeroforge.components``. The umbrella
``aeroforge`` CLI (PR #31, ``feat/service``) mounts the same grammar with :func:`register`::

    from aeroforge.components.cli import register as register_components
    register_components(subparsers)          # adds "components"

Exit codes: 0 ok, 1 verification or operation failed, 2 usage, 3 blocked (licence, platform,
trust), 4 not found. Install, update, remove, import and gc are human actions: the CLI runs as
the OS user who typed the command.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ComponentError

__all__ = ["build_parser", "main", "register"]


def _mgr(args: argparse.Namespace) -> Any:
    from aeroforge.components.manager import ComponentManager

    return ComponentManager(args.root, trust_root=args.trust_root)


def _out(args: argparse.Namespace, obj: Any, text: str) -> None:
    if args.json:
        print(json.dumps(obj, indent=2, sort_keys=True, default=str))
    else:
        print(text)


def _fmt_size(n: int | None) -> str:
    if n is None:
        return "-"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return str(n)


def _split(spec: str) -> tuple[str, str | None]:
    cid, _, ver = spec.partition("@")
    return cid, ver or None


def cmd_list(args: argparse.Namespace) -> int:
    m = _mgr(args)
    recs = m.installed()
    rows = [{"id": r["id"], "version": r["version"], "revision": r["revision"],
             "origin": r["origin"], "kind": r["kind"], "platform": r["platform"],
             "validation_status": r["manifest"]["validation_status"],
             "bytes": (r.get("tree") or {}).get("bytes")} for r in recs]
    obj: dict[str, Any] = {"store": str(m.store.root), "installed": rows}
    lines = [f"store: {m.store.root}"]
    if rows:
        lines += [f"  {r['id']:24s} {r['version']:>10s} rev {r['revision']:<3d} {r['origin']:9s} "
                  f"{_fmt_size(r['bytes']):>10s}  [{r['validation_status']}]" for r in rows]
    else:
        lines.append("  (no components installed)")
    if args.available:
        avail = []
        try:
            pairs = m.available()
        except ComponentError as e:
            pairs = []
            lines.append(f"available: unavailable ({e})")
        for s, man in pairs:
            art = m.select_artifact(man, raise_error=False)
            avail.append({"id": man.id, "version": str(man.version), "revision": man.revision,
                          "kind": man.kind, "licence": man.licence["expression"],
                          "verdict": man.licence["verdict"],
                          "validation_status": man.validation_status,
                          "host_artifact_size": art.size if art else None,
                          "source": s.index.source, "index_version": s.index.version})
        obj["available"] = avail
        lines.append("available:")
        lines += [f"  {a['id']:24s} {a['version']:>10s} rev {a['revision']:<3d} "
                  f"{_fmt_size(a['host_artifact_size']):>10s}  {a['licence']} ({a['verdict']}) "
                  f"[{a['validation_status']}]" + ("" if a["host_artifact_size"] else
                                                   "  (no artifact for this platform: guided)")
                  for a in avail] or ["  (no verified index: refresh a source or import a bundle)"]
        if m.stale_sources:
            obj["stale_sources"] = dict(m.stale_sources)
            lines += [f"ignored source {k}: {v}" for k, v in sorted(m.stale_sources.items())]
    _out(args, obj, "\n".join(lines))
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    info = _mgr(args).info(args.id)
    lines = [f"{args.id}"]
    for a in info["available"]:
        lines += [
            f"  {a['version']} rev {a['revision']} — {a['name']}: {a['summary']}",
            f"    kind {a['kind']}; validation: {a['validation_status']}",
            f"    licence {a['licence']['expression']} — verdict {a['licence']['verdict']}, "
            f"redistribution {a['licence']['redistribution']}",
            f"    upstream {a['upstream'].get('name')} {a['upstream'].get('version')} "
            f"{a['upstream'].get('homepage', '')}",
            "    artifacts: " + ", ".join(f"{x['name']} ({x['platform']}, {_fmt_size(x['size'])})"
                                          for x in a["artifacts"]),
        ]
        if a["guidance"]:
            lines.append("    no artifact for this platform; guided installation:")
            lines += [f"      {i + 1}. {s}" for i, s in enumerate(a["guidance"])]
        if a["revoked"]:
            lines.append(f"    REVOKED: {a['revoked']}")
    for r in info["installed"]:
        lines.append(f"  installed {r['version']} rev {r['revision']} ({r['origin']}) at {r['installed_at']}")
    _out(args, info, "\n".join(lines))
    return 0


def _show_terms(label: str, terms: str) -> None:
    """Display a component's licence terms before its acceptance is recorded."""
    print(f"\n--- licence terms of {label} (accepted with --accept-licence) ---\n{terms}\n"
          "--- end of terms ---", file=sys.stderr)


def cmd_install(args: argparse.Namespace) -> int:
    m = _mgr(args)
    if args.bundle:
        from aeroforge.components.bundle import import_bundle

        cid, _ = _split(args.id)
        rep = import_bundle(m, args.bundle, ids=[cid], accept_licence=args.accept_licence,
                            display=_show_terms)
        _out(args, rep, f"installed: {', '.join(rep['installed']) or 'nothing'}"
             + "".join(f"\nskipped {s['component']}: {s['reason']}" for s in rep["skipped"]))
        return 0 if rep["installed"] or any("already" in s["reason"] for s in rep["skipped"]) else 1
    cid, ver = _split(args.id)
    rec = m.install(cid, ver, accept_licence=args.accept_licence, from_upstream=args.from_upstream,
                    display=_show_terms)
    _out(args, rec, f"installed {rec['id']} {rec['version']} rev {rec['revision']} "
         f"({rec['origin']}) -> {m.store.root / 'objects' / rec['object'] if rec['object'] else ''}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    m = _mgr(args)
    if args.check:
        res = m.check_updates()
        _out(args, res, ("update check: " + (res["reason"] or "done")) + "".join(
            f"\n  {u['id']}: {u['installed']} -> {u['available']}" for u in res["updates"]))
        return 0
    done = m.update(args.id, accept_licence=args.accept_licence, display=_show_terms)
    _out(args, done, "\n".join(f"updated {u['id']}: {u['installed']} -> {u['available']}"
                               for u in done) or "everything is up to date")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    res = _mgr(args).verify(args.id, smoke=not args.no_smoke)
    _out(args, [r.as_dict() for r in res], "\n".join(
        f"{r.id} {r.ref}: {r.status}" + "".join(f"\n    {d}" for d in r.details) for r in res)
        or "no components installed")
    return 0 if all(r.status == "ok" for r in res) else 1


def cmd_remove(args: argparse.Namespace) -> int:
    cid, ver = _split(args.id)
    removed = _mgr(args).remove(cid, ver, force=args.force)
    _out(args, removed, f"removed {cid} {', '.join(removed)}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from aeroforge.components.bundle import export_bundle

    rep = export_bundle(_mgr(args), args.out, args.ids, with_dependencies=not args.no_dependencies,
                        platforms=args.platform or None)
    _out(args, rep, f"wrote {rep['path']} ({_fmt_size(rep['size'])}, "
         f"{len(rep['contents'])} artifacts)")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from aeroforge.components.bundle import import_bundle

    rep = import_bundle(_mgr(args), args.bundle, install=not args.no_install,
                        allow_expired=args.allow_expired, accept_licence=args.accept_licence,
                        display=_show_terms)
    _out(args, rep, f"index {rep['index']['source']} v{rep['index']['version']}; "
         f"cached {len(rep['cached'])} artifacts; installed: {', '.join(rep['installed']) or 'nothing'}"
         + "".join(f"\nskipped {s['component']}: {s['reason']}" for s in rep["skipped"]))
    return 0


def cmd_lock(args: argparse.Namespace) -> int:
    from aeroforge.components.lockfile import lock_component

    cid, ver = _split(args.id)
    doc = lock_component(_mgr(args), args.project, cid, ver)
    e = doc["components"][cid]
    _out(args, doc, f"locked {cid} {e['version']} rev {e['revision']} in "
         f"{Path(args.project) / 'components.lock.json'}")
    return 0


def cmd_register_external(args: argparse.Namespace) -> int:
    cid, ver = _split(args.id)
    rec = _mgr(args).register_external(cid, args.path, ver)
    _out(args, rec, f"registered external {cid}: {rec['external']['path']} "
         f"(version {rec['external']['detected_version']}, sha256 {rec['external']['sha256'][:16]}…)")
    return 0


def cmd_source(args: argparse.Namespace) -> int:
    import shutil

    cid, ver = _split(args.id)
    paths = _mgr(args).fetch_source(cid, ver)
    out = []
    for p in paths:
        if args.out:
            Path(args.out).mkdir(parents=True, exist_ok=True)
            out.append(str(shutil.copy2(p, Path(args.out) / p.name)))
        else:
            out.append(str(p))
    _out(args, out, "\n".join(out))
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    plan = _mgr(args).gc(forget_missing=args.forget_missing, dry_run=args.dry_run)
    bad = plan.get("unreadable_records", [])
    if bad:
        _out(args, plan, "gc deleted nothing: these install records cannot be read, so it cannot "
             "tell what is still in use (try again; if a record stays unreadable it is damaged):"
             + "".join(f"\n  {v}" for v in bad))
        return 1
    verb = "would remove" if args.dry_run else "removed"
    in_use = plan.get("in_use", [])
    for w in plan.get("warnings", []):
        print(f"warning: {w}", file=sys.stderr)
    _out(args, plan, f"{verb} {len(plan['versions'])} versions and {len(plan['artifacts'])} "
         f"cached artifacts ({_fmt_size(plan['bytes'])})"
         + "".join(f"\n  {v}" for v in plan["versions"])
         + (f"\nkept {len(in_use)} in use (close the programs using them and run gc again):"
            + "".join(f"\n  {v}" for v in in_use) if in_use else "")
         + (f"\n{len(plan['pending_trash'])} removed trees are still in use (a program run "
            "from them is running); they are deleted once it has exited"
            if plan.get("pending_trash") else ""))
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    m = _mgr(args)
    if args.action == "add":
        if not args.value or not args.url:
            raise SystemExit("usage: sources add ID URL")
        m.add_source(args.value, args.url)
    elif args.action == "add-official":
        from aeroforge.components.distribution import OFFICIAL_INDEX_URL, OFFICIAL_SOURCE_ID

        m.add_source(OFFICIAL_SOURCE_ID, OFFICIAL_INDEX_URL)  # GitHub Releases on bradwasf/aeroforge
    elif args.action == "remove":
        m.remove_source(args.value)
    elif args.action == "updates":
        if args.value not in ("on", "off"):
            raise SystemExit("usage: sources updates on|off")
        m.set_updates(args.value == "on")
    elif args.action == "refresh":
        res = m.refresh(args.value)
        _out(args, res, "\n".join(f"{r['source']}: index v{r['version']}, {r['components']} "
                                  "components" for r in res) or "no source configured")
        return 0
    cfg = m.sources_config()
    _out(args, cfg, f"update checks: {cfg['updates']}\n" + ("\n".join(
        f"  {s['id']}: {s['url']}" for s in cfg["sources"]) or "  (no source configured)"))
    return 0


def _add_commands(sub: Any) -> None:
    def common(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--root", type=Path, default=None,
                       help="store root (default: AEROFORGE_COMPONENTS_DIR or the app data dir)")
        p.add_argument("--trust-root", type=Path, default=None,
                       help="explicit trust root keyset (tests/local builds; labelled 'override')")
        p.add_argument("--json", action="store_true", help="machine-readable output")
        return p

    p = common(sub.add_parser("list", help="installed (and available) components"))
    p.add_argument("--available", action="store_true")
    p.set_defaults(cfunc=cmd_list)
    p = common(sub.add_parser("info", help="details, licence, provenance, guidance"))
    p.add_argument("id")
    p.set_defaults(cfunc=cmd_info)
    p = common(sub.add_parser("install", help="install ID[@VERSION[+REV]]"))
    p.add_argument("id")
    p.add_argument("--accept-licence", action="store_true", help="accept licence terms (human)")
    p.add_argument("--from-upstream", action="store_true",
                   help="download an upstream-only component from its upstream source")
    p.add_argument("--bundle", type=Path, help="install from an offline bundle")
    p.set_defaults(cfunc=cmd_install)
    p = common(sub.add_parser("update", help="install newer versions (side by side)"))
    p.add_argument("id", nargs="?")
    p.add_argument("--check", action="store_true", help="only check (silent when offline)")
    p.add_argument("--accept-licence", action="store_true")
    p.set_defaults(cfunc=cmd_update)
    p = common(sub.add_parser("verify", help="re-hash installed components, run smoke tests"))
    p.add_argument("id", nargs="?")
    p.add_argument("--no-smoke", action="store_true")
    p.set_defaults(cfunc=cmd_verify)
    p = common(sub.add_parser("remove", help="remove ID[@VERSION]"))
    p.add_argument("id")
    p.add_argument("--force", action="store_true", help="remove even if a project lock pins it")
    p.set_defaults(cfunc=cmd_remove)
    p = common(sub.add_parser("export-bundle", help="write an offline bundle"))
    p.add_argument("out", type=Path)
    p.add_argument("ids", nargs="+")
    p.add_argument("--no-dependencies", action="store_true")
    p.add_argument("--platform", action="append",
                   help="payload platform to include (repeatable; 'all' for every platform)")
    p.set_defaults(cfunc=cmd_export)
    p = common(sub.add_parser("import-bundle", help="verify and import an offline bundle"))
    p.add_argument("bundle", type=Path)
    p.add_argument("--no-install", action="store_true", help="only verify and cache")
    p.add_argument("--allow-expired", action="store_true",
                   help="accept an expired index from this bundle (recorded in provenance)")
    p.add_argument("--accept-licence", action="store_true")
    p.set_defaults(cfunc=cmd_import)
    p = common(sub.add_parser("lock", help="pin an installed version in a project"))
    p.add_argument("id")
    p.add_argument("--project", type=Path, required=True)
    p.set_defaults(cfunc=cmd_lock)
    p = common(sub.add_parser("register-external", help="register a user-installed tool"))
    p.add_argument("id")
    p.add_argument("path", type=Path)
    p.set_defaults(cfunc=cmd_register_external)
    p = common(sub.add_parser("source", help="fetch the corresponding source of a component"))
    p.add_argument("id")
    p.add_argument("--out", type=Path)
    p.set_defaults(cfunc=cmd_source)
    p = common(sub.add_parser("gc", help="remove superseded unpinned versions (explicit only)"))
    p.add_argument("--forget-missing", action="store_true",
                   help="ignore pins of registered projects whose lock file no longer exists")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(cfunc=cmd_gc)
    p = common(sub.add_parser("sources", help="configure remote sources and update checks"))
    p.add_argument("action", nargs="?",
                   choices=["list", "add", "add-official", "remove", "updates", "refresh"],
                   default="list")
    p.add_argument("value", nargs="?")
    p.add_argument("url", nargs="?")
    p.set_defaults(cfunc=cmd_sources)


def build_parser(prog: str = "aeroforge components") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="AeroForge component manager")
    sub = parser.add_subparsers(dest="command", required=True)
    _add_commands(sub)
    return parser


def register(subparsers: Any) -> argparse.ArgumentParser:
    """Mount ``components`` on an umbrella CLI's subparsers; dispatch with :func:`run`."""
    p = subparsers.add_parser("components", help="install and manage solvers and databases")
    sub = p.add_subparsers(dest="components_command", required=True)
    _add_commands(sub)
    p.set_defaults(func=run)
    return p


# Commands that download, install, remove or re-point components, or change where they come
# from. A process in AI-agent context (``AEROFORGE_AGENT_CONTEXT=1``, set for agent CLIs and
# their tools) may not run them: the user installs components (T23 consent; PR #82 review).
AGENT_REFUSED = frozenset({"install", "update", "import-bundle", "register-external", "source",
                           "sources", "remove", "gc"})


def run(args: argparse.Namespace) -> int:
    """Execute parsed arguments; maps :class:`ComponentError` to its exit code."""
    from aeroforge.project.authority import in_agent_context

    command = getattr(args, "components_command", None) or getattr(args, "command", None)
    if command in AGENT_REFUSED and in_agent_context():
        print(f"aeroforge components: {command} is refused in an AI-agent context; the user "
              "runs it (component installs need the user's consent)", file=sys.stderr)
        return 2
    try:
        return int(args.cfunc(args))
    except ComponentError as e:
        print(f"aeroforge components: {type(e).__name__}: {e}", file=sys.stderr)
        return e.exit_code


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run(args)
