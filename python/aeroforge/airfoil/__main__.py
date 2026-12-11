"""``python -m aeroforge.airfoil …`` ≡ ``aeroforge airfoil …``."""

import sys

from aeroforge.airfoil.cli import main

raise SystemExit(main(["airfoil", *sys.argv[1:]]))
