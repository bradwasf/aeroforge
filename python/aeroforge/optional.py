"""Features provided by on-demand components instead of the base installer (T23).

Project decision 2026-12-11: the ``cad`` extra (cadquery-ocp + vtk, 813.5 MiB) is not bundled in
the installer; it is the on-demand component ``cad`` (``packaging/components/cad.json``). T23
rule: *never sacrifice engineering functionality or solver fidelity to reduce installer size*.
The feature is therefore still available, one consented download away:

* nothing here downloads anything. :func:`ensure_available` only imports the modules, or
  activates a copy of the component that the user already installed (local store, verified at
  installation against the signed index and its SHA-256 pins; ``aeroforge components verify``
  re-checks it);
* when the component is missing, the caller raises a :class:`ComponentRequiredError` subclass:
  a typed error that names the component and the feature, and offers the installation
  (``install_command``; :meth:`ComponentRequiredError.offer` for user interfaces). The user
  starts the download, never AeroForge;
* everything else works offline without it (``tests/test_cad_component_absent.py``).

A source checkout can instead install the extra itself (``uv sync --extra cad``); the modules
are then importable directly and no component is involved.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

__all__ = [
    "OPTIONAL_COMPONENTS",
    "ComponentRequiredError",
    "OptionalComponent",
    "active_site_dirs",
    "ensure_available",
]


@dataclass(frozen=True)
class OptionalComponent:
    """A feature set that lives in an on-demand component.

    ``modules`` must all import for the component to count as available; ``features`` is what
    the user loses without it; ``size`` is the measured installed size (docs/release/sizes.md);
    ``dev_extra`` is the ``pyproject.toml`` extra that provides the same modules in a checkout.
    """

    id: str
    name: str
    modules: tuple[str, ...]
    features: tuple[str, ...]
    size: str
    dev_extra: str


OPTIONAL_COMPONENTS: dict[str, OptionalComponent] = {
    "cad": OptionalComponent(
        id="cad",
        name="CAD kernel (OpenCASCADE through cadquery-ocp, with VTK)",
        modules=("OCP.BRepOffsetAPI", "OCP.STEPControl"),
        features=("STEP export", "STEP/IGES reference-geometry import"),
        size="about 814 MiB installed (macOS arm64, measured; docs/release/sizes.md)",
        dev_extra="cad",
    ),
}


class ComponentRequiredError(Exception):
    """A feature needs an on-demand component that is not installed.

    Mixed into the feature's own error type (e.g. ``CadUnavailableError``, a ``CadError``), so
    existing ``except`` clauses keep working. Attributes: ``component`` (id), ``feature`` (what
    the user asked for), ``install_command`` (the consented installation). Never raised after a
    download attempt: nothing is downloaded on the user's behalf.
    """

    def __init__(self, component: str, feature: str) -> None:
        oc = OPTIONAL_COMPONENTS[component]
        self.component = component
        self.feature = feature
        self.install_command = f"aeroforge components install {component}"
        self.dev_install_command = f"uv sync --extra {oc.dev_extra}"
        Exception.__init__(self, self.message())

    def message(self) -> str:
        oc = OPTIONAL_COMPONENTS[self.component]
        return (
            f"{self.feature} needs the optional '{self.component}' component ({oc.name}; "
            f"{oc.size}), which is not installed. It is not part of the base installer, and "
            "nothing is downloaded unless you ask. Install it with: "
            f"{self.install_command} (verified against the signed component index and its "
            f"SHA-256 pins before use). In a source checkout: {self.dev_install_command}."
        )

    def offer(self) -> dict[str, Any]:
        """Machine-readable form for user interfaces: what is missing and how to install it
        (the interface asks the user; it never installs on its own)."""
        oc = OPTIONAL_COMPONENTS[self.component]
        return {
            "error": "component_required",
            "component": self.component,
            "name": oc.name,
            "feature": self.feature,
            "features": list(oc.features),
            "size": oc.size,
            "install_command": self.install_command,
            "dev_install_command": self.dev_install_command,
            "requires_user_action": True,
            "message": self.message(),
        }


def _importable(modules: tuple[str, ...]) -> bool:
    try:
        for m in modules:
            importlib.import_module(m)
    except (ImportError, ValueError, OSError):
        return False  # absent, blocked (sys.modules[m] = None) or a broken native install
    return True


def ensure_available(cid: str, *, manager: Any = None) -> bool:
    """True if component ``cid``'s modules import in this process.

    If they do not, an installed copy of the component in the local store is activated
    (``aeroforge.components.runtime.activate_python``). Nothing is downloaded and the network
    is never used: a component that is not installed simply makes this return False.
    """
    oc = OPTIONAL_COMPONENTS[cid]
    if _importable(oc.modules):
        return True
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.runtime import activate_python

    try:
        activate_python(cid, manager=manager)
    except (ComponentError, OSError, ValueError, KeyError):
        return False  # not installed, conflicting versions, or an unreadable store
    importlib.invalidate_caches()
    return _importable(oc.modules)


def active_site_dirs(cid: str) -> list[str]:
    """Site directories a child process must add to import component ``cid`` as this process
    does (empty when the modules come from the interpreter's own site-packages)."""
    from aeroforge.components.runtime import active_components

    d = active_components().get(cid)
    return [d] if d else []
