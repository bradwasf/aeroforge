"""AeroForge: aerospace engineering computational platform.

The compiled Rust core is exposed as :mod:`aeroforge._core`; pure-Python subpackages
(control, estimation, design, sim, server) build on top of it.
"""

from aeroforge._core import core_version

__version__ = "0.1.0"
__all__ = ["__version__", "core_version"]
