"""``python -m aeroforge.worker``: same as the ``aeroforge-worker`` command."""

import sys

from aeroforge.worker.cli import main

sys.exit(main())
