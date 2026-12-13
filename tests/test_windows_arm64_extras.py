"""The extras and groups scripts/windows/run_tests.ps1 leaves out on Windows arm64 match uv.lock.

On Windows arm64 the script installs every optional extra and dependency group except those in
its ``$Arm64NoExtras`` and ``$Arm64NoGroups`` lists (docs/platforms.md, "Windows arm64"). This
test derives both lists again from the lockfile, without network access: an extra or group is
left out when a locked package it pulls in (dependency markers evaluated for CPython on Windows
arm64) has no wheel that installs there and is not one of the source distributions known to
build on the runner. It fails when the lists drift from the lock: a package ships win_arm64
wheels (the exclusion can go) or a new dependency has none (the install would fail).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from packaging.markers import Marker
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import parse_wheel_filename

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "windows" / "run_tests.ps1"

# Locked packages without a win_arm64 wheel whose source distribution builds on the
# windows-11-arm runner during the install (with its MSVC and Rust toolchains). Add a package
# here only after a runner install built it.
SDIST_BUILDS_ON_WIN_ARM64: frozenset[str] = frozenset(
    {
        # nbconvert's HTML parser (group notebooks): built in about 75 s on windows-11-arm,
        # workflow run 49102510074.
        "turbohtml",
    }
)


def _python_version() -> tuple[int, int]:
    major, minor = (ROOT / ".python-version").read_text().strip().split(".")[:2]
    return int(major), int(minor)


def _marker_env(py: tuple[int, int]) -> dict[str, str]:
    return {
        "sys_platform": "win32",
        "platform_system": "Windows",
        "platform_machine": "ARM64",
        "os_name": "nt",
        "python_version": f"{py[0]}.{py[1]}",
        "python_full_version": f"{py[0]}.{py[1]}.0",
        "platform_python_implementation": "CPython",
        "implementation_name": "cpython",
        "extra": "",
    }


def _supported_tags(py: tuple[int, int]) -> set[Tag]:
    return set(cpython_tags(py, platforms=["win_arm64"])) | set(
        compatible_tags(py, interpreter=f"cp{py[0]}{py[1]}", platforms=["win_arm64"])
    )


def _wheel_installs(filename: str, supported: set[Tag]) -> bool:
    _, _, _, tags = parse_wheel_filename(filename)
    return not tags.isdisjoint(supported)


def unavailable_on_win_arm64(lock: dict, py: tuple[int, int]) -> dict[str, list[str]]:
    """Map "extra X" / "group Y" of the root project to the locked packages it cannot install."""
    env = _marker_env(py)
    supported = _supported_tags(py)
    by_name = {p["name"]: p for p in lock["package"]}

    def applies(dep: dict) -> bool:
        marker = dep.get("marker")
        return marker is None or Marker(marker).evaluate(env)

    missing = set()
    for p in lock["package"]:
        source = p.get("source", {})
        if "editable" in source or "virtual" in source:
            continue  # the project itself, built from the checkout
        wheels = [w["url"].rsplit("/", 1)[-1] for w in p.get("wheels", [])]
        if any(_wheel_installs(w, supported) for w in wheels):
            continue
        if "sdist" in p and p["name"] in SDIST_BUILDS_ON_WIN_ARM64:
            continue
        missing.add(p["name"])

    def closure(deps: list[dict]) -> set[str]:
        seen: set[str] = set()
        stack = [d for d in deps if applies(d)]
        while stack:
            dep = stack.pop()
            name = dep["name"]
            pkg = by_name[name]
            for extra in dep.get("extra", []):
                stack.extend(
                    d for d in pkg.get("optional-dependencies", {}).get(extra, []) if applies(d)
                )
            if name in seen:
                continue
            seen.add(name)
            stack.extend(d for d in pkg.get("dependencies", []) if applies(d))
        return seen

    root = next(p for p in lock["package"] if "editable" in p.get("source", {}))
    out: dict[str, list[str]] = {}
    base = closure(root.get("dependencies", [])) & missing
    if base:
        out["base"] = sorted(base)
    for kind, table in (("extra", "optional-dependencies"), ("group", "dev-dependencies")):
        for name, deps in root.get(table, {}).items():
            bad = closure(deps) & missing
            if bad:
                out[f"{kind} {name}"] = sorted(bad)
    return out


def _ps_list(name: str) -> set[str]:
    m = re.search(rf"^\${name}\s*=\s*@\(([^)]*)\)", SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m, f"{name} not found in {SCRIPT.relative_to(ROOT)}"
    return set(re.findall(r'"([^"]+)"', m.group(1)))


@pytest.fixture(scope="module")
def derived() -> dict[str, list[str]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return unavailable_on_win_arm64(lock, _python_version())


def test_base_dependencies_install_on_win_arm64(derived: dict[str, list[str]]) -> None:
    assert "base" not in derived, (
        f"required dependencies without a win_arm64 wheel: {derived.get('base')}"
    )


def test_run_tests_arm64_exclusions_match_lock(derived: dict[str, list[str]]) -> None:
    want_extras = {k.split(" ", 1)[1] for k in derived if k.startswith("extra ")}
    want_groups = {k.split(" ", 1)[1] for k in derived if k.startswith("group ")}
    detail = "; ".join(f"{k}: {', '.join(v)}" for k, v in sorted(derived.items()))
    assert _ps_list("Arm64NoExtras") == want_extras, detail
    assert _ps_list("Arm64NoGroups") == want_groups, detail


def test_dev_group_installs_on_win_arm64(derived: dict[str, list[str]]) -> None:
    # The gates need pytest and the rest of the dev group: it may never be left out.
    assert "group dev" not in derived, derived["group dev"]
