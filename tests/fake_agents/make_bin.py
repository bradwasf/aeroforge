"""Create fake agent CLI launchers: ``python make_bin.py DIR NAME...`` (used by web e2e)."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[2:]:
        f = out / name
        f.write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(HERE)!r})\n"
                     f"import fake_agent\nfake_agent.main({name!r})\n", encoding="utf-8")
        f.chmod(f.stat().st_mode | stat.S_IXUSR)


if __name__ == "__main__":
    main()
