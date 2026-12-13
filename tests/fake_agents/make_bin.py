"""Create fake agent CLI launchers: ``python make_bin.py DIR NAME...`` (used by web e2e).

Each is a real program on every platform (tests/_fake_exe.py: ``NAME.exe`` on Windows)."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from _fake_exe import write_fake  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[2:]:
        write_fake(out / name, f"import sys\nsys.path.insert(0, {str(HERE)!r})\n"
                               f"import fake_agent\nfake_agent.main({name!r})\n")


if __name__ == "__main__":
    main()
