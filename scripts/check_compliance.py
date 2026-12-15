#!/usr/bin/env python3
"""Run the Python licence audit and ``THIRD_PARTY_NOTICES.md`` freshness check in one pass.

Both ``scripts/license_audit.py`` and ``scripts/generate_notices.py --check`` need the audited
Python environment report (``license_audit.audit_environment``). Running them together avoids
inspecting every installed distribution twice while keeping the standalone scripts' CLIs and
outputs unchanged.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import generate_notices as gn  # noqa: E402
import license_audit as la  # noqa: E402


def run_compliance(
    *,
    policy_path: Path = la.DEFAULT_POLICY,
    project_root: Path = la.REPO_ROOT,
    report_output: Path = la.DEFAULT_OUTPUT,
    notices_output: Path = gn.DEFAULT_OUT,
    strict: bool = False,
    quiet: bool = False,
) -> int:
    """Execute one environment audit, write the JSON report, check policy and check notices."""
    try:
        policy = la.Policy.load(policy_path)
        report = la.audit_environment(policy, project_root)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"check_compliance: error: {exc}", file=sys.stderr)
        return 2

    rc_audit = la.write_report_and_check(report, report_output, strict=strict, quiet=quiet)
    rc_notices = gn.run_notices(
        policy,
        output=notices_output,
        check=True,
        python_report=report,
    )
    if rc_audit != 0:
        return rc_audit
    return rc_notices


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--policy", type=Path, default=la.DEFAULT_POLICY)
    ap.add_argument("--project", type=Path, default=la.REPO_ROOT)
    ap.add_argument("--report-output", type=Path, default=la.DEFAULT_OUTPUT)
    ap.add_argument("--notices-output", type=Path, default=gn.DEFAULT_OUT)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)
    return run_compliance(
        policy_path=args.policy,
        project_root=args.project,
        report_output=args.report_output,
        notices_output=args.notices_output,
        strict=args.strict,
        quiet=args.quiet,
    )


if __name__ == "__main__":
    sys.exit(main())
