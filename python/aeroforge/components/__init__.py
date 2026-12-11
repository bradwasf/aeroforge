"""Integrated solver and component manager (design: docs/design/component-manager.md).

Downloads, installs, updates, verifies and removes optional solvers, Python wheel sets, datasets
and model weights into a per-user, content-addressed store, with signed indexes (minisign /
Ed25519), licence gating, project locks and offline bundles. Nothing is installed globally and
nothing is found through PATH.

Typical use::

    from aeroforge.components import ComponentManager, find_executable, lock_component
    m = ComponentManager()
    m.install("xfoil")
    exe = find_executable("xfoil", project_dir=project)  # honours the project's lock
"""

from aeroforge.components.errors import ComponentError
from aeroforge.components.lockfile import component_provenance, lock_component, resolve
from aeroforge.components.manager import ComponentManager
from aeroforge.components.runtime import activate_python, find_executable

__all__ = [
    "ComponentError",
    "ComponentManager",
    "activate_python",
    "component_provenance",
    "find_executable",
    "lock_component",
    "resolve",
]
