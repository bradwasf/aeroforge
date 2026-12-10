"""CLI: ``python -m aeroforge_bench <command>`` (run from the repo with ``benchmarks`` on
``PYTHONPATH``; ``uv run`` + ``PYTHONPATH=benchmarks``).

Commands
--------
list                     runnable workloads and not-yet-runnable stubs
run [-w NAME ...] [-p P] measure; writes benchmarks/results/<machine-id>/<timestamp>.json
validate FILE ...        validate result documents against the schema
summarize                aggregate results -> benchmarks/results/summary.json and fit cost
                         models -> python/aeroforge/resources/costmodels.json
report                   generate docs/system-requirements.md from the summary
tiers [--tier T ...]     tier emulation in Docker (see aeroforge_bench.tiers)
quiet                    print current load and whether the host counts as quiet
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aeroforge_bench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("-w", "--workload", action="append", help="name or category (repeatable)")
    r.add_argument("-p", "--profile", default="standard", choices=["quick", "standard", "tier"])
    r.add_argument("--out", type=Path, default=None)
    r.add_argument("--label", default=None)
    v = sub.add_parser("validate")
    v.add_argument("files", nargs="+", type=Path)
    s = sub.add_parser("summarize")
    s.add_argument(
        "--allow-loaded",
        action="store_true",
        help="calibrate from host_loaded runs if no quiet run exists (labelled)",
    )
    sub.add_parser("report")
    t = sub.add_parser("tiers")
    t.add_argument("--tier", action="append", help="tier name (default: all)")
    t.add_argument("-w", "--workload", action="append")
    t.add_argument("--skip-build", action="store_true")
    sub.add_parser("quiet")
    a = ap.parse_args(argv)

    if a.cmd == "list":
        from aeroforge_bench.workloads import RUNNABLE, STUBS

        for w in RUNNABLE:
            print(f"{w.name:28s} runnable   {w.description}")
        for w in STUBS:
            print(f"{w.name:28s} STUB       {w.description} [blocked on {w.blocked_on}]")
        return 0
    if a.cmd == "run":
        from aeroforge_bench.runner import RESULTS_DIR, run
        from aeroforge_bench.workloads import select

        run(select(a.workload), a.profile, a.out or RESULTS_DIR, a.label)
        return 0
    if a.cmd == "validate":
        from aeroforge_bench.schema import validate_file

        bad = 0
        for f in a.files:
            errs = validate_file(f)
            print(f"{f}: {'OK' if not errs else 'INVALID'}")
            for e in errs:
                print(f"  {e}")
            bad += bool(errs)
        return 1 if bad else 0
    if a.cmd == "summarize":
        from aeroforge_bench.analysis import summarize

        summarize(allow_loaded=a.allow_loaded)
        return 0
    if a.cmd == "report":
        from aeroforge_bench.report import write_report

        write_report()
        return 0
    if a.cmd == "tiers":
        from aeroforge_bench.tiers import run_tiers

        return run_tiers(a.tier, a.workload, skip_build=a.skip_build)
    if a.cmd == "quiet":
        from aeroforge_bench.machine import is_loaded, load_avg, load_cores

        la, cores = load_avg(), load_cores()
        print(
            f"load {la} cores {cores} threshold {0.5 * cores}: {'LOADED' if is_loaded(la[0], cores) else 'quiet'}"
        )
        return 0 if not is_loaded(la[0], cores) else 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
