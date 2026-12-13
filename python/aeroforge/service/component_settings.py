"""Component settings (Settings → Advanced → Components), kept where the component manager
keeps them.

The component manager (:mod:`aeroforge.components`) stores its download sources and the
update-check switch in its own store (``<store>/sources.json``), shared by every AeroForge home
on the computer and by ``aeroforge components``. Settings reads and writes that same document,
through the store's lock, so the CLI and Settings never disagree:

=========================  ==========================================================
Setting                    Stored as
=========================  ==========================================================
``update_checks``          ``updates``: ``"on"`` / ``"off"`` (absent: on)
``official_source``        a source entry with the official index URL
``sources``                every other source entry's URL (https only)
=========================  ==========================================================

Source ids are kept for URLs that already have one; a new URL gets ``source-<hash>``; the
official source keeps its well-known id. Keys the component manager may add later are kept as
written.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

__all__ = [
    "MAX_SOURCES",
    "ComponentSettings",
    "ComponentSnapshot",
    "components_root",
    "read_component_settings",
    "repair_component_settings",
    "write_component_settings",
]

#: Most additional sources (a user needs one or two mirrors; a bound keeps the file small).
MAX_SOURCES = 20
_MAX_URL = 2048
SOURCES_FILE = "sources.json"


def _official() -> tuple[str, str]:
    from aeroforge.components.distribution import OFFICIAL_INDEX_URL, OFFICIAL_SOURCE_ID

    return OFFICIAL_SOURCE_ID, OFFICIAL_INDEX_URL


def check_source_url(url: str) -> str:
    """``url`` if it is an index URL the component manager may fetch: ``https://`` with a host,
    no credentials, no fragment, no spaces or control characters, at most 2048 characters."""
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.fetch import require_https

    if len(url) > _MAX_URL:
        raise ValueError(f"a source address has at most {_MAX_URL} characters")
    if not url.isprintable() or any(c.isspace() for c in url):
        raise ValueError("a source address has no spaces or control characters")
    try:
        require_https(url)
    except ComponentError:
        raise ValueError("a source address must start with https:// and carry no user name "
                         "or password") from None
    parts = urllib.parse.urlsplit(url)
    try:
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise ValueError(f"{url!r} is not a valid address") from None
    if not host:
        raise ValueError(f"{url!r} has no host name")
    if parts.fragment or url.endswith("#"):
        raise ValueError("a source address has no #fragment")
    return url


class ComponentSettings(BaseModel):
    """What Settings → Components shows (see the module docstring for the storage)."""

    model_config = ConfigDict(extra="forbid")

    update_checks: bool = True
    """Whether the component manager contacts its sources to look for newer versions."""
    official_source: bool = False
    """Whether the official AeroForge source is one of the sources."""
    sources: list[str] = Field(default_factory=list, max_length=MAX_SOURCES)
    """Other sources: the https address of each one's signed index."""

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str]) -> list[str]:
        _, official = _official()
        seen: set[str] = set()
        for url in v:
            check_source_url(url)
            if url == official:
                raise ValueError("the official source is turned on with its own switch")
            if url in seen:
                raise ValueError(f"{url} is listed twice")
            seen.add(url)
        return v


def components_root() -> Path | None:
    """The component store this process uses (``None`` if it cannot be located)."""
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.store import default_root

    try:
        return default_root()
    except ComponentError:
        return None


@dataclass
class ComponentSnapshot:
    """The component settings as read: ``model`` (``None`` if they do not validate), the
    document as written (``None`` if absent), and problems addressed by setting key."""

    root: Path | None
    doc: dict[str, Any] | None
    model: ComponentSettings | None
    errors: list[dict[str, Any]] = field(default_factory=list)
    message: str | None = None
    stamp: tuple[int, int, int] | None = None

    def values(self) -> dict[str, Any]:
        """The values in force, or for an invalid document what is written (for display)."""
        if self.model is not None:
            return self.model.model_dump(mode="json")
        raw = _to_settings(self.doc or {}, lenient=True)
        return {**ComponentSettings().model_dump(mode="json"), **raw}


def _to_settings(doc: dict[str, Any], *, lenient: bool = False) -> dict[str, Any]:
    """``sources.json`` → the settings' shape (validated afterwards by the model)."""
    _, official = _official()
    out: dict[str, Any] = {}
    if "updates" in doc:
        u = doc["updates"]
        out["update_checks"] = {"on": True, "off": False}.get(u, u) if isinstance(u, str) else u
    srcs = doc.get("sources", [])
    if isinstance(srcs, list):
        urls = [s.get("url") if isinstance(s, dict) else s for s in srcs]
        out["official_source"] = official in urls
        out["sources"] = [u for u in urls if u != official
                          and (not lenient or isinstance(u, str))]
    else:
        out["sources"] = srcs
    return out


