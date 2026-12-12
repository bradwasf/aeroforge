#!/usr/bin/env python3
"""Record a built runtime's copyleft inputs as a test fixture (tests/test_source_offer.py, S7).

``source_offer.coverage`` sees each runtime distribution as a ``Package``: expressions, wheel
tags, licence texts and installed files. This writes that view of a runtime built on another
platform, reduced to what the check reads: every file a ``[[copyleft]]`` glob matches plus the
shared libraries, of the licence texts only the copyleft wording ``marker_hits`` finds, and the
``PIL.features`` an "absent" entry asks for, as the runtime's interpreter reports them. The
test then runs the same check on the host, so the Linux inventory stays covered without a Linux
build.

    copyleft_fixture.py --runtime desktop/runtime --out tests/data/linux-aarch64-runtime-copyleft.json
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402
import source_offer as so  # noqa: E402


def _notices():
    spec = importlib.util.spec_from_file_location("installer_notices",
                                                  REPO / "desktop/scripts/installer_notices.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _shared(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.endswith((".so", ".dylib")) or ".so." in name


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runtime", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    notices = _notices()
    policy = la.Policy.load()
    entries = so.load_entries(policy)
    audited = notices.audit_runtime(policy, args.runtime.resolve())
    python, _ = notices.python_components(policy, args.runtime.resolve(), audited)
    out = []
    interpreter = args.runtime.resolve() / "bin" / "python3"
    for p in notices.copyleft_packages(audited[0], audited[1], python, entries, interpreter):
        globs = [g for e in entries if e.package == la.normalize_name(p.name) for g in e.files]
        files = None if p.files is None else sorted(
            f for f in p.files if _shared(f) or any(fnmatch.fnmatchcase(f, g) for g in globs))
        texts = {path: "\n".join(h.rsplit(" (", 1)[0] for h in so.marker_hits({path: t}))
                 for path, t in sorted(p.texts.items()) if so.marker_hits({path: t})}
        out.append({"name": p.name, "version": p.version, "expression": p.expression,
                    "elected": p.elected, "wheel_tags": p.wheel_tags, "texts": texts, "files": files,
                    "features": p.features})
    args.out.write_text(json.dumps({"packages": out}, indent=1, sort_keys=True) + "\n")
    print(f"{args.out}: {len(out)} packages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
