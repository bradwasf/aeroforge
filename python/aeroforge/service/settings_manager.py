"""Reading and changing settings: validation, compare-and-swap, authority, audit.

:class:`SettingsManager` is the one place that turns the settings file into effective values
and applies changes to it. :class:`~aeroforge.service.service.AeroForgeService` wraps it
(``get_settings`` / ``apply_settings``) after checking that the caller is a verified human
session; nothing here is reachable from an agent tool.

**Fail soft for people, fail closed for agents.** A section that does not validate (or a file
that is not JSON) never stops the app: its defaults are used and the problem is reported in
``errors`` so Settings can show and repair it. Callers that act for AI agents check
:meth:`SettingsManager.section_error` and refuse while the section they depend on is invalid
(the defaults could be looser than what the user wrote).

**A change** is a mapping ``{key: value}`` over the registry
(:mod:`aeroforge.service.settings_schema`). It is checked in this order, and nothing is written
unless every check passes:

1. every key is known (``unknown_setting``);
2. every value has the right JSON type, then the merged section validates against its model
   (``invalid_settings``; every error names a key);
3. ``expected``: for each key the client last saw a value for, the stored value is still that
   value (``settings_conflict``; edits to different keys never conflict);
4. a change that loosens an ``agent_limit`` field needs ``confirm_loosen``
   (``confirmation_required``, listing each loosening and its consequence);
5. the whole batch is written in one locked read-modify-write of the file
   (:class:`~aeroforge.service.config_file.ConfigFile`); changes to ``agent_limit`` fields are
   appended to ``<home>/settings-audit.jsonl``.

**Repairing an invalid section** (``repair``): instead of resetting a whole section, the keys
that do not validate (unknown keys, values of the wrong type or out of range) are dropped and
every other key is kept. It goes through the same checks: as with any write over an invalid
section, every AI agent limit in it applies again, so each one needs ``confirm_loosen``; the
dropped keys are written to the audit log; the old bytes are kept as an ``invalid-*`` copy.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from aeroforge.project.fsutil import append_line
from aeroforge.service.component_settings import (
    ComponentSettings,
    ComponentSnapshot,
    components_root,
    read_component_settings,
    repair_component_settings,
    validate_component_settings,
    write_component_settings,
)
from aeroforge.service.config_file import ConfigFile, ConfigSnapshot
from aeroforge.service.errors import ConflictError, InvalidRequestError
from aeroforge.service.secret_store import (
    CUSTOM_ENDPOINT_KEY,
    SecretStore,
    endpoint_origin,
    valid_api_key,
)
from aeroforge.service.settings_schema import (
    SECTIONS,
    SettingField,
    consequence,
    field_by_key,
    fields,
    pydantic_message,
    section_titles,
    type_error,
)

__all__ = [
    "AUDIT_NAME",
    "CONFIG_SECTIONS",
    "ConfirmationRequiredError",
    "InvalidSettingsError",
    "SettingsConflictError",
    "SettingsManager",
    "UnknownSettingError",
]

SCHEMA_VERSION = 1
AUDIT_NAME = "settings-audit.jsonl"
#: Config sections the registry writes, and the effect of an invalid one.
CONFIG_SECTIONS: dict[str, str] = {
    "execution": "AI agents cannot run analyses until this is repaired; your own runs use "
                 "the default run limits.",
    "agent": "AI agents cannot start until this is repaired.",
    "assistant": "The assistant uses its default preferences until this is repaired.",
    "imports": "AI agents cannot import geometry until this is repaired; your own imports "
               "use the default limits.",
    "ui": "The default display preferences are used until this is repaired.",
}
#: The component store's settings (not in the settings file), and the effect of invalid ones.
COMPONENTS_SECTION = "components"
COMPONENTS_EFFECT = ("The component manager cannot use its sources until this is repaired; "
                     "installed components keep working.")


class UnknownSettingError(InvalidRequestError):
    code = "unknown_setting"


class InvalidSettingsError(InvalidRequestError):
    code = "invalid_settings"


class SettingsConflictError(ConflictError):
    code = "settings_conflict"


class ConfirmationRequiredError(ConflictError):
    code = "confirmation_required"


def _models() -> dict[str, type[BaseModel]]:
    from aeroforge.ai.config import AssistantConfig
    from aeroforge.service.settings import ExecutionSettings, ImportSettings, UiSettings
    from aeroforge.service.tools import AgentPermissions

    return {"execution": ExecutionSettings, "agent": AgentPermissions,
            "assistant": AssistantConfig, "imports": ImportSettings, "ui": UiSettings}


def _get(d: Any, path: Iterable[str]) -> tuple[bool, Any]:
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return False, None
        d = d[p]
    return True, d


def _set(d: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    for p in path[:-1]:
        nxt = d.get(p)
        if not isinstance(nxt, dict):
            nxt = d[p] = {}
        d = nxt
    d[path[-1]] = value


def _delete(d: dict[str, Any], path: tuple[str, ...]) -> None:
    """Remove ``path``, then every parent left empty."""
    stack = []
    for p in path[:-1]:
        nxt = d.get(p)
        if not isinstance(nxt, dict):
            return
        stack.append((d, p))
        d = nxt
    d.pop(path[-1], None)
    for parent, key in reversed(stack):
        if parent[key] == {}:
            parent.pop(key)


@dataclass
class ParsedSection:
    name: str
    raw: Any
    model: BaseModel | None
    """The validated section, or ``None`` if it does not validate."""
    errors: list[dict[str, Any]] = field(default_factory=list)
    """``[{"field", "message"}]`` when invalid."""
    message: str | None = None


@dataclass
class Parsed:
    snap: ConfigSnapshot
    sections: dict[str, ParsedSection]
    components: ComponentSnapshot | None = None
    """The component store's settings (read on demand: they live in their own file)."""