def _stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def read_component_settings(root: Path | None = None) -> ComponentSnapshot:
    """The component settings of the store at ``root`` (default: :func:`components_root`).
    Reads only; a missing store or file gives the defaults."""
    root = root if root is not None else components_root()
    if root is None:
        return ComponentSnapshot(None, None, ComponentSettings(), [], None)
    path = root / SOURCES_FILE
    stamp = _stamp(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ComponentSnapshot(root, None, ComponentSettings(), stamp=stamp)
    except (OSError, UnicodeDecodeError) as e:
        msg = f"the component sources cannot be read ({getattr(e, 'strerror', None) or e})"
        return ComponentSnapshot(root, None, None,
                                 [{"field": "components", "label": "Components",
                                   "message": msg}], msg, stamp)
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        msg = "the component sources are not valid JSON"
        return ComponentSnapshot(root, None, None,
                                 [{"field": "components", "label": "Components",
                                   "message": msg}], msg, stamp)
    if not isinstance(doc, dict):
        msg = "the component sources are not an object"
        return ComponentSnapshot(root, None, None,
                                 [{"field": "components", "label": "Components",
                                   "message": msg}], msg, stamp)
    values = _to_settings(doc)
    errs = validate_component_settings(values)
    if errs:
        return ComponentSnapshot(root, doc, None, errs,
                                 "; ".join(f"{x['field']}: {x['message']}" for x in errs), stamp)
    model = ComponentSettings.model_validate(values)
    return ComponentSnapshot(root, doc, model, stamp=stamp)


def validate_component_settings(values: dict[str, Any]) -> list[dict[str, Any]]:
    """Problems of ``values`` (the settings' shape) addressed by setting key; ``[]`` if valid."""
    from aeroforge.service.settings_schema import field_by_key, pydantic_message

    try:
        ComponentSettings.model_validate(values)
    except ValidationError as e:
        out = []
        for err in e.errors(include_url=False, include_context=False, include_input=False):
            loc = [str(p) for p in err.get("loc", ()) if isinstance(p, str)]
            key = "components." + (loc[0] if loc else "sources")
            f = field_by_key(key)
            out.append({"field": key, "label": f.label if f else key,
                        "message": pydantic_message(f, dict(err))})
        return out
    return []


def _source_id(url: str, taken: set[str]) -> str:
    base = "source-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    sid, n = base, 1
    while sid in taken:
        n += 1
        sid = f"{base}-{n}"
    return sid


def merged_document(doc: dict[str, Any] | None, settings: ComponentSettings) -> dict[str, Any]:
    """``doc`` (``sources.json``) with ``settings`` applied; other keys kept."""
    official_id, official = _official()
    out = copy.deepcopy(doc) if isinstance(doc, dict) else {}
    old_sources = out.get("sources")
    old: list[Any] = old_sources if isinstance(old_sources, list) else []
    ids = {s["url"]: s["id"] for s in old
           if isinstance(s, dict) and isinstance(s.get("url"), str) and isinstance(s.get("id"), str)}
    taken = set(ids.values()) | {official_id}
    sources: list[dict[str, str]] = []
    if settings.official_source:
        sources.append({"id": ids.get(official, official_id), "url": official})
    for url in settings.sources:
        sid = ids.get(url)
        if sid is None or sid == official_id:
            sid = _source_id(url, taken)
        taken.add(sid)
        sources.append({"id": sid, "url": url})
    out["sources"] = sources
    out["updates"] = "on" if settings.update_checks else "off"
    return out


def write_component_settings(root: Path, settings: ComponentSettings, *,
                             lock_held: bool = False) -> None:
    """Write ``settings`` into the store at ``root`` under the store's lock (the same lock as
    ``aeroforge components sources …``; ``lock_held``: the caller holds it), keeping keys
    Settings does not manage. A document that is not a JSON object is kept as a copy
    (``sources.json.invalid-<UTC time>``) before it is replaced."""
    from aeroforge.components.store import Store, atomic_write_bytes, atomic_write_json

    store = Store(root)
    with contextlib.nullcontext() if lock_held else store.locked():
        path = store.p(SOURCES_FILE)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = None
        doc: Any = None
        if raw is not None:
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                doc = None
            if not isinstance(doc, dict):
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                atomic_write_bytes(path.with_name(f"{SOURCES_FILE}.invalid-{stamp}"), raw)
                doc = None
        atomic_write_json(path, merged_document(doc, settings))


def repair_component_settings(snap: ComponentSnapshot) -> tuple[ComponentSettings, list[str]]:
    """The valid part of an invalid document, and the keys dropped: a switch that is not on or
    off goes back to its default, and each source address that is not allowed is removed."""
    raw = _to_settings(snap.doc or {}, lenient=False) if snap.doc is not None else {}
    dropped: list[str] = []
    out: dict[str, Any] = {}
    for k in ("update_checks", "official_source"):
        if k in raw:
            if isinstance(raw[k], bool):
                out[k] = raw[k]
            else:
                dropped.append(f"components.{k}")
    keep: list[str] = []
    if isinstance(raw.get("sources"), list):
        for u in raw["sources"]:
            try:
                ok = isinstance(u, str) and check_source_url(u) == u
            except ValueError:
                ok = False
            if ok and u not in keep and len(keep) < MAX_SOURCES:
                keep.append(u)
            else:
                dropped.append("components.sources")
    elif "sources" in raw:
        dropped.append("components.sources")
    out["sources"] = keep
    return ComponentSettings.model_validate(out), sorted(set(dropped))
