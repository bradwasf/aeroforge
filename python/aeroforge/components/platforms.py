"""Host platform detection and artifact platform matching (design §3).

Platform strings are ``<os>-<arch>``: ``macos-aarch64``, ``macos-x86_64``, ``linux-aarch64``,
``linux-x86_64``, ``windows-x86_64``; ``any`` is for data. An artifact matches the host when
``os`` and ``arch`` are equal and the host meets the artifact's ``libc``/``libc_min`` (Linux)
and ``macos_min`` (macOS) floors.
"""

from __future__ import annotations

import platform as _platform
import sys
from dataclasses import dataclass
from typing import Any

__all__ = ["ARCHES", "OSES", "HostPlatform", "artifact_matches", "host_platform", "version_tuple"]

OSES = ("macos", "linux", "windows")
ARCHES = ("x86_64", "aarch64")

_ARCH_ALIASES = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "x64": "x86_64",
    "arm64": "aarch64",
    "aarch64": "aarch64",
}


def version_tuple(text: str) -> tuple[int, ...]:
    """``"2.31"`` → ``(2, 31)``; non-numeric parts end the tuple (``"11.0.1rc"`` → ``(11, 0)``)."""
    out: list[int] = []
    for part in str(text).split("."):
        digits = ""
        for ch in part:
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        out.append(int(digits))
        if len(digits) != len(part):
            break
    return tuple(out)


@dataclass(frozen=True)
class HostPlatform:
    """The machine the manager runs on."""

    os: str
    arch: str
    libc: str | None = None  # "glibc" | "musl" | None
    libc_version: str | None = None
    macos_version: str | None = None

    @property
    def tag(self) -> str:
        return f"{self.os}-{self.arch}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "os": self.os,
            "arch": self.arch,
            "libc": self.libc,
            "libc_version": self.libc_version,
            "macos_version": self.macos_version,
        }


def host_platform() -> HostPlatform:
    """Detect the running host from :mod:`platform` (no subprocess, no network)."""
    if sys.platform == "darwin":
        os_name = "macos"
    elif sys.platform.startswith("win"):
        os_name = "windows"
    elif sys.platform.startswith("linux"):
        os_name = "linux"
    else:
        os_name = sys.platform
    machine = _platform.machine().lower()
    arch = _ARCH_ALIASES.get(machine, machine)
    libc = libc_version = macos = None
    if os_name == "linux":
        lib, ver = _platform.libc_ver()
        if lib == "glibc":
            libc, libc_version = "glibc", ver
        elif lib:
            libc, libc_version = lib, ver or None
        else:
            libc = "musl"  # libc_ver() returns ('', '') on musl
    elif os_name == "macos":
        macos = _platform.mac_ver()[0] or None
    return HostPlatform(os_name, arch, libc, libc_version, macos)


def artifact_matches(spec: dict[str, Any] | str, host: HostPlatform) -> tuple[bool, str]:
    """Whether an artifact ``platform`` spec runs on ``host``; returns ``(ok, reason)``."""
    if spec == "any":
        return True, "platform-independent"
    if not isinstance(spec, dict):
        return False, f"invalid platform spec {spec!r}"
    if spec.get("os") != host.os or spec.get("arch") != host.arch:
        return False, f"artifact is for {spec.get('os')}-{spec.get('arch')}, host is {host.tag}"
    if host.os == "linux" and spec.get("libc"):
        if spec["libc"] != host.libc:
            return False, f"artifact needs {spec['libc']}, host has {host.libc or 'unknown libc'}"
        need = spec.get("libc_min")
        if need and version_tuple(host.libc_version or "0") < version_tuple(need):
            return False, f"artifact needs {spec['libc']} >= {need}, host has {host.libc_version}"
    if host.os == "macos" and spec.get("macos_min"):
        if version_tuple(host.macos_version or "0") < version_tuple(spec["macos_min"]):
            return False, f"artifact needs macOS >= {spec['macos_min']}, host has {host.macos_version}"
    return True, "compatible"