@dataclass
class ApplyResult:
    changed: list[str]
    """Keys whose value changed (the secret's key when it was set or removed)."""
    would_be: Parsed | None
    """``dry_run`` only: the state the change would produce."""
    repaired: dict[str, list[str]] = field(default_factory=dict)
    """``repair`` only: per section, the keys that were dropped."""


@dataclass
class _ComponentChange:
    root: Path
    new: ComponentSettings | None
    """What to write (``None``: nothing changes)."""
    changed: list[str]
    after: ComponentSnapshot
    dropped: list[str] | None
    """``repair`` only: the keys dropped."""


#: Most rounds of dropping invalid keys (a model-level check runs only once the fields pass).
_REPAIR_ROUNDS = 16


def _drop_path(d: Any, loc: tuple[Any, ...]) -> tuple[Any, ...] | None:
    """Remove the deepest existing element of ``loc`` from ``d`` (a key of an object, or an
    item of a list); return the path removed, or ``None`` if nothing could be."""
    parents: list[tuple[Any, Any]] = []
    cur = d
    for p in loc:
        if isinstance(cur, dict) and isinstance(p, str) and p in cur:
            parents.append((cur, p))
            cur = cur[p]
        elif isinstance(cur, list) and isinstance(p, int) and 0 <= p < len(cur):
            parents.append((cur, p))
            cur = cur[p]
        else:
            break
    if not parents:
        return None
    container, key = parents[-1]
    del container[key]
    return tuple(k for _, k in parents)


def _repair_section(name: str, raw: Any) -> tuple[Any, list[str]]:
    """``raw`` without the keys (or list items) that stop section ``name`` from validating, and
    the dotted paths dropped. A section that is not an object is dropped whole (``None``). What
    cannot be addressed to a key (a check of the whole section) is left for validation to
    report."""
    if not isinstance(raw, dict):
        return None, [name]
    model_cls = _models()[name]
    data: Any = copy.deepcopy(raw)
    dropped: list[str] = []
    for _ in range(_REPAIR_ROUNDS):
        try:
            if name == "assistant":
                from aeroforge.ai.config import migrate

                data = migrate(data)
            model_cls.model_validate(data)
            break
        except ValidationError as e:
            progress = False
            # reverse order: a deeper path before its parent, and a later list item before an
            # earlier one, so removing one never shifts the index of another
            locs = {tuple(err.get("loc", ())) for err in e.errors(include_url=False)}
            for loc in sorted(locs, reverse=True, key=lambda loc: [
                    (1, x) if isinstance(x, int) else (0, str(x)) for x in loc]):
                gone = _drop_path(data, loc)
                if gone is not None:
                    dropped.append(".".join([name, *(str(x) for x in gone)]))
                    progress = True
            if not progress:
                break
        except (ValueError, TypeError, InvalidRequestError):
            break
    return data, dropped


