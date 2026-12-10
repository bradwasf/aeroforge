"""Validate every benchmark case in validation/benchmarks/cases/.

Checks (see benchlib.validate_case): JSON schema; file name = case id; globally unique ids;
source keys registered in SOURCES.md; as-printed strings equal the stored numbers; printed
derived columns (l/d) consistent with the transcribed operands within rounding; the case equals
its first-read transcription file token for token; references resolve into the reference-data
files; second-read records refer to existing entries.

Usage: ``uv run python validation/benchmarks/validate.py [cases_dir]`` — exit status 1 on any
problem.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchlib as bl


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cases_dir = Path(args[0]) if args else bl.CASES_DIR
    results = bl.validate_all(cases_dir)
    bad = {k: v for k, v in results.items() if v}
    for name, errs in sorted(bad.items()):
        print(f"FAIL {name}")
        for e in errs:
            print(f"  - {e}")
    cases = [bl.load_case(p) for p in bl.case_paths(cases_dir) if not results.get(p.name)]
    cats = Counter(c["category"] for c in cases)
    n_ent = len(bl.all_entries(cases))
    print(f"{len(results) - len(bad)}/{len(results)} cases valid; {n_ent} transcribed entries; "
          + ", ".join(f"{k}: {v}" for k, v in sorted(cats.items())))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
