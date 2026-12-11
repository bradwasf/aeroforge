"""SemVer 2.0.0 parsing, precedence and simple range matching.

Precedence follows semver.org §11 (build metadata is ignored). AeroForge orders components by
``(version, revision)``; the packaging ``revision`` is an integer kept outside the SemVer
string (design §3).

Ranges are comma-separated comparator lists, all of which must hold: ``>=1.2.0,<2.0.0``,
``==6.99.0``, ``!=1.0.0`` or ``*`` (any). A bare version means ``==``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

from aeroforge.components.errors import ManifestError

__all__ = ["Version", "matches", "parse_range"]

_SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_COMPARATOR = re.compile(r"^(>=|<=|==|!=|>|<)?\s*(\S+)$")


@total_ordering
@dataclass(frozen=True)
class Version:
    """A SemVer 2.0.0 version (the regular expression is the one published on semver.org)."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: str = ""

    @classmethod
    def parse(cls, text: str) -> Version:
        m = _SEMVER.match(text) if isinstance(text, str) else None
        if m is None:
            raise ManifestError(f"not a SemVer 2.0.0 version: {text!r}")
        pre = tuple(m.group(4).split(".")) if m.group(4) else ()
        return cls(int(m.group(1)), int(m.group(2)), int(m.group(3)), pre, m.group(5) or "")

    def __str__(self) -> str:
        s = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            s += "-" + ".".join(self.prerelease)
        if self.build:
            s += "+" + self.build
        return s

    def _key(self) -> tuple[object, ...]:
        # A version without prerelease has higher precedence than one with (semver §11.3).
        if not self.prerelease:
            pre: tuple[object, ...] = (1,)
        else:
            parts: list[tuple[int, int, str]] = []
            for ident in self.prerelease:
                # numeric identifiers sort below alphanumeric ones (§11.4.3)
                parts.append((0, int(ident), "") if ident.isdigit() else (1, 0, ident))
            pre = (0, tuple(parts))
        return (self.major, self.minor, self.patch, pre)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __lt__(self, other: Version) -> bool:
        a, b = self._key(), other._key()
        if a[:3] != b[:3]:
            return a[:3] < b[:3]
        pa, pb = a[3], b[3]
        if pa[0] != pb[0]:  # release (1) vs prerelease (0)
            return pa[0] < pb[0]
        if pa[0] == 1:
            return False
        # compare identifier lists; a shorter list sorts first when all shared fields are equal
        return pa[1] < pb[1]  # type: ignore[index,operator]


def parse_range(spec: str) -> list[tuple[str, Version]]:
    """Parse a range expression into ``[(operator, version), ...]`` (empty list = any)."""
    spec = (spec or "").strip()
    if spec in ("", "*"):
        return []
    out: list[tuple[str, Version]] = []
    for part in spec.split(","):
        m = _COMPARATOR.match(part.strip())
        if m is None:
            raise ManifestError(f"invalid version range {spec!r}")
        out.append((m.group(1) or "==", Version.parse(m.group(2))))
    return out


def matches(version: Version | str, spec: str) -> bool:
    """True if ``version`` satisfies every comparator in ``spec``."""
    v = Version.parse(version) if isinstance(version, str) else version
    for op, ref in parse_range(spec):
        ok = {
            "==": v == ref,
            "!=": v != ref,
            ">=": v >= ref,
            "<=": v <= ref,
            ">": v > ref,
            "<": v < ref,
        }[op]
        if not ok:
            return False
    return True
