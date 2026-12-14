"""Project log maintenance: ``python -m aeroforge.project <command> <project>``.

Commands
--------
verify-log
    Recover crash leftovers, verify the hash chain and the revision cross-check; print the
    number of events. Exit status 1 on damage.
recover-log
    Run crash recovery explicitly and print the ``log_recovered`` events written.
sweep-staging [--min-age SECONDS]
    Remove staging leftovers of writes a crash cut short (temporary files, a swap's backup,
    a report's build directory) that have not been modified for ``--min-age`` seconds
    (default 3600; see :meth:`aeroforge.project.Project.sweep_staging`) and print their paths.
reseal-log --yes [--note TEXT]
    Human repair of a damaged log (see :meth:`aeroforge.project.Project.reseal_log`): archive
    the log, keep its verified prefix and record a ``log_resealed`` event. This is a
    human-facing command: it mints an approval capability for the invoking OS user and is
    refused in agent context.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from aeroforge.project.authority import mint_human_approval_capability
from aeroforge.project.store import (
    STAGING_MIN_AGE_S,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aeroforge.project", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("verify-log", "recover-log", "sweep-staging", "reseal-log"):
        sp = sub.add_parser(name)
        sp.add_argument("project")
        if name == "sweep-staging":
            sp.add_argument("--min-age", type=float, default=STAGING_MIN_AGE_S,
                            help="seconds since the last modification (default %(default)s)")
        if name == "reseal-log":
            sp.add_argument("--yes", action="store_true", help="confirm the repair")
            sp.add_argument("--note", default="", help="reason, stored in the event")
    args = ap.parse_args(argv)
    try:
        p = Project.open(args.project)
        if args.cmd == "verify-log":
            print(f"log intact: {p.verify_log()} events")
        elif args.cmd == "recover-log":
            for e in p.recover_log():
                print(json.dumps(e, sort_keys=True))
            print(f"log intact: {p.verify_log()} events")
        elif args.cmd == "sweep-staging":
            try:
                removed = p.sweep_staging(min_age_s=args.min_age)
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                return 2
            for rel in removed:
                print(rel)
            print(f"removed {len(removed)} staging leftover(s)")
        else:
            if not args.yes:
                print("reseal-log archives the damaged log; re-run with --yes", file=sys.stderr)
                return 2
            cap = mint_human_approval_capability(getpass.getuser(), session=f"cli:{os.getpid()}")
            print(json.dumps(p.reseal_log(cap, note=args.note), sort_keys=True))
    except (LogIntegrityError, PermissionDeniedError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