def _parse_section(name: str, raw: Any, file_error: str | None,
                   changed: Iterable[str] = ()) -> ParsedSection:
    model_cls = _models()[name]
    if file_error:
        return ParsedSection(name, None, None, [], file_error)
    if raw is None:
        return ParsedSection(name, None, model_cls())
    if not isinstance(raw, dict):
        return ParsedSection(name, raw, None, [], f"the {name!r} section is not an object")
    data: Any = raw
    try:
        if name == "assistant":
            from aeroforge.ai.config import migrate

            data = migrate(raw)
        return ParsedSection(name, raw, model_cls.model_validate(data))
    except ValidationError as e:
        errs = _field_errors(name, e, changed)
        return ParsedSection(name, raw, None, errs, "; ".join(
            f"{x['field']}: {x['message']}" for x in errs))
    except (ValueError, TypeError) as e:
        msg = getattr(e, "message", None) or str(e)
        return ParsedSection(name, raw, None, [{"field": name, "message": msg}], msg)


def _field_errors(section: str, e: ValidationError, changed: Iterable[str],
                  ) -> list[dict[str, Any]]:
    """Pydantic errors of ``section`` as ``[{"field", "label", "message"}]``, each addressed
    to the closest registry key."""
    changed = list(changed)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for err in e.errors(include_url=False, include_context=False, include_input=False):
        parts = [section] + [str(p) for p in err.get("loc", ()) if isinstance(p, str)]
        key = ".".join(parts)
        f = field_by_key(key)
        while f is None and len(parts) > 1:
            # a model-level error (e.g. custom endpoint) or a list item: the nearest field
            prefix = ".".join(parts) + "."
            cand = [k for k in changed if k.startswith(prefix)] or [
                g.key for g in fields() if g.key.startswith(prefix)]
            if cand:
                f = field_by_key(cand[0])
                break
            parts.pop()
            f = field_by_key(".".join(parts))
        addr = f.key if f is not None else key
        msg = pydantic_message(f, err)
        if (addr, msg) in seen:
            continue
        seen.add((addr, msg))
        out.append({"field": addr, "label": f.label if f else addr, "message": msg})
    return out


def _clean_assistant(section: dict[str, Any]) -> None:
    """Drop empty preference objects the field-by-field writes leave behind."""
    custom = section.get("custom")
    if isinstance(custom, dict):
        for k in [k for k, v in custom.items() if v is None]:
            custom.pop(k)
        if not custom:
            section.pop("custom")
    provs = section.get("providers")
    if isinstance(provs, dict):
        for pid in list(provs):
            ps = provs[pid]
            if isinstance(ps, dict):
                for k in [k for k, v in ps.items() if v is None]:
                    ps.pop(k)
                if not ps:
                    provs.pop(pid)
        if not provs:
            section.pop("providers")
    if section.get("limits") == {}:
        section.pop("limits")


