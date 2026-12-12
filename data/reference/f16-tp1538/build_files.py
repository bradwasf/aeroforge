"""Write (or check) the generated reference files of the TP 1538 F-16-class airplane.

* ``f16-tp1538.aircraft.json``: canonical aircraft document (``aeroforge.model``);
* ``f16-tp1538.dynamics.json``: ``aeroforge.dynamics_model/1`` with the Appendix B build-up.

Both come from :mod:`aeroforge.reference.f16_tp1538`. That module reads the Table III case
(validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json) and source-data.json.

Run: ``uv run python data/reference/f16-tp1538/build_files.py [--check]``. With ``--check`` it
exits 1 when a committed file differs from what would be written.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from aeroforge.reference import f16_tp1538 as f16

HERE = Path(__file__).resolve().parent


def _text(doc: dict) -> str:
    """Indented JSON with every list of numbers on one line (shortest round-trip floats)."""
    s = json.dumps(doc, indent=1, ensure_ascii=False)
    num = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
    pat = re.compile(r"\[\s*(" + num + r"(?:,\s*" + num + r")*)\s*\]")
    return pat.sub(lambda m: "[" + ", ".join(x.strip() for x in m.group(1).split(",")) + "]", s) + "\n"


def files() -> dict[Path, str]:
    return {
        HERE / "f16-tp1538.aircraft.json": _text(f16.canonical_aircraft()),
        HERE / "f16-tp1538.dynamics.json": _text(f16.dynamics_model()),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    bad = 0
    for path, text in files().items():
        if a.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                print(f"{path.name} is out of date: run build_files.py", file=sys.stderr)
                bad = 1
            else:
                print(f"{path.name} is up to date")
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path} ({len(text)} bytes)")
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
