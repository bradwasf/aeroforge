#!/usr/bin/env python3
"""Installer side of the T23 adapter: produce ``<out>/components/components.tar`` (design §3.13).

Contract (docs/design/component-manager.md §9.2 on feat/component-manager): the installer ships
an official, maintainer-signed components bundle as a resource; the desktop shell imports it on
first start (``src-tauri/src/service.rs`` ``import_components``). AeroForge defines no component
format of its own: the bundle is made only by T23's tooling.

States:
* T23 absent from this checkout (no ``python/aeroforge/components``): nothing to bundle. The
  interim solver path is ``build_solvers.py`` (``<runtime>/tools``); prints the reason, exit 0.
* ``--bundle FILE`` given: a bundle produced and signed with T23's tooling
  (``aeroforge components export-bundle``); it is copied into place after a format sanity check
  (tar with ``index.json`` and ``index.json.minisig``). Signature verification is the manager's job
  at import time, exactly as for any other bundle.
* T23 present but no ``--bundle``: exit 2. The release must not silently ship without the
  components once the manager exists.

    components_bundle.py --out desktop/bundle-extra [--bundle components.tar]
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, help="a T23 bundle (export-bundle output)")
    args = ap.parse_args()
    t23 = (REPO / "python" / "aeroforge" / "components" / "__init__.py").is_file()
    if args.bundle is None:
        if not t23:
            print("components: T23's component manager is not on this branch; no bundle "
                  "(solvers come from build_solvers.py)")
            return 0
        print("components: T23 is present but no --bundle was given; build one with "
              "`aeroforge components export-bundle` (docs/design/component-manager.md §9)",
              file=sys.stderr)
        return 2
    with tarfile.open(args.bundle) as t:
        names = set(t.getnames())
    missing = {"index.json", "index.json.minisig"} - names
    if missing:
        raise SystemExit(f"{args.bundle} is not a T23 bundle (missing {sorted(missing)})")
    dest = args.out / "components" / "components.tar"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.bundle, dest)
    print(f"components: bundle placed at {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