class SettingsManager:
    """Effective settings of one home, and the only writer of them (see the module docs)."""

    def __init__(self, home: Path, secrets: SecretStore, *,
                 workers_override: int | None = None,
                 components_dir: Path | None = None) -> None:
        self.home = Path(home)
        self.config = ConfigFile(self.home)
        self.secrets = secrets
        self.workers_override = workers_override
        self._components_dir = None if components_dir is None else Path(components_dir)
        self.audit_file = self.home / AUDIT_NAME
        self._parsed: Parsed | None = None

    # =====================================================================================
    # reading
    # =====================================================================================
    def parsed(self, snap: ConfigSnapshot | None = None) -> Parsed:
        """Every section of the current file, validated (cached per file revision)."""
        snap = snap if snap is not None else self.config.read()
        cached = self._parsed
        if cached is not None and cached.snap is snap:
            return cached
        sections = {n: _parse_section(n, snap.doc.get(n), snap.error) for n in CONFIG_SECTIONS}
        p = Parsed(snap, sections)
        self._parsed = p
        return p

    def components_dir(self) -> Path | None:
        """The component store whose settings Settings shows (``None``: it cannot be
        located on this computer)."""
        return self._components_dir if self._components_dir is not None else components_root()

    def components(self) -> ComponentSnapshot:
        return read_component_settings(self.components_dir())

    def _with_components(self, p: Parsed) -> Parsed:
        return p if p.components is not None else dataclasses.replace(
            p, components=self.components())

    def section(self, name: str) -> BaseModel:
        """The section's model: the stored values, or the defaults if it is invalid."""
        s = self.parsed().sections[name]
        return s.model if s.model is not None else _models()[name]()

    def section_error(self, name: str) -> str | None:
        """Why section ``name`` cannot be used (``None``: it can)."""
        return self.parsed().sections[name].message

    def value(self, f: SettingField, parsed: Parsed | None = None) -> Any:
        """The stored (effective) value of ``f``: the value in force, or for an invalid
        section the value written in the file (default if absent), for display."""
        if f.storage[0] == "secret":
            return self.secret_state(parsed)
        if f.storage[0] == "components":
            comp = parsed.components if parsed is not None and parsed.components is not None \
                else self.components()
            return copy.deepcopy(comp.values().get(f.storage[1], f.default))
        p = parsed or self.parsed()
        sec = p.sections[f.storage[1]]
        if sec.model is not None:
            return _model_value(sec.model, f)
        found, v = _get(sec.raw, f.path)
        return copy.deepcopy(v) if found else f.default

    def values(self, parsed: Parsed | None = None) -> dict[str, Any]:
        p = self._with_components(parsed or self.parsed())
        return {f.key: self.value(f, p) for f in fields()}

    def secret_state(self, parsed: Parsed | None = None) -> dict[str, Any]:
        origin = endpoint_origin(self._custom_url(parsed or self.parsed()))
        return self.secrets.describe(CUSTOM_ENDPOINT_KEY, origin)

    @staticmethod
    def _custom_url(p: Parsed) -> str | None:
        sec = p.sections["assistant"]
        custom = getattr(sec.model, "custom", None) if sec.model is not None else None
        return None if custom is None else str(custom.base_url)

    def custom_api_key(self, base_url: str | None) -> str | None:
        """The saved key of the custom endpoint, only if it was saved for ``base_url``'s
        origin (scheme, host and port)."""
        return self.secrets.key_for(CUSTOM_ENDPOINT_KEY, endpoint_origin(base_url))

    def errors(self, parsed: Parsed | None = None) -> list[dict[str, Any]]:
        p = parsed or self.parsed()
        out: list[dict[str, Any]] = []
        if p.snap.error:
            out.append({"section": "file", "message": f"{p.snap.error[0].upper()}"
                        f"{p.snap.error[1:]}.", "fields": [],
                        "effect": "Every setting uses its default and AI agents cannot run "
                                  "until the settings are saved again; the unreadable file "
                                  "is kept as a copy when that happens."})
            return out
        for name, s in p.sections.items():
            if s.message is not None:
                out.append({"section": name, "message": s.message, "fields": s.errors,
                            "effect": CONFIG_SECTIONS[name]})
        comp = self._with_components(p).components
        assert comp is not None
        if comp.message is not None:
            out.append({"section": COMPONENTS_SECTION, "message": comp.message,
                        "fields": comp.errors, "effect": COMPONENTS_EFFECT})
        return out

    def revision(self, parsed: Parsed | None = None) -> str:
        p = self._with_components(parsed or self.parsed())
        comp = p.components.stamp if p.components is not None else None
        h = hashlib.sha256(f"{p.snap.revision}\0{self.secrets.stamp(CUSTOM_ENDPOINT_KEY)}"
                           f"\0{comp}".encode()).hexdigest()
        return f"sha256:{h}"

    def describe(self, parsed: Parsed | None = None) -> dict[str, Any]:
        """The registry, the values and the problems: the new part of ``GET /api/settings``."""
        p = self._with_components(parsed or self.parsed())
        by_section: dict[str, list[dict[str, Any]]] = {s.id: [] for s in SECTIONS}
        for f in fields():
            by_section[f.section].append(f.describe())
        overrides: dict[str, Any] = {}
        if self.workers_override is not None:
            overrides["execution.max_workers"] = {"value": self.workers_override,
                                                  "source": "--workers"}
        return {
            "schema_version": SCHEMA_VERSION,
            "revision": self.revision(p),
            "sections": [{"id": s.id, "level": s.level, "title": s.title,
                          "description": s.description, "fields": by_section[s.id]}
                         for s in SECTIONS],
            "values": self.values(p),
            "overrides": overrides,
            "errors": self.errors(p),
        }

    # =====================================================================================
    # writing
    # =====================================================================================
    def apply(
        self,
        changes: Mapping[str, Any],
        *,
        actor: str,
        expected: Mapping[str, Any] | None = None,
        confirm_loosen: bool = False,
        dry_run: bool = False,
        reset: Iterable[str] = (),
        repair: Iterable[str] = (),
    ) -> ApplyResult:
        """Validate and write ``changes`` (see the module docstring for the order of checks).

        ``reset`` lists keys (back to their defaults) or whole config sections (``"agent"``:
        every key of it). ``repair`` lists config sections whose invalid keys are dropped and
        valid keys kept (see the module docstring). Returns the keys whose value changed
        (and, for ``dry_run``, the would-be state). The caller has already checked that
        ``actor`` is a verified human session."""
        changes = dict(changes)
        expected = dict(expected or {})
        reset = list(reset)
        repair = list(dict.fromkeys(repair))
        unknown = [k for k in [*changes, *expected] if field_by_key(k) is None]
        sections = (*CONFIG_SECTIONS, COMPONENTS_SECTION)
        unknown += [k for k in reset if field_by_key(k) is None and k not in sections]
        unknown += [k for k in repair if k not in sections]
        if unknown:
            raise UnknownSettingError(
                f"unknown setting{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)}",
                details={"fields": [{"field": k, "message": "This is not a known setting."}
                                    for k in unknown]})
        bad = []
        for k, v in changes.items():
            f = field_by_key(k)
            assert f is not None
            msg = type_error(f, v)
            if msg is None and f.type == "secret" and v is not None and not valid_api_key(v):
                msg = ("The API key has an invalid format (it must be one line of printable "
                       "characters without spaces).")
            if msg is not None:
                bad.append({"field": k, "label": f.label, "message": msg,
                            **({} if f.type == "secret" else {"value": v})})
        if bad:
            raise InvalidSettingsError(_count(bad), details={"fields": bad})

        # the component store's settings live in their own file, under its own lock (held
        # from the compare-and-swap to the write); the rest goes to the settings file
        def is_comp(k: str) -> bool:
            f = field_by_key(k)
            return f is not None and f.storage[0] == "components"

        comp_changes = {k: v for k, v in changes.items() if is_comp(k)}
        comp_expected = {k: v for k, v in expected.items() if is_comp(k)}
        comp_reset = [k for k in reset if k == COMPONENTS_SECTION or is_comp(k)]
        comp_repair = COMPONENTS_SECTION in repair
        changes = {k: v for k, v in changes.items() if k not in comp_changes}
        expected = {k: v for k, v in expected.items() if k not in comp_expected}
        reset = [k for k in reset if k not in comp_reset]
        repair = [k for k in repair if k != COMPONENTS_SECTION]
        comp = self._components_change(comp_changes, comp_expected, comp_reset, comp_repair)
        locked = comp is not None and not dry_run and (
            comp.new is not None or (bool(comp_expected) and comp.root.exists()))
        if comp is None or not locked:
            return self._write_config(changes, expected, reset, repair, actor=actor,
                                      confirm_loosen=confirm_loosen, dry_run=dry_run, comp=comp)
        # A batch that writes component settings holds the store's lock (the same lock as the
        # component manager's own writes) around the whole save: the component values are
        # checked again under it (compare-and-swap) before the settings file's transaction
        # starts, and written after it, so a conflict on either side saves nothing. An invalid
        # change never got here, so it never creates the store. Lock order: store, then file.
        from aeroforge.components.store import Store

        with Store(comp.root).locked():
            again = self._component_values(comp.root, comp_changes, comp_expected,
                                           comp_reset, comp_repair)
            res = self._write_config(changes, expected, reset, repair, actor=actor,
                                     confirm_loosen=confirm_loosen, dry_run=False, comp=again)
            if again.new is not None:
                write_component_settings(comp.root, again.new, lock_held=True)
        return res

    def _components_change(self, changes: dict[str, Any], expected: dict[str, Any],
                           reset: list[str], repair: bool) -> _ComponentChange | None:
        """Check a change of the component settings (types are already checked) and what it
        would write; ``None`` if the batch has none."""
        if not (changes or expected or reset or repair):
            return None
        root = self.components_dir()
        if root is None:
            keys = [*changes, *reset] or [COMPONENTS_SECTION]
            raise InvalidSettingsError(
                "The component store cannot be located on this computer.",
                details={"fields": [{"field": k, "message": "The component store cannot be "
                                     "located on this computer."} for k in keys]})
        return self._component_values(root, changes, expected, reset, repair)

    def _component_values(self, root: Path, changes: dict[str, Any], expected: dict[str, Any],
                          reset: list[str], repair: bool) -> _ComponentChange:
        snap = read_component_settings(root)
        cur = snap.values()
        conflicts = []
        for k, want in expected.items():
            f = field_by_key(k)
            assert f is not None
            have = cur.get(f.storage[1], f.default)
            if not _same(have, want):
                conflicts.append({"field": k, "label": f.label, "expected": want,
                                  "current": have})
        if conflicts:
            raise SettingsConflictError(
                "settings changed since they were loaded: "
                + ", ".join(c["label"] for c in conflicts), details={"fields": conflicts})
        dropped: list[str] | None = None
        if repair:
            if snap.model is None:
                fixed, dropped = repair_component_settings(snap)
                new = fixed.model_dump(mode="json")
            else:
                new, dropped = dict(cur), []
        elif COMPONENTS_SECTION in reset:
            new = ComponentSettings().model_dump(mode="json")
        else:
            new = dict(cur)
        for k in reset:
            f = field_by_key(k)
            if f is not None:
                new[f.storage[1]] = copy.deepcopy(f.default)
        for k, v in changes.items():
            f = field_by_key(k)
            assert f is not None
            new[f.storage[1]] = copy.deepcopy(v)
        errs = validate_component_settings(new)
        if errs:
            raise InvalidSettingsError(_count(errs), details={"fields": errs})
        model = ComponentSettings.model_validate(new)
        after = model.model_dump(mode="json")
        changed = [f.key for f in fields() if f.storage[0] == "components"
                   and not _same(cur.get(f.storage[1]), after[f.storage[1]])]
        # writing over invalid component settings repairs them, even with equal values
        write = bool(changed) or (snap.message is not None and bool(changes or reset or repair))
        return _ComponentChange(root, model if write else None, changed,
                                ComponentSnapshot(root, snap.doc, model), dropped)

    def _write_config(self, changes: dict[str, Any], expected: dict[str, Any],
                      reset: list[str], repair: list[str], *, actor: str, confirm_loosen: bool,
                      dry_run: bool, comp: _ComponentChange | None) -> ApplyResult:
        """Steps 2 to 5 for the settings file (see :meth:`apply`)."""
        with self.config.transaction() as txn:
            before = self.parsed(txn.before)
            # --- 3. compare-and-swap, per key ----------------------------------------------
            conflicts = []
            for k, want in expected.items():
                f = field_by_key(k)
                assert f is not None
                if f.type == "secret":
                    continue
                cur = self.value(f, before)
                if not _same(cur, want):
                    conflicts.append({"field": k, "label": f.label, "expected": want,
                                      "current": cur})
            if conflicts:
                raise SettingsConflictError(
                    "settings changed since they were loaded: "
                    + ", ".join(c["label"] for c in conflicts),
                    details={"fields": conflicts})
            # --- 2. build and validate the new sections ------------------------------------
            new_doc = copy.deepcopy(txn.before.doc)
            touched: set[str] = set()
            invalid_replaced = False
            if repair and txn.before.error is not None:
                raise InvalidSettingsError(
                    "The settings file cannot be read as a whole, so no field of it can be "
                    "kept; reset the settings instead.",
                    details={"fields": [{"field": k, "label": section_titles().get(k, k),
                                         "message": "The settings file cannot be read."}
                                        for k in repair]})
            repaired: dict[str, list[str]] = {}
            for k in repair:
                if before.sections[k].message is None:
                    continue  # nothing to repair
                touched.add(k)
                fixed, gone = _repair_section(k, new_doc.get(k))
                repaired[k] = gone
                if fixed is None:
                    new_doc.pop(k, None)
                else:
                    new_doc[k] = fixed
            for k in reset:
                if k in CONFIG_SECTIONS:
                    touched.add(k)
                    new_doc.pop(k, None)
            for k in [*reset, *changes]:
                f = field_by_key(k)
                if f is not None and f.config_section is not None:
                    touched.add(f.config_section)
            for name in touched:
                raw = new_doc.get(name)
                if not isinstance(raw, dict):
                    raw = {}
                elif name == "assistant":
                    from aeroforge.ai.config import migrate

                    try:
                        raw = migrate(raw)
                    except (ValueError, TypeError):
                        pass  # kept as written: validation names the problem
                new_doc[name] = copy.deepcopy(raw)
                if before.sections[name].message is not None and before.snap.error is None:
                    invalid_replaced = True
            for k in reset:
                f = field_by_key(k)
                if f is not None and f.config_section is not None:
                    _delete(new_doc[f.config_section], f.path)
            for k, v in changes.items():
                f = field_by_key(k)
                assert f is not None
                if f.config_section is None:
                    continue
                if v is None and f.default is None:
                    _delete(new_doc[f.config_section], f.path)
                else:
                    _set(new_doc[f.config_section], f.path, copy.deepcopy(v))
            if "assistant" in touched:
                _clean_assistant(new_doc["assistant"])
            for name in touched:
                if new_doc.get(name) == {}:
                    new_doc.pop(name)
            after = Parsed(ConfigSnapshot(doc=new_doc), {
                n: _parse_section(n, new_doc.get(n), None, list(changes))
                for n in CONFIG_SECTIONS})
            errs: list[dict[str, Any]] = []
            for name in sorted(touched):
                sec = after.sections[name]
                if sec.message is None:
                    continue
                errs += sec.errors or [
                    {"field": name, "label": section_titles().get(name, name),
                     "message": sec.message}]
            secret_change = "assistant.custom.api_key" in changes
            new_origin = endpoint_origin(self._custom_url(after))
            if secret_change and changes["assistant.custom.api_key"] is not None \
                    and new_origin is None:
                errs.append({"field": "assistant.custom.api_key", "label": "API key",
                             "message": "Set the server URL before saving its API key."})
            if errs:
                raise InvalidSettingsError(_count(errs), details={"fields": errs})
            # --- 4. loosening needs a confirmation ------------------------------------------
            looser: list[dict[str, Any]] = []
            audit: list[dict[str, Any]] = []
            changed_keys: list[str] = []
            for f in fields():
                if f.type == "secret":
                    if secret_change:
                        changed_keys.append(f.key)
                    continue
                if f.config_section not in touched:
                    continue
                old, new = self.value(f, before), self.value(f, after)
                # an invalid section kept AI agents from running, so writing over it, by any
                # route (a change, a reset or a repair), lets every limit in it apply again:
                # each one needs the confirmation, whatever its value
                blanket = before.sections[f.config_section].message is not None
                if _same(old, new) and not blanket:
                    continue
                if not _same(old, new):
                    changed_keys.append(f.key)
                if f.guard != "agent_limit":
                    continue
                loose = blanket or (not _same(old, new) and f.loosens(old, new))
                if not _same(old, new) or loose:
                    audit.append({"field": f.key, "old": old, "new": new, "loosened": loose})
                if loose:
                    looser.append({
                        "field": f.key, "label": f.label, "old": old, "new": new,
                        "consequence": (
                            "AI agents cannot run while these settings are invalid; saving "
                            "lets them run again with this value." if blanket
                            else consequence(f.key))})
            if looser and not confirm_loosen:
                raise ConfirmationRequiredError(
                    "raising AI agent limits needs your confirmation: "
                    + ", ".join(x["label"] for x in looser),
                    details={"fields": looser})
            # each dropped key is recorded once: on the entry of its field when it has one
            by_field = {e["field"]: e for e in audit}
            for section_name, gone in repaired.items():
                for k in gone:
                    entry = by_field.get(k)
                    if entry is None:
                        entry = {"field": k, "loosened": False}
                        audit.append(entry)
                    entry.update({"repair": section_name, "dropped": True})
            if comp is not None:
                changed_keys += comp.changed
                if comp.dropped is not None:
                    repaired[COMPONENTS_SECTION] = comp.dropped
            if dry_run:
                if comp is not None:
                    after.components = comp.after
                return ApplyResult(changed_keys, after, repaired)
            # --- 5. write once ---------------------------------------------------------------
            txn.doc = new_doc
            txn.keep_copy = invalid_replaced
            txn.force = bool(touched) and txn.before.error is not None
            if secret_change:
                v = changes["assistant.custom.api_key"]
                if v is None:
                    self.secrets.clear(CUSTOM_ENDPOINT_KEY)
                else:
                    assert new_origin is not None
                    self.secrets.set(CUSTOM_ENDPOINT_KEY, v, new_origin)
        if audit:
            self._audit(actor, audit, confirm_loosen)
        return ApplyResult(changed_keys, None, repaired)

    def set_consent(self, provider: str, install_id: str | None) -> None:
        """Record or withdraw a provider consent (the consent routes; not a registry field)."""
        from aeroforge.ai.config import AssistantConfig, migrate

        with self.config.transaction() as txn:
            raw = txn.doc.get("assistant")
            raw = migrate(raw) if isinstance(raw, dict) else {}
            provs = raw.setdefault("providers", {})
            entry = provs.setdefault(provider, {})
            entry["consent"] = install_id
            _clean_assistant(raw)
            try:
                AssistantConfig.model_validate(raw)
            except ValidationError as e:
                errs = _field_errors("assistant", e, ())
                raise InvalidSettingsError(_count(errs), details={"fields": errs}) from None
            if txn.before.doc.get("assistant") is not None and \
                    self.parsed(txn.before).sections["assistant"].message is not None:
                txn.keep_copy = True
            if raw:
                txn.doc["assistant"] = raw
            else:
                txn.doc.pop("assistant", None)

    def _audit(self, actor: str, entries: list[dict[str, Any]], confirmed: bool) -> None:
        line = json.dumps({"time": datetime.now(UTC).isoformat(timespec="seconds"),
                           "by": actor, "confirmed": confirmed, "changes": entries},
                          sort_keys=True, default=str)
        with self.config.locked():
            append_line(self.audit_file, line)

    def audit_entries(self) -> list[dict[str, Any]]:
        try:
            lines = self.audit_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out


def _model_value(model: BaseModel, f: SettingField) -> Any:
    obj: Any = model
    for p in f.path:
        if obj is None:
            return f.default
        if isinstance(obj, dict):
            obj = obj.get(p)
        else:
            obj = getattr(obj, p, None)
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    return copy.deepcopy(obj)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    return bool(a == b)


def _count(errs: list[dict[str, Any]]) -> str:
    n = len(errs)
    if n == 1:
        e = errs[0]
        return f"{e.get('label', e['field'])}: {e['message']}"
    return f"{n} settings are invalid"
