"""Analysis node types, node specs, the node execution context and result records."""

from __future__ import annotations

import base64
import builtins
import collections
import copy
import csv
import dataclasses
import dis
import enum
import functools
import hashlib
import importlib.machinery
import importlib.metadata
import json
import math
import operator
import os
import pathlib
import re
import site
import string
import struct
import sys
import sysconfig
import threading
import types
import warnings
import weakref
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol

from pydantic import BaseModel, ConfigDict
from pydantic_core import PydanticUndefined

from aeroforge.model import pointer as jp
from aeroforge.model.canonical import canonical_json
from aeroforge.portable.files import change_time_ns

from . import _native

__all__ = [
    "RUN_PROVENANCE",
    "Accuracy",
    "AnalysisNode",
    "CacheWarning",
    "ErrorInfo",
    "Fidelity",
    "NodeCancelledError",
    "NodeContext",
    "NodeLimits",
    "NodeSpec",
    "ProvenanceClass",
    "ResolvedSolver",
    "ResultRecord",
    "SolverIdentity",
    "SolverResolver",
    "SolverUnavailableError",
    "UndeclaredReadError",
    "ValidityFlag",
    "implementation_identity",
    "output_units",
]

ProvenanceClass = Literal[
    "ai_hypothesis",
    "analytical",
    "solver_output",
    "experimental_data",
    "validated",
    "human_approved",
]
#: Provenance classes a computation may claim. ``validated`` and ``human_approved`` are
#: assigned by review actions, never by running a node.
RUN_PROVENANCE: frozenset[str] = frozenset(
    {"ai_hypothesis", "analytical", "solver_output", "experimental_data"}
)
Fidelity = Literal["empirical", "low", "medium", "high"]

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
_TYPE_ID = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


class NodeCancelledError(Exception):
    """Raised inside a node by :meth:`NodeContext.check_cancelled` after cancel/timeout."""


class UndeclaredReadError(LookupError):
    """A node tried to read a model path outside its declared ``reads``."""


class SolverUnavailableError(RuntimeError):
    """No installed solver provides a required capability."""


# --- solver plumbing (adapters, ARCHITECTURE §4, plug in here) ---------------------------
@dataclass(frozen=True, slots=True)
class SolverIdentity:
    """Solver id and *detected* version; both enter the cache key."""

    id: str
    version: str


@dataclass(frozen=True, slots=True)
class ResolvedSolver:
    """A solver chosen for a node: its identity plus the adapter object handed to the node
    as ``ctx.solver`` (opaque to the graph)."""

    identity: SolverIdentity
    adapter: Any = None


class SolverResolver(Protocol):
    """Maps a capability (e.g. ``"aero.vlm"``) to an available solver.

    Implemented by the solver-adapter registry. Must raise :class:`SolverUnavailableError`
    if nothing installed provides the capability (or the preferred solver is missing).
    """

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver: ...


# --- result records ----------------------------------------------------------------------
class ValidityFlag(BaseModel):
    """A validity-domain check, e.g. ``Mach 0.62 exceeds adapter domain 0.5``."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    parameter: str
    value: float | None = None
    domain_min: float | None = None
    domain_max: float | None = None
    severity: Literal["info", "warning", "error"] = "warning"
    message: str


class Accuracy(BaseModel):
    """Error bars of one output (numerical error and model uncertainty), reported by the node via
    :meth:`NodeContext.report_accuracy`.

    Both magnitudes are **absolute half-widths in the output's SI unit** (for array outputs
    they bound every element). ``None`` means *unquantified* — never zero by default.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    numerical_error: float | None = None
    """Estimated bound on discretisation/iteration/truncation error; ``None``: unquantified."""
    numerical_error_method: str = ""
    """How it was estimated, e.g. ``"Richardson extrapolation, 3 panel densities"``."""
    model_uncertainty: float | None = None
    """Model-form uncertainty from benchmark statistics for this solver and regime."""
    model_uncertainty_source: str = ""
    """Benchmark set and statistic, e.g. ``"validation/benchmarks/… CL, 95th pct |error|"``."""
    validity: Literal["validated", "unvalidated"] = "unvalidated"
    """``validated`` only if the inputs lie inside a benchmark-validated domain."""
    validity_basis: str = ""


class ErrorInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: str
    message: str
    traceback: str = ""


class ResultRecord(BaseModel):
    """Persistent record of one node execution (successful or failed)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str
    """Cache key (SHA-256 of the canonical key document)."""
    node: str
    """Name of the graph node that produced the record."""
    node_type: str
    node_version: str
    status: Literal["ok", "failed"]
    outputs: dict[str, Any] | None = None
    """``produces`` model dumped to JSON (SI); ``None`` on failure."""
    units: dict[str, str]
    """SI unit per output path pattern (``/field``, ``/list/*/field``)."""
    provenance: ProvenanceClass
    fidelity: Fidelity
    solver: SolverIdentity | None = None
    input_hash: str
    """SHA-256 of the canonical JSON of the model slices read by the node."""
    inputs: dict[str, Any]
    """Key document: settings, read slices, upstream keys, seed (reproducibility)."""
    seed: int | None = None
    started_at: str
    wall_time_s: float
    warnings: list[str] = []
    validity: list[ValidityFlag] = []
    accuracy: dict[str, Accuracy] = {}
    """Error bars per output pointer (``/field`` or ``/list/*/field`` patterns of ``units``).
    Outputs without an entry have unquantified error and are unvalidated."""
    error: ErrorInfo | None = None
    uncacheable: str | None = None
    """Why the node is uncacheable (it always runs and its result is never reused), or None
    for a normal cacheable result."""


def output_units(produces: type[BaseModel]) -> dict[str, str]:
    """``{pointer pattern: unit}`` for every numeric leaf of an output model.

    Raises ``TypeError`` if a numeric leaf has no unit metadata.
    """
    schema = produces.model_json_schema(mode="serialization")
    defs = schema.get("$defs", {})
    out: dict[str, str] = {}
    missing: list[str] = []

    def walk(node: dict[str, Any], path: str, seen: frozenset[str]) -> None:
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            if name not in seen:
                walk(defs[name], path, seen | {name})
            return
        if "unit" in node:
            out[path] = node["unit"]
            return
        if node.get("type") in ("number", "integer"):
            missing.append(path or "/")
            return
        for b in node.get("anyOf", []) + node.get("oneOf", []):
            walk(b, path, seen)
        for k, v in node.get("properties", {}).items():
            walk(v, f"{path}/{k}", seen)
        for v in node.get("patternProperties", {}).values():
            walk(v, f"{path}/*", seen)
        if isinstance(node.get("additionalProperties"), dict):
            walk(node["additionalProperties"], f"{path}/*", seen)
        for i, v in enumerate(node.get("prefixItems", [])):
            walk(v, f"{path}/{i}", seen)
        if isinstance(node.get("items"), dict):
            walk(node["items"], f"{path}/*", seen)

    walk(schema, "", frozenset())
    if missing:
        raise TypeError(f"{produces.__name__}: numeric outputs without unit metadata: {missing}")
    return out


# --- node types --------------------------------------------------------------------------
_TYPE_ID_OWNERS: dict[str, str] = {}
"""type_id -> ``module.qualname`` of the first class that declared it."""


class UncacheableNodeError(Exception):
    """Internal: a value that determines a node's behaviour cannot be canonicalised."""


class UnattributableCodeError(UncacheableNodeError):
    """Internal: compiled code (a C function, ufunc or C type) reached by a node cannot be
    attributed to a file (an extension binary) or to the interpreter, so a rebuild of it could
    not be seen. The node is made uncacheable and a :class:`CacheWarning` is emitted once."""


class CacheWarning(UserWarning):
    """A node is uncacheable for a reason its author may not expect (compiled code that cannot
    be attributed to a file); it always runs. Emitted once per reason and process."""


_warned: set[str] = set()
_warned_lock = threading.Lock()


def _warn_once(reason: str) -> None:
    with _warned_lock:
        if reason in _warned:
            return
        _warned.add(reason)
    warnings.warn(reason, CacheWarning, stacklevel=3)


#: Class-dict entries that are interpreter or framework bookkeeping, not behaviour.
_IDENTITY_SKIP = frozenset(
    {
        "__module__",
        "__qualname__",
        "__doc__",
        "__dict__",
        "__weakref__",
        "__annotations__",
        "__annotate__",
        "__annotate_func__",
        "__annotations_cache__",
        "__firstlineno__",
        "__static_attributes__",
        "__orig_bases__",
        "__parameters__",
        "__type_params__",
        "__abstract__",
        "__slots__",
        "__classcell__",
        "_abc_impl",
        "_units",
        "_impl",
        "_duplicate_of",
    }
)
#: Framework attributes: plain data that must canonicalise (``produces``/``settings_model``
#: are hashed through their JSON Schema).
_DECLARED = frozenset(
    {
        "type_id",
        "version",
        "reads",
        "needs",
        "solver",
        "fidelity",
        "provenance",
        "executor",
        "timeout_s",
        "uses_seed",
        "runtime_state",
    }
)
#: ``type.__flags__`` bit set on types implemented in C (static types and most extension
#: heap types); classes defined by Python code never carry it.
_IMMUTABLETYPE = 1 << 8
_C_DESCRIPTORS = (
    types.MethodDescriptorType,
    types.WrapperDescriptorType,
    types.ClassMethodDescriptorType,
    types.MethodWrapperType,
    types.MemberDescriptorType,
    types.GetSetDescriptorType,
)
_GLOBAL_LOADS = frozenset({"LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS"})
_ATTR_LOADS = frozenset({"LOAD_ATTR", "LOAD_METHOD"})
_module_digest_cache: dict[str, tuple[Any, Any, str | None]] = {}
_module_digest_lock = threading.Lock()


def _float_hex(v: float) -> str:
    """``float.hex``, except for a NaN, which ``float.hex`` prints as ``nan`` whatever its
    sign and payload: a NaN is keyed by its exact 64-bit pattern (``nan:<16 hex digits>``),
    because node code can read the sign and payload bits (``math.copysign``, ``struct``) and
    return a *finite* output that depends on them."""
    if math.isnan(v):
        return "nan:" + struct.pack(">d", v).hex()
    return float.hex(v)


def _complex_hex(v: complex) -> list[str]:
    """A complex number as the exact bits of its two parts (:func:`_float_hex`): ``repr``
    prints every NaN part as ``nan`` whatever its sign and payload."""
    return [_float_hex(v.real), _float_hex(v.imag)]


def _const_repr(c: Any) -> Any:
    """Deterministic form of a code-object constant (nested code objects are digested)."""
    if isinstance(c, types.CodeType):
        return {"code": _code_digest(c)}
    if isinstance(c, tuple):
        return {"tuple": [_const_repr(x) for x in c]}
    if isinstance(c, frozenset):
        items = [_const_repr(x) for x in c]
        return {"frozenset": sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(c, float):
        return {"float": _float_hex(c)}  # distinguishes -0.0, keeps nan/inf representable
    if isinstance(c, complex):
        return {"complex": _complex_hex(c)}
    return {type(c).__name__: repr(c)}


@functools.lru_cache(maxsize=16384)
def _code_digest(co: types.CodeType) -> str:
    """SHA-256 over the behaviour-relevant fields of a code object, recursively.

    Includes the bytecode, constants (nested code objects digested recursively), referenced
    global/attribute names, local and free/cell variable names, argument counts, flags and the
    exception table. Excludes file names, line numbers and the function's own name, so moving
    code without changing it keeps the digest. Bytecode is interpreter-version specific, so
    keys change when the Python minor version changes (results are recomputed, never reused
    across bytecode versions). Cached per code object (code objects compare by value, and
    every compared field is one the digest covers).
    """
    doc = {
        "bytecode": co.co_code.hex(),
        "consts": [_const_repr(c) for c in co.co_consts],
        "names": list(co.co_names),
        "varnames": list(co.co_varnames),
        "freevars": list(co.co_freevars),
        "cellvars": list(co.co_cellvars),
        "argcount": [co.co_argcount, co.co_posonlyargcount, co.co_kwonlyargcount],
        "flags": co.co_flags,
        "exceptiontable": getattr(co, "co_exceptiontable", b"").hex(),
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


@functools.lru_cache(maxsize=16384)
def _global_chains(co: types.CodeType) -> tuple[tuple[str, ...], ...]:
    """Global names a code object (and the code nested in it) loads, with the attribute
    chain that directly follows each load: ``helpers.f()`` gives ``("helpers", "f")``.

    Derived from the bytecode (``LOAD_GLOBAL``/``LOAD_NAME`` followed by ``LOAD_ATTR``), so
    it lists exactly the names the code can look up in its globals; the result is sorted.
    """
    chains: set[tuple[str, ...]] = set()

    def scan(c: types.CodeType) -> None:
        cur: list[str] | None = None
        for ins in dis.get_instructions(c):
            if ins.opname in _GLOBAL_LOADS:
                if cur:
                    chains.add(tuple(cur))
                cur = [str(ins.argval)]
            elif ins.opname in _ATTR_LOADS and cur is not None:
                cur.append(str(ins.argval))
            elif ins.opname not in ("CACHE", "EXTENDED_ARG") and cur is not None:
                chains.add(tuple(cur))
                cur = None
        if cur:
            chains.add(tuple(cur))
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                scan(k)

    scan(co)
    return tuple(sorted(chains))


_HEAPTYPE = 1 << 9
#: Types of functions compiled by Cython (their type lives in a ``_cython_<version>`` module).
_CYTHON_FUNCTIONS = frozenset({"cython_function_or_method", "fused_cython_function"})
_C_OWN_DESCRIPTORS = (
    types.MethodDescriptorType,
    types.ClassMethodDescriptorType,
    types.WrapperDescriptorType,
)
_EXT_SUFFIXES = tuple(
    sorted(set(importlib.machinery.EXTENSION_SUFFIXES) | {".so", ".pyd"}, key=len, reverse=True)
)


def _is_extension_file(path: Any) -> bool:
    return isinstance(path, str) and path.endswith(_EXT_SUFFIXES)


def _slot_names(t: type) -> set[str]:
    slots = t.__dict__.get("__slots__", ())
    names = {slots} if isinstance(slots, str) else set(slots)
    mangled = {f"_{t.__name__.lstrip('_')}{n}" for n in names if n.startswith("__")}
    return names | mangled


def _is_c_type(t: type) -> bool:
    """True for a type implemented in compiled code: static types, immutable types, and heap
    types made by ``PyType_FromSpec`` (PyO3, nanobind, pybind11). A heap type counts as
    compiled when its own namespace holds a C method, slot wrapper or member/getset descriptor
    bound to it (Python code cannot make those, except the ``__slots__``, ``__dict__`` and
    ``__weakref__`` descriptors of a Python class), a ``__new__`` implemented in C for it, or
    when the module it names is an extension module."""
    flags = t.__flags__
    if flags & _IMMUTABLETYPE or not flags & _HEAPTYPE:
        return True
    modname = _modname(t)
    mod = _registered_module(modname) if modname is not None else None
    with _c_type_lock:
        hit = _c_type_cache.get(t)
    if hit is not None and hit[0] == modname and hit[1] is mod:
        return hit[2]
    out = _heap_type_is_c(t, mod)
    with _c_type_lock:
        _c_type_cache[t] = (modname, mod, out)
    return out


#: Classification of heap types, per type. Python code cannot add a C descriptor bound to a
#: Python class, so the answer can only change with ``__module__`` or the module object it
#: names, which validate each entry.
_c_type_cache: weakref.WeakKeyDictionary[type, tuple[Any, Any, bool]] = weakref.WeakKeyDictionary()
_c_type_lock = threading.Lock()


def _heap_type_is_c(t: type, mod: types.ModuleType | None) -> bool:
    own = t.__dict__
    slots: set[str] | None = None
    for k, x in own.items():
        if isinstance(x, _C_OWN_DESCRIPTORS) and getattr(x, "__objclass__", None) is t:
            return True
        if isinstance(x, types.MemberDescriptorType | types.GetSetDescriptorType):
            if getattr(x, "__objclass__", None) is t and k not in ("__dict__", "__weakref__"):
                slots = _slot_names(t) if slots is None else slots
                if k not in slots:
                    return True
        if k == "__new__" and isinstance(x, types.BuiltinFunctionType) and x.__self__ is t:
            return True
    return mod is not None and _is_extension_file(getattr(mod, "__file__", None))


# --- where code comes from (key schemas /4 to /6) ----------------------------------------
#: The platform package. Its classes and modules are identified by a digest of the whole
#: package tree, not walked by value: its internals hold registries and caches whose run-time
#: values would make keys non-deterministic (see :func:`_platform_identity`).
_PLATFORM_PACKAGE = "aeroforge"
_origin_cache: dict[str, tuple[Any, Any, Any]] = {}
_origin_lock = threading.Lock()


def _python_identity() -> str:
    """Interpreter identity: the stdlib's code is fixed by it."""
    vi = sys.version_info
    return (
        f"{sys.implementation.name}-{vi.major}.{vi.minor}.{vi.micro}-{vi.releaselevel}{vi.serial}"
    )


def _under(path: str, dirs: tuple[str, ...]) -> bool:
    return any(path.startswith(d) for d in dirs)


@functools.lru_cache(maxsize=1)
def _site_dirs() -> tuple[str, ...]:
    """Installation directories of third-party distributions (venv and user site-packages)."""
    dirs: set[str] = set()
    for get in (getattr(site, "getsitepackages", None), getattr(site, "getusersitepackages", None)):
        if get is not None:
            got = get()
            dirs.update([got] if isinstance(got, str) else got)
    paths = sysconfig.get_paths()
    dirs.update(paths[k] for k in ("purelib", "platlib") if paths.get(k))
    return tuple(sorted({os.path.join(os.path.realpath(d), "") for d in dirs if d}))


@functools.lru_cache(maxsize=1)
def _stdlib_dirs() -> tuple[str, ...]:
    """Directories of the interpreter's standard library (checked after the site dirs, which
    may lie inside them)."""
    dirs = {sysconfig.get_paths()["stdlib"], os.path.dirname(os.__file__)}
    base = sysconfig.get_paths(vars={"base": sys.base_prefix, "installed_base": sys.base_prefix})
    dirs.add(base["stdlib"])
    dirs.add(os.path.join(base["stdlib"], "lib-dynload"))
    if sys.platform == "win32":
        # CPython on Windows keeps the standard library's extension modules (``_ctypes.pyd``,
        # ``_bz2.pyd``, ...) in ``<prefix>\DLLs``, not under ``Lib``: without it they were
        # keyed as project binaries (found by the hosted Windows run, tests/test_graph_masquerade.py)
        dirs.add(os.path.join(sys.base_prefix, "DLLs"))
    return tuple(sorted({os.path.join(os.path.realpath(d), "") for d in dirs if d}))


_record_index_cache: dict[str, dict[str, tuple[str, str]]] = {}


def _record_index(record: str) -> dict[str, tuple[str, str]]:
    """``{posix path: (hash algorithm, urlsafe-base64 digest)}`` of a ``RECORD`` file (entries
    without a hash map to ``("", "")``), cached per ``RECORD`` content."""
    digest = hashlib.sha256(record.encode()).hexdigest()
    with _origin_lock:
        hit = _record_index_cache.get(digest)
    if hit is not None:
        return hit
    index: dict[str, tuple[str, str]] = {}
    for row in csv.reader(record.splitlines()):
        if not row or not row[0]:
            continue
        algo, _, value = (row[1] if len(row) > 1 else "").partition("=")
        index[os.path.normpath(row[0]).replace(os.sep, "/")] = (algo, value)
    with _origin_lock:
        _record_index_cache[digest] = index
    return index


#: ``directory -> (mtime_ns, {top-level name: ((dist-info directory, RECORD text), ...)})``:
#: the distributions installed in a ``sys.path`` directory, indexed by the top-level names
#: their ``RECORD`` lists, read once per process and directory version (installing,
#: upgrading or removing a distribution adds or removes a ``*.dist-info`` directory, which
#: changes the directory's ``mtime_ns``).
_dist_dir_cache: dict[str, tuple[int, dict[str, tuple[tuple[str, str], ...]]]] = {}
_dist_meta_cache: dict[tuple[str, str], tuple[str, str]] = {}


def _record_tops(record: str) -> set[str]:
    """Top-level names of the files a ``RECORD`` lists (``pkg/…``, ``./pkg/…``, single-file
    modules ``mod.py`` / ``mod.<ext>``). An entry that reaches a package only through ``..``
    (``x/../pkg/mod.py``) is not indexed under ``pkg``, so it makes no file installed: the
    file is then hashed as project code."""
    tops: set[str] = set()
    for line in record.splitlines():
        path = line.split(",", 1)[0]
        while path.startswith("./"):
            path = path[2:]
        head, sep, _ = path.partition("/")
        tops.add(head if sep else head.partition(".")[0])
    return tops


def _dist_records(base: str, top: str) -> tuple[tuple[str, str], ...]:
    """``(dist-info directory, RECORD text)`` of the distributions installed in ``base`` whose
    ``RECORD`` lists a file of top-level package or module ``top``."""
    try:
        sig = os.stat(base).st_mtime_ns
    except OSError:
        return ()
    with _origin_lock:
        hit = _dist_dir_cache.get(base)
    if hit is not None and hit[0] == sig:
        return hit[1].get(top, ())
    index: dict[str, list[tuple[str, str]]] = {}
    try:
        names = sorted(e.name for e in os.scandir(base) if e.name.endswith(".dist-info"))
    except OSError:
        names = []
    for n in names:
        d = os.path.join(base, n)
        try:
            with open(os.path.join(d, "RECORD"), encoding="utf-8") as f:
                record = f.read()
        except (OSError, UnicodeDecodeError):
            continue  # no RECORD (or unreadable): owns nothing
        for t in _record_tops(record):
            index.setdefault(t, []).append((d, record))
    frozen = {t: tuple(v) for t, v in index.items()}
    with _origin_lock:
        _dist_dir_cache[base] = (sig, frozen)
    return frozen.get(top, ())


def _dist_meta(d: str, record_sha: str) -> tuple[str, str] | None:
    """``(name, version)`` from the ``METADATA`` of the dist-info directory ``d`` (whose
    ``RECORD`` has digest ``record_sha``; ``RECORD`` lists ``METADATA`` with its hash)."""
    with _origin_lock:
        hit = _dist_meta_cache.get((d, record_sha))
    if hit is not None:
        return hit
    try:
        meta = importlib.metadata.PathDistribution(Path(d)).metadata
        name, version = meta["Name"], meta["Version"]
    except Exception:  # malformed metadata: not attributable to it
        return None
    if not isinstance(name, str) or not isinstance(version, str):
        return None
    with _origin_lock:
        _dist_meta_cache[(d, record_sha)] = (name, version)
    return name, version


def _path_bases(path: str) -> list[str]:
    """The ``sys.path`` directories (real paths, with a trailing separator) that contain the
    file ``path``: where a distribution owning it must be installed."""
    out: list[str] = []
    for e in list(sys.path):
        if not isinstance(e, str):
            continue
        b = os.path.join(os.path.realpath(e or os.getcwd()), "")
        if path.startswith(b) and b not in out:
            out.append(b)
    return out


def _dist_of_file(top: str, path: str) -> dict[str, Any] | None:
    """Identity of the installed distribution(s) that own the file ``path`` of top-level
    package ``top``, or None.

    A file is *installed* only if a distribution on ``sys.path`` has a ``RECORD`` that lists
    it with a hash, and the file's current content matches that hash. Anything else is
    project code: an editable install (``RECORD`` lists only a ``.pth``), a legacy
    ``*.egg-info`` / ``setup.py develop`` layout (``SOURCES.txt`` or ``installed-files.txt``,
    no ``RECORD``; ``importlib.metadata.Distribution.files`` would fall back to those lists),
    a file listed without a hash, and a hand-edited installed file.

    The identity is the name, version and the SHA-256 of the ``RECORD`` (which lists every
    installed file with its own hash) of a distribution whose ``RECORD`` vouches for the
    file, plus the digest of ``path`` itself. When several distributions list the file (two
    distributions owning one package, as ``opencv-python`` and ``opencv-contrib-python`` both
    own ``cv2/``), every one of them is included (``owners``), so upgrading any of them
    re-runs the node."""
    owners: list[list[str]] = []
    vouched: tuple[list[str], str] | None = None
    for base in _path_bases(path):
        rel = os.path.normpath(path[len(base) :]).replace(os.sep, "/")
        for d, record in _dist_records(base, top):
            algo, want = _record_index(record).get(rel, ("", ""))
            if not algo or not want or algo not in hashlib.algorithms_available:
                continue
            got = _file_hashes(path, algo)
            sha = hashlib.sha256(record.encode()).hexdigest()
            meta = _dist_meta(d, sha)
            if got is None or meta is None:
                continue
            owner = [meta[0], meta[1], sha]
            owners.append(owner)
            if vouched is None and got[0] == want:
                vouched = (owner, got[1])
    if vouched is None:
        return None  # edited after installation, or listed by no RECORD: project code
    (name, version, sha), digest = vouched
    out: dict[str, Any] = {"dist": name, "version": version, "record": sha, "file": digest}
    if len(owners) > 1:
        out["owners"] = sorted(owners)
    return out


#: ``path -> ((inode, device, size, mtime_ns, ctime_ns), {algorithm: urlsafe-b64 digest},
#: normalised SHA-256 hex)``: file digests read once per process and file version.
_file_cache: dict[str, tuple[tuple[int, ...], dict[str, str], str]] = {}
_file_lock = threading.Lock()


def _normalized_bytes(path: str, data: bytes) -> bytes:
    """Make Python source digests independent of checkout line endings."""
    return data.replace(b"\r\n", b"\n") if path.endswith(".py") else data


def _file_info(path: str, algo: str = "sha256") -> tuple[tuple[int, ...], str, str] | None:
    """``(signature, urlsafe-base64 digest of the raw bytes with algo, SHA-256 hex of the
    normalised content)`` of ``path``, or None if it cannot be read.

    The signature is ``(inode, device, size, mtime_ns, ctime_ns)`` of the version that was
    read. The normalised content is the file with ``\r\n`` replaced by ``\n`` for ``.py``
    files (so checkouts on different platforms agree) and the raw bytes otherwise. Digests
    are cached per process by path and signature, taken with ``fstat`` on the descriptor that
    is read, so a file is read again only after it changed (the cost of hashing extension
    binaries is paid once per process; see ``docs/modules/graph.md``)."""
    try:
        f = open(path, "rb")  # fstat is taken on the descriptor that is read
    except OSError:
        return None
    with f:
        try:
            st = os.fstat(f.fileno())
            sig = (st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(f.fileno(), st))
            with _file_lock:
                hit = _file_cache.get(path)
            if hit is not None and hit[0] == sig and algo in hit[1]:
                return sig, hit[1][algo], hit[2]
            data = f.read()
        except OSError:
            return None
    sha = hashlib.sha256(data).digest()
    raw = {"sha256": _b64(sha)}
    if algo != "sha256":
        raw[algo] = _b64(hashlib.new(algo, data).digest())
    normalized = _normalized_bytes(path, data)
    norm = sha.hex() if normalized is data else hashlib.sha256(normalized).hexdigest()
    with _file_lock:
        hit = _file_cache.get(path)
        if hit is not None and hit[0] == sig:
            raw = {**hit[1], **raw}
        _file_cache[path] = (sig, raw, norm)
    return sig, raw[algo], norm


def _file_hashes(path: str, algo: str = "sha256") -> tuple[str, str] | None:
    """``(urlsafe-base64 digest of the raw bytes with algo, SHA-256 hex of the normalised
    content)`` of ``path``, or None; see :func:`_file_info`."""
    got = _file_info(path, algo)
    return None if got is None else (got[1], got[2])


def _hashed_signature(path: str) -> tuple[int, ...] | None:
    """Signature of the version of ``path`` whose digest was last read."""
    with _file_lock:
        hit = _file_cache.get(path)
    return None if hit is None else hit[0]


# --- the loaded image is the file that was hashed ----------------------------------------
#: ``image base -> identity`` of loaded images (an extension module is never unloaded).
_memory_image_ids: dict[int, str | None] = {}
#: ``(path, signature, in-memory identity) -> identity of that file version``.
_file_image_ids: dict[tuple[str, tuple[int, ...], str], str | None] = {}


def _file_image_id(path: str, sig: tuple[int, ...], like: str) -> str | None:
    key = (path, sig, like)
    with _file_lock:
        if key in _file_image_ids:
            return _file_image_ids[key]
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            if (st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(f.fileno(), st)) != sig:
                return None  # changed since it was hashed: not the hashed version
            got = _native.image_id_of_file(_native.file_reader(f), like)
    except OSError:
        return None
    with _file_lock:
        _file_image_ids[key] = got
    return got


def _check_image(path: str, base: int, sig: tuple[int, ...] | None, what: str) -> None:
    """Raise :class:`UnattributableCodeError` unless the image loaded at ``base`` is the
    version of ``path`` with signature ``sig`` (the version whose digest enters the key).
    Compared by Mach-O ``LC_UUID``, ELF build-id (without one: the mapping's device and inode
    plus every read-only segment's bytes) and PE (the mapped file's volume and file ID,
    then everything it maps; a PE image whose check cannot be made is never equal); another
    format is not checked (graph.md, 'Still not covered')."""
    with _file_lock:
        known = base in _memory_image_ids
        mem = _memory_image_ids.get(base)
    if not known:
        mem = _native.image_id_in_memory(base)
        with _file_lock:
            _memory_image_ids[base] = mem
    if mem is None:
        return
    if sig is None or _file_image_id(path, sig, mem) != mem:
        raise UnattributableCodeError(
            f"{what}: the loaded binary {path} is not the file on disk (rebuilt or "
            "reinstalled after it was imported); a key would name code that is not running, "
            "so the node is uncacheable until the process is restarted (graph.md, "
            "'Compiled code')"
        )


def _same_file(a: str, b: str) -> bool:
    """True if paths ``a`` and ``b`` name the same file (Windows: case and short names)."""
    if a == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


#: ``image name as the loader reports it -> its normalised real path`` (:func:`_module_image`).
#: An entry goes stale when a symlink on the name's path is retargeted; :func:`_module_image`
#: then clears the cache and looks again before it gives up.
_image_realpaths: dict[str, str] = {}


def _norm_real(path: str) -> str:
    """``realpath`` normalised for comparison: on Windows case-folded with backslash separators
    (``os.path.normcase``; NTFS names are case-insensitive), unchanged elsewhere."""
    return os.path.normcase(os.path.realpath(path))


def _image_realpath(name: str) -> str:
    real = _image_realpaths.get(name)
    if real is None:
        real = _image_realpaths[name] = _norm_real(name)
    return real


def _module_image(mod: types.ModuleType, path: str, what: str) -> tuple[str, int] | None:
    """``(real path, image base)`` of the loaded image extension module ``mod`` was created
    from: the image holding its ``PyModuleDef``. cffi allocates the ``PyModuleDef`` of its
    modules on the heap, in no image; then the one loaded image whose real path is that of
    ``path`` (its ``__file__``). None only where images cannot be read at all (not CPython,
    no loader interface); if they can but none or several match, the image that runs is not
    known and :class:`UnattributableCodeError` is raised: its loaded-image check and
    the libraries it links would otherwise be skipped silently."""
    md = _native.module_def_address(mod)
    info = _native.address_info(md) if md else None
    if info is not None:
        return info
    images = _native.loaded_images()
    if images is None:
        return None
    real = _norm_real(path)
    bases = sorted({b for n, b in images if n and _image_realpath(n) == real})
    if len(bases) != 1:  # perhaps a stale cache entry (retargeted symlink): look again
        _image_realpaths.clear()
        bases = sorted({b for n, b in images if n and _image_realpath(n) == real})
    if len(bases) != 1:
        raise UnattributableCodeError(
            f"{what}: extension module {getattr(mod, '__name__', '?')!r} has no module "
            f"definition in a loaded image (cffi), and {len(bases)} loaded images are its "
            f"file {path}, so the binary that runs cannot be checked against the file that "
            "is keyed; the node is uncacheable (graph.md, 'Compiled code')"
        )
    return os.path.realpath(path), bases[0]


def _check_loaded_module(mod: types.ModuleType, path: str, what: str) -> int | None:
    """Check that extension module ``mod`` was loaded from ``path`` and that the loaded image
    is the version of ``path`` that was hashed last (:func:`_check_image`); returns the
    image base (None if it cannot be told)."""
    info = _module_image(mod, path, what)
    if info is None:
        return None  # cannot tell (not CPython, no dladdr): graph.md, 'Still not covered'
    loaded, base = info
    if not _same_file(loaded, path):
        raise UnattributableCodeError(
            f"{what}: extension module {getattr(mod, '__name__', '?')!r} was loaded from "
            f"{loaded}, not from its __file__ {path}"
        )
    _check_image(path, base, _hashed_signature(path), what)
    return base


def _b64(digest: bytes) -> str:
    """``RECORD`` digest form: urlsafe base64 without padding (PEP 376 / wheel spec)."""
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _file_digest(path: str) -> str | None:
    """SHA-256 hex of the (normalised) content of ``path``; see :func:`_file_hashes`."""
    got = _file_hashes(path)
    return None if got is None else got[1]


@functools.lru_cache(maxsize=1)
def _platform_tree() -> tuple[dict[str, Any], dict[str, tuple[int, ...]]]:
    """Identity of the platform package: its version plus a SHA-256 over every file in its
    package directory (relative path and content; ``__pycache__`` excluded), read once per
    process; and the signature of each extension binary that was hashed. Any edit of
    AeroForge itself between two processes therefore re-runs every node that reaches an
    AeroForge class or module; run-time patching of AeroForge internals inside one process is
    not seen (documented in ``docs/modules/graph.md``)."""
    pkg = sys.modules[_PLATFORM_PACKAGE]
    root = Path(pkg.__file__ or "").parent
    h = hashlib.sha256()
    binaries: dict[str, tuple[int, ...]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            if _is_extension_file(str(p)):
                info = _file_info(str(p))
                if info is not None:
                    binaries[os.path.realpath(p)] = info[0]
                digest = info[2] if info is not None else "unreadable"
            else:
                # The aggregate is cached once. Only extensions need per-file signatures
                # for later loaded-image checks. Preserve _file_info's CRLF normalization.
                try:
                    data = p.read_bytes()
                except OSError:
                    digest = "unreadable"
                else:
                    digest = hashlib.sha256(_normalized_bytes(p.name, data)).hexdigest()
            h.update(p.relative_to(root).as_posix().encode() + b"\0")
            h.update(digest.encode() + b"\n")
    ident = {
        "platform": _PLATFORM_PACKAGE,
        "version": getattr(pkg, "__version__", None),
        "tree": h.hexdigest(),
    }
    return ident, binaries


_platform_checked: weakref.WeakSet[types.ModuleType] = weakref.WeakSet()


def _platform_identity() -> dict[str, Any]:
    """:func:`_platform_tree`, after checking that every loaded AeroForge extension module
    is the binary that was hashed (a ``maturin develop`` between import and the first
    key computation, or between that and a later import, makes AeroForge's nodes
    uncacheable in this process instead of storing the old code's results under the new
    binary's key)."""
    ident, binaries = _platform_tree()
    prefix = f"{_PLATFORM_PACKAGE}."
    pkg_file = sys.modules[_PLATFORM_PACKAGE].__file__ or ""
    root = os.path.join(os.path.realpath(os.path.dirname(pkg_file)), "")
    for n, m in _loaded_extension_modules():
        if (n == _PLATFORM_PACKAGE or n.startswith(prefix)) and m not in _platform_checked:
            path = os.path.realpath(m.__dict__["__file__"])
            md = _native.module_def_address(m)
            info = _native.address_info(md) if md else None
            if info is not None:
                if not _same_file(info[0], path) or path not in binaries:
                    raise UnattributableCodeError(
                        f"{n}: the loaded binary {info[0]} is not one hashed in the "
                        f"{_PLATFORM_PACKAGE} package tree; the node is uncacheable until "
                        "the process is restarted (graph.md, 'Compiled code')"
                    )
                _check_image(path, info[1], binaries[path], n)
                # libraries outside the package tree that it links
                links = _linked_identities(path, info[1], binaries[path], n, frozenset([root]))
                if links:
                    _platform_links[n] = links
            _platform_checked.add(m)
    if _platform_links:
        return {**ident, "links": sorted(x for v in _platform_links.values() for x in v)}
    return ident


#: ``AeroForge extension module name -> libraries outside the package tree it links``.
_platform_links: dict[str, list[list[str]]] = {}


def _module_origin(modname: str) -> dict[str, Any] | None:
    """Where the code of module ``modname`` comes from, or None for *project code*.

    * the standard library and builtin modules: ``{"python": <interpreter version>}``;
    * the platform package (``aeroforge``): :func:`_platform_identity`;
    * a file listed, with a hash its content matches, in the ``RECORD`` of an installed
      distribution (site-packages or a ``--target`` directory): the distribution's name,
      version and ``RECORD`` hash, plus the digest of the module's own file;
    * anything else (a project file, a notebook, ``python -c``, an ``exec`` namespace, an
      editable install, a legacy ``*.egg-info`` layout without ``RECORD``, a hand-edited
      installed file, a module shadowing a stdlib name): None. Project code is hashed by
      content.

    Cached per module object and spec, like :func:`_module_source_digest`.
    """
    mod = _registered_module(modname)
    if mod is None:
        return None
    spec = getattr(mod, "__spec__", None)
    with _origin_lock:
        hit = _origin_cache.get(modname)
        if hit is not None and hit[0] is mod and hit[1] is spec:
            return hit[2]
    origin = _compute_origin(modname, mod)
    with _origin_lock:
        _origin_cache[modname] = (mod, spec, origin)
    return origin


def _path_origin(modname: str, path: str | None, spec_origin: Any) -> dict[str, Any] | None:
    """The part of :func:`_module_origin` read from where module ``modname`` comes from
    alone: its file ``path`` (a real path, or None) and its spec's ``origin``. It needs no
    module object, so it also gives the origin of a submodule that is not imported
    (:func:`_submodule_link`). The libraries an installed extension links are left to
    :func:`_compute_origin`, which needs the loaded image."""
    top = modname.partition(".")[0]
    if top == _PLATFORM_PACKAGE and _PLATFORM_PACKAGE in sys.modules:
        root = os.path.join(os.path.realpath(os.path.dirname(sys.modules[top].__file__ or "")), "")
        if path is not None and path.startswith(root):
            return _platform_identity()
        return None
    if path is None:
        if modname in sys.builtin_module_names or (
            top in sys.stdlib_module_names and spec_origin in ("built-in", "frozen")
        ):
            return {"python": _python_identity()}
        return None
    in_site = _under(path, _site_dirs())
    if not in_site and top in sys.stdlib_module_names and _under(path, _stdlib_dirs()):
        return {"python": _python_identity()}
    # a file listed with a matching hash in an installed distribution's RECORD (site-packages,
    # or a ``--target`` directory on sys.path); anything else is project code
    return _dist_of_file(top, path)


def _compute_origin(modname: str, mod: types.ModuleType) -> dict[str, Any] | None:
    file = getattr(mod, "__file__", None)
    path = os.path.realpath(file) if isinstance(file, str) else None
    spec = getattr(mod, "__spec__", None)
    origin = _path_origin(modname, path, getattr(spec, "origin", None) if spec else None)
    if origin is not None and path is not None and _is_extension_file(path) and "dist" in origin:
        base = _check_loaded_module(mod, path, modname)
        if base is not None:
            # libraries it links that its distribution does not list
            records = frozenset([origin["record"], *(o[2] for o in origin.get("owners", ()))])
            links = _linked_identities(path, base, _hashed_signature(path), modname, records)
            if links:
                origin = {**origin, "links": links}
    return origin


def _defined_at(v: type) -> bool:
    """True if ``v`` is what its module exposes under its qualified name (so the module's
    origin describes it). Local classes, notebook redefinitions and classes made in ``exec``
    namespaces (whose ``__module__`` may even read ``builtins``) are not."""
    name = _modname(v)
    mod = _registered_module(name) if name is not None else None
    if mod is None or "<locals>" in v.__qualname__:
        return False
    obj: Any = mod
    for part in v.__qualname__.split("."):
        obj = getattr(obj, "__dict__", {}).get(part)
        if obj is None:
            return False
    return obj is v


def _class_origin(v: type) -> dict[str, Any] | None:
    """Origin of class ``v`` (see :func:`_module_origin`), or None if it is project code
    and therefore hashed by content."""
    name = _modname(v)
    origin = _module_origin(name) if name is not None else None
    if origin is None:
        return None
    if _is_c_type(v) or _defined_at(v):
        return origin
    return None


def _globals_origin(g: Mapping[str, Any]) -> dict[str, Any] | None:
    """Origin of the module whose namespace is ``g`` (None for project code and for
    namespaces that are not a registered module's, e.g. ``exec`` dictionaries)."""
    name = g.get("__name__")
    mod = _registered_module(name) if isinstance(name, str) else None
    if mod is None or mod.__dict__ is not g:
        return None
    return _module_origin(name)


# --- compiled code (key schemas /6 and /7) -----------------------------------------------
#: ``id(obj) -> ((module name, attribute), ...)``: where a compiled object was found exposed;
#: validated by identity on every use, so a reused id cannot return a wrong module.
_definer_cache: dict[int, tuple[tuple[str, str], ...]] = {}


def _is_module(x: Any) -> bool:
    """True if ``x`` really is a module: an instance of ``ModuleType`` or of a subclass of it.
    ``isinstance`` is not used: it believes ``__class__``, which an object may override to
    pass for a module (cffi's ``Lib``, registered in ``sys.modules`` as ``<package>.lib`` by
    every out-of-line cffi module; a Python class with a ``__class__`` property). Such an
    object has no module namespace or ``PyModuleDef``; it is keyed as the object it is
    (:func:`_canon_cffi_lib` for a cffi ``Lib``)."""
    return issubclass(type(x), types.ModuleType)


def _registered_module(name: str) -> types.ModuleType | None:
    """``sys.modules[name]`` if that is a module (:func:`_is_module`), else None."""
    m = sys.modules.get(name)
    return m if _is_module(m) else None


def _module_dict(m: types.ModuleType) -> dict[str, Any]:
    """The namespace of module ``m`` (:func:`_is_module`), read without attribute hooks of a
    module subclass."""
    return _MODULE_DICT.__get__(m)  # type: ignore[no-any-return]


_MODULE_DICT = types.ModuleType.__dict__["__dict__"]


def _loaded_extension_modules() -> list[tuple[str, types.ModuleType]]:
    """``(name, module)`` of every loaded extension module: module objects and instances of
    ``ModuleType`` subclasses, looked at through their ``__dict__``, so no lazily
    loaded module (``importlib.util.LazyLoader``, whose modules are left out) is imported as
    a side effect of computing a key."""
    return [
        (n, m)
        for n, m in list(sys.modules.items())
        if _is_module(m)
        and type(m).__name__ != "_LazyModule"
        and _is_extension_file(_module_dict(m).get("__file__"))
    ]


def _exposing_modules(obj: Any, name: str, top: str | None) -> list[types.ModuleType]:
    """Loaded extension modules whose namespace holds ``obj`` (the same object, under any
    attribute name): those of the top-level package ``top`` if one is given and any of them
    does, otherwise any loaded extension module."""
    with _origin_lock:
        cached = _definer_cache.get(id(obj))
    if cached:
        mods = [_registered_module(n) for n, _ in cached]
        if all(
            m is not None and m.__dict__.get(a) is obj
            for m, (_, a) in zip(mods, cached, strict=True)
        ):
            return mods  # type: ignore[return-value]
    exts = _loaded_extension_modules()
    found: list[tuple[str, str]] = []
    for same_top in (True, False) if top else (False,):
        for n, m in sorted(exts, key=lambda nm: nm[0]):
            if same_top and not (n == top or n.startswith(f"{top}.")):
                continue
            ns = m.__dict__
            attr = (
                name
                if ns.get(name) is obj
                else next((k for k, x in list(ns.items()) if x is obj), None)
            )
            if attr is not None:
                found.append((n, attr))
        if found:
            break
    if found:
        with _origin_lock:
            _definer_cache[id(obj)] = tuple(found)
    return [sys.modules[n] for n, _ in found]


def _module_code_identity(mod: types.ModuleType, what: str) -> dict[str, Any]:
    """Identity of the module ``mod`` that defines compiled code ``what``: its origin (the
    interpreter for builtins and the stdlib; AeroForge's package tree, which contains its
    extension binary; for an installed distribution its name, version, ``RECORD`` hash and
    the digest of the binary, which must match ``RECORD``), or, for project code, the digest
    of the extension binary. Either way the loaded image must be the file that was hashed
    (:func:`_check_loaded_module`), and the non-system libraries it links enter the key
    (:func:`_linked_identities`). Raises :class:`UnattributableCodeError` if none
    applies."""
    name = getattr(mod, "__name__", None)
    if not isinstance(name, str) or _registered_module(name) is not mod:
        # registered under another name (scipy's ``_uarray`` calls itself ``uarray._uarray``)
        name = next((n for n, m in list(sys.modules.items()) if m is mod), name)
    if isinstance(name, str) and _registered_module(name) is mod:
        _note_dependency(name, mod)
        origin = _module_origin(name)
        if origin is not None:
            return origin
        file = getattr(mod, "__file__", None)
        if _is_extension_file(file):
            digest = _module_source_digest(name)
            if digest is not None:
                out: dict[str, Any] = {"binary": digest}
                links = _module_links(mod, str(file), what, frozenset())
                if links:  # project libraries it links
                    out["links"] = links
                return out
    raise UnattributableCodeError(
        f"{what}: compiled code whose module {name!r} is not an extension binary, the "
        "interpreter or an installed distribution; a rebuild of it could not be seen, so the "
        "node is uncacheable (graph.md, 'Compiled code')"
    )


def _is_pybind11_record(owner: Any) -> bool:
    """pybind11 binds each C++ function to an internal ``function_record`` capsule, not to its
    module."""
    t = type(owner)
    return _modname(t) == "pybind11_builtins" and t.__name__.startswith(
        "pybind11_detail_function_record"
    )


@functools.lru_cache(maxsize=1)
def _interpreter_files() -> frozenset[str]:
    """The interpreter's own binaries (executable and shared ``libpython``)."""
    out = {sys.executable, getattr(sys, "_base_executable", "") or ""}
    libdir = sysconfig.get_config_var("LIBDIR") or ""
    for var in ("LDLIBRARY", "INSTSONAME"):
        lib = sysconfig.get_config_var(var)
        if lib:
            out.add(os.path.join(libdir, lib))
    if os.name == "nt":
        homes = {sys.base_prefix, os.path.dirname(getattr(sys, "_base_executable", "") or "")}
        out.update(_interpreter_dlls(filter(None, homes)))
    return frozenset(os.path.realpath(f) for f in out if f)


#: the DLLs CPython ships next to its executable on Windows: ``python3.dll``,
#: ``python3XY.dll`` (``t``: free-threaded, ``_d``: debug) and the C runtime
#: (``vcruntime140.dll``, ``vcruntime140_1.dll``, ...)
_INTERPRETER_DLL = re.compile(
    rf"(python3|python3{sys.version_info.minor})t?(_d)?\.dll|vcruntime140[^\\/]*\.dll", re.I
)


def _interpreter_dlls(homes: Iterable[str]) -> set[str]:
    """The interpreter's own DLLs in its directories ``homes``: only the names CPython ships
    there (:data:`_INTERPRETER_DLL`), so another DLL placed next to the interpreter is still
    a library a key names. Every MSVC-built extension imports that C runtime; without this it
    was keyed as a project library (found by the hosted Windows run)."""
    out: set[str] = set()
    for home in homes:
        try:
            names = os.listdir(home)
        except OSError:
            continue
        out.update(os.path.join(home, n) for n in names if _INTERPRETER_DLL.fullmatch(n))
    return out


#: ``real path of an extension binary -> (module name, module)``; validated on every use.
_ext_by_file: dict[str, tuple[str, types.ModuleType]] = {}
_ext_seen: set[tuple[str, int]] = set()


def _extension_module_at(path: str) -> types.ModuleType | None:
    """The loaded extension module whose binary is the file ``path`` (a real path); loaded
    modules are indexed once each (a module registered under two names is indexed under its
    own ``__name__``)."""

    def valid(hit: tuple[str, types.ModuleType] | None) -> bool:
        return hit is not None and _registered_module(hit[0]) is hit[1]

    with _origin_lock:
        hit = _ext_by_file.get(path)
    if valid(hit):
        return hit[1]  # type: ignore[index]
    for n, m in _loaded_extension_modules():
        if (n, id(m)) in _ext_seen:
            continue
        real = os.path.realpath(m.__dict__["__file__"])
        with _origin_lock:
            _ext_seen.add((n, id(m)))
            cur = _ext_by_file.get(real)
            if not valid(cur) or getattr(m, "__name__", None) == n:
                _ext_by_file[real] = (n, m)
    with _origin_lock:
        hit = _ext_by_file.get(path)
    return hit[1] if valid(hit) else None  # type: ignore[index]


def _is_interpreter_image(path: str, base: int) -> bool:
    return path in _interpreter_files() or base in _native.interpreter_bases()


def _check_module_image(mod: types.ModuleType, path: str, base: int, what: str) -> None:
    """Raise :class:`UnattributableCodeError` unless the code at image base ``base`` lies in
    the image extension module ``mod`` was loaded from. A rebuilt extension that is
    imported again (``importlib.reload``, or ``del sys.modules[...]`` and ``import``) may be
    loaded as a second image of the same path, while functions of the first image are still
    referenced: they must not be keyed by the module now registered for that path, whose
    file is the rebuilt one."""
    info = _module_image(mod, path, what)
    if info is not None and info[1] != base:
        raise UnattributableCodeError(
            f"{what}: its code lies in an image of {path} loaded at {base:#x}, but the module "
            f"{getattr(mod, '__name__', '?')!r} registered for that file was loaded from "
            f"another image ({info[1]:#x}): the binary was rebuilt and imported again in this "
            "process, so the code that runs is not the file on disk; the node is uncacheable "
            "until the process is restarted (graph.md, 'Compiled code')"
        )


def _binary_identity(path: str, base: int, what: str) -> Any:
    """Identity of the loaded binary ``path`` (image base ``base``) that holds code of
    ``what``: the interpreter; the extension module whose file it is, if the code lies in
    that module's own image (:func:`_check_module_image`,
    :func:`_module_code_identity`); or, for another shared library loaded into the process,
    the digest of its file, which must be the image that is loaded, plus the libraries it
    links (:func:`_linked_identities`)."""
    if _is_interpreter_image(path, base):
        return {"python": _python_identity()}
    mod = _extension_module_at(path)
    if mod is not None:
        _check_module_image(mod, path, base, what)
        return _module_code_identity(mod, what)
    info = _file_info(path)
    if info is None:
        raise UnattributableCodeError(f"{what}: its binary {path} cannot be read")
    _check_image(path, base, info[0], what)
    out: dict[str, Any] = {"library": info[2]}
    links = _linked_identities(path, base, info[0], what)
    if links:
        out["links"] = links
    return out


#: C descriptor types whose code :func:`aeroforge.graph._native.code_addresses` can read.
_CODE_DESCRIPTORS = (
    types.MethodDescriptorType,
    types.ClassMethodDescriptorType,
    types.WrapperDescriptorType,
    types.GetSetDescriptorType,
)


def _resolve_addresses(addrs: list[int], what: str, *, strict: bool = True) -> dict[str, int]:
    """``{real path: image base}`` of the loaded binaries holding the addresses ``addrs``.
    An address outside every loaded binary (code generated at run time) raises
    :class:`UnattributableCodeError` if ``strict``, and is skipped otherwise (the name string
    of a ``__slots__`` member, which lies on the heap)."""
    files: dict[str, int] = {}
    for a in addrs:
        info = _native.address_info(a)
        if info is None:
            if not strict:
                continue
            raise UnattributableCodeError(
                f"{what}: its code lies outside every loaded binary (generated at run time); "
                "a change of it could not be seen, so the node is uncacheable "
                "(graph.md, 'Compiled code')"
            )
        files[info[0]] = info[1]
    return files


def _code_files(obj: Any, what: str) -> dict[str, int]:
    """``{real path: image base}`` of the loaded binaries that hold the code of the C
    function ``obj`` (its ``PyMethodDef``), found from the object itself, never from
    the module it names. Empty if none can be read (a ufunc, a Cython function, or not
    CPython). Raises :class:`UnattributableCodeError` if code lies outside every loaded
    binary (generated at run time). Types: :func:`_type_code`."""
    if _native.resolver() is None:  # not CPython, or no dladdr: fall back to exposure
        return {}
    return _resolve_addresses(_native.code_addresses(obj) or [], what)


def _is_cython_function(f: Any) -> bool:
    t = type(f)
    return t.__name__ in _CYTHON_FUNCTIONS and (_modname(t) or "").startswith("_cython_")


def _type_code(t: type, what: str) -> tuple[dict[str, int], tuple[Any, ...]]:
    """What holds the code of type ``t``: ``({real path: image base}, Cython
    functions)``. Read from the type object itself, never from the module it names:

    * a static type object (it lies in its binary's data segment);
    * its slot functions (``tp_new``, ``tp_dealloc``, ``tp_init``, ...;
      :func:`aeroforge.graph._native.type_slot_addresses`); for a heap type only those that no
      type in its MRO has (an inherited slot is its base's code, keyed with the base);
    * the C methods, slot wrappers and getset functions bound to it in its own namespace,
      and the ``PyMemberDef`` name strings of its own member descriptors;
    * the compiled functions in its own namespace (plain, ``staticmethod``,
      ``classmethod`` or instance-method wrapped): C functions by their ``PyMethodDef``,
      Cython functions returned as such (keyed by the module whose namespace is their
      ``__globals__``, :func:`_cython_identity`): a Cython-compiled Python class is a
      ``type()``-made class whose methods are Cython functions.

    Cached per type: a static or immutable type cannot change; a mutable heap type is
    re-read when its namespace (values compared by identity, held by the cache) or its bases
    change."""
    if _native.resolver() is None:
        return {}, ()
    own = t.__dict__
    frozen = bool(t.__flags__ & _IMMUTABLETYPE) or not t.__flags__ & _HEAPTYPE
    with _c_type_lock:
        hit = _type_code_cache.get(t)
    if hit is not None and (frozen or _same_snapshot(hit[0], t)):
        held = tuple(r() if type(r) is weakref.ReferenceType else r for r in hit[2])
        if all(f is not None for f in held):
            return dict(hit[1]), held
    snapshot = None if frozen else _snapshot(t)
    heap = bool(t.__flags__ & _HEAPTYPE)
    addrs: list[int] = [] if heap else [id(t)]
    slots = _native.type_slot_addresses(t) or []
    if heap:  # its own slot functions: those no type in its MRO has (others are inherited)
        inherited = {a for b in t.__mro__[1:] for a in _native.type_slot_addresses(b) or ()}
        slots = [a for a in slots if a not in inherited]
    addrs.extend(slots)
    names: list[int] = []
    cython: list[Any] = []
    for x in list(own.values()):
        tx = type(x)
        if tx in _CODE_DESCRIPTORS:
            if getattr(x, "__objclass__", None) is t:
                addrs.extend(_native.code_addresses(x) or ())
            continue
        if tx is types.MemberDescriptorType:
            if getattr(x, "__objclass__", None) is t:
                a = _native.member_name_address(x)
                if a:
                    names.append(a)
            continue
        f = x.__func__ if isinstance(x, staticmethod | classmethod) else x
        f = getattr(f, "__func__", f) if type(f).__name__ == "instancemethod" else f
        if type(f) is types.BuiltinFunctionType:
            addrs.extend(_native.code_addresses(f) or ())
        elif _is_cython_function(f):
            cython.append(f)
    files = _resolve_addresses(addrs, what)
    files.update(_resolve_addresses(names, what, strict=False))
    with _c_type_lock:
        # Cython functions are held weakly where they can be (one refers to its class, and a
        # strong reference here would keep the class alive for the process)
        _type_code_cache[t] = (snapshot, tuple(files.items()), tuple(map(_weak_or_strong, cython)))
    return files, tuple(cython)


def _weak_or_strong(x: Any) -> Any:
    try:
        return weakref.ref(x)
    except TypeError:
        return x


#: Descriptor types a type's own namespace holds bound to the type itself.
_BOUND_DESCRIPTORS = (*_CODE_DESCRIPTORS, types.MemberDescriptorType)


@dataclass(frozen=True)
class _Bound:
    """Stands in a namespace snapshot for a descriptor bound to the type itself (its
    ``__dict__``/``__weakref__`` getsets, its members, slot wrappers and C methods), which
    refers to the type: holding the descriptor would keep every snapshotted type alive for the
    process (O-R8-d). Python code cannot make such a descriptor, so one with the same id, type
    and name that is bound to the type is the same descriptor."""

    ident: int
    kind: type
    name: str


def _snap_value(t: type, x: Any) -> Any:
    if type(x) in _BOUND_DESCRIPTORS and getattr(x, "__objclass__", None) is t:
        return _Bound(id(x), type(x), x.__name__)
    return x


def _snapshot(t: type) -> tuple[Any, ...]:
    """What a mutable heap type's cached identity was computed from: its bases and its
    namespace values (compared by identity)."""
    return (t.__bases__, *(_snap_value(t, x) for x in t.__dict__.values()))


def _same_snapshot(snap: tuple[Any, ...] | None, t: type) -> bool:
    if snap is None:
        return False
    vals = t.__dict__.values()
    if len(snap) != len(vals) + 1 or snap[0] is not t.__bases__:
        return False
    for a, b in zip(snap[1:], vals, strict=False):
        if type(a) is _Bound:
            if not (
                id(b) == a.ident
                and type(b) is a.kind
                and getattr(b, "__objclass__", None) is t
                and getattr(b, "__name__", None) == a.name
            ):
                return False
        elif a is not b:
            return False
    return True


#: ``type -> (namespace snapshot or None, ((binary path, image base), ...), Cython
#: functions, held weakly where possible)`` found by :func:`_type_code`. Nothing in an entry
#: refers to its type, so an entry goes when its type is collected.
_type_code_cache: weakref.WeakKeyDictionary[type, tuple[Any, tuple[tuple[str, int], ...], Any]] = (
    weakref.WeakKeyDictionary()
)


def _one(ids: list[Any]) -> Any:
    """One identity, or the sorted list of the distinct ones."""
    if len(ids) == 1:
        return ids[0]
    out: list[Any] = []
    seen: set[str] = set()
    for i in sorted(ids, key=lambda x: json.dumps(x, sort_keys=True)):
        k = json.dumps(i, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out[0] if len(out) == 1 else out


def _c_code_identity(obj: Any, name: str, claimed: Any, what: str) -> Any:
    """Identity of the compiled code that defines ``obj`` (a C type, a C function, a
    ufunc); cached per object (:func:`_cached_identity`). The module ``obj`` names
    (``claimed``, its ``__module__``) is never trusted on its own: PyO3 names a
    ``#[pyclass]`` without ``module = ...`` ``builtins.X``, a static type whose ``tp_name``
    has no dot reads ``builtins``, ``__module__`` can be reassigned, and a type may name the
    module that re-exports it. It counts only if it exposes ``obj`` as ``name``.

    * A C function or a static type: the binaries holding its code, read from the object
      (:func:`_code_files`, :func:`_type_code`), each keyed by :func:`_binary_identity`.
    * A heap type: the interpreter's code in it (``subtype_dealloc``,
      ``PyObject_GenericGetAttr``, the ``__dict__`` getset of every ``type()``-made class,
      the ``tp_new_wrapper`` of ``__new__``) is generic machinery, which never says what
      defines the type. Its definers are the other binaries holding its own slots, methods
      and members, and the modules of its Cython methods (:func:`_cython_identity`); without
      any, the module it names if that module exposes it (the interpreter for a builtin or
      stdlib module: ``functools.partial``), else every loaded extension module that exposes
      it. Inherited code is keyed with the bases (:func:`_canon_class`).
    * Otherwise (a ufunc, not CPython): the interpreter if ``claimed`` is a builtin or
      stdlib module that exposes ``obj`` as ``name``, plus every loaded extension module
      that exposes ``obj`` (for a ufunc, those of the claimed top-level package first:
      ``numpy.add`` names ``numpy``).

    Raises :class:`UnattributableCodeError` when nothing defines it (a ufunc made at run
    time by ``numpy.frompyfunc``, a type of a module that is not loaded)."""
    return _cached_identity(obj, lambda: _compute_c_code_identity(obj, name, claimed, what))


def _compute_c_code_identity(obj: Any, name: str, claimed: Any, what: str) -> Any:
    is_type = isinstance(obj, type)
    heap = is_type and bool(obj.__flags__ & _HEAPTYPE)
    files, cython = _type_code(obj, what) if is_type else (_code_files(obj, what), ())
    ids: list[Any] = []
    interp = False
    for p, b in sorted(files.items()):
        if _is_interpreter_image(p, b):
            interp = True
        else:
            ids.append(_binary_identity(p, b, what))
    seen_globals: set[int] = set()
    for f in cython:
        if id(f.__globals__) not in seen_globals:
            seen_globals.add(id(f.__globals__))
            ids.append(_cython_identity(f, what))
    if not heap and files:  # a C function or a static type: the binaries holding its code
        if interp:
            ids.append({"python": _python_identity()})
        return _one(ids)
    mod = _registered_module(claimed) if isinstance(claimed, str) and claimed else None
    honest = mod is not None and getattr(mod, "__dict__", {}).get(name) is obj
    if honest:
        _note_dependency(claimed, mod)
    origin = _module_origin(claimed) if honest else None
    if heap:
        # the interpreter's generic code in a heap type never defines it: without code
        # of its own, the module it names if that exposes it (the interpreter for a builtin
        # or stdlib module), else every loaded extension module that exposes it
        if not ids and origin is not None and "python" in origin:
            ids.append(origin)
        elif not ids and honest and _is_extension_file(getattr(mod, "__file__", None)):
            ids.append(_module_code_identity(mod, what))
        if not ids:
            ids.extend(_module_code_identity(m, what) for m in _exposing_modules(obj, name, None))
    else:  # a ufunc, or not CPython: the honest builtin/stdlib module and the exposers
        if origin is not None and "python" in origin:
            ids.append(origin)
        top = claimed.partition(".")[0] if honest and not is_type else None
        ids.extend(_module_code_identity(m, what) for m in _exposing_modules(obj, name, top))
    if not ids:
        raise UnattributableCodeError(
            f"{what}: no loaded extension module defines it; a rebuild of it could not be "
            "seen, so the node is uncacheable (graph.md, 'Compiled code')"
        )
    return _one(ids)


#: ``id(globals dict) -> (module name, module)``: the module a Cython function was defined in.
_globals_owner: dict[int, tuple[str, types.ModuleType]] = {}


def _cython_identity(f: Any, what: str) -> Any:
    """A Cython function is keyed by the extension module it was defined in: the module whose
    namespace is its read-only ``__globals__`` (not the module it names)."""
    g = getattr(f, "__globals__", None)
    if not isinstance(g, dict):
        raise UnattributableCodeError(f"{what}: a Cython function without __globals__")
    with _origin_lock:
        hit = _globals_owner.get(id(g))
    if hit is None or _registered_module(hit[0]) is not hit[1] or hit[1].__dict__ is not g:
        hit = next(
            (
                (n, m)
                for n, m in list(sys.modules.items())
                if _is_module(m) and _module_dict(m) is g
            ),
            None,
        )
        if hit is None:
            raise UnattributableCodeError(
                f"{what}: the module that defines this Cython function is not loaded"
            )
        with _origin_lock:
            _globals_owner[id(g)] = hit
    return _module_code_identity(hit[1], what)


# --- per-object cache of compiled-code identities (cost of /8) ----------------------------
#: ``id(obj) -> (weak reference to obj, identity, dependencies, namespace snapshot of a
#: mutable heap type, project extension modules among the dependencies)``. ``dependencies`` are the
#: ``(module name, module, spec)`` triples the identity was derived from (the modules whose
#: origin or binary it names, the module a type claims); an entry is used only while its
#: object is alive (the weak reference returns it, so a reused ``id`` never matches) and
#: every one of those modules is still the one registered under its name with the same
#: spec (a reload or re-import recomputes it), and, for a mutable heap type, while its
#: namespace and bases are the ones it was computed from. Within that, the identity is a
#: function of
#: the object, as the per-module caches it is built from already make it
#: (:func:`_module_origin`, :func:`_module_source_digest`).
_identity_cache: dict[int, tuple[Any, Any, tuple[tuple[str, Any, Any], ...], Any]] = {}
_identity_local = threading.local()


def _note_dependency(name: str, mod: Any) -> None:
    """Record that the identity being computed depends on module ``mod`` being registered as
    ``name`` (for every :func:`_cached_identity` computation in progress on this thread)."""
    for deps in getattr(_identity_local, "stack", ()):
        deps[(name, id(mod))] = (name, mod, getattr(mod, "__spec__", None))


def _cached_identity(obj: Any, compute: Callable[[], Any]) -> Any:
    return _identity_and_projects(obj, compute)[0]


def _projects(deps: Any) -> tuple[tuple[str, types.ModuleType], ...]:
    """The project extension modules among the ``(name, module, spec)`` dependencies."""
    return tuple(
        (n, m) for n, m, _spec in sorted(deps, key=lambda d: d[0]) if _is_project_extension(n, m)
    )


def _identity_and_projects(
    obj: Any, compute: Callable[[], Any]
) -> tuple[Any, tuple[tuple[str, types.ModuleType], ...]]:
    """``(identity, project extension modules it depends on)``, cached per object."""
    key = id(obj)
    try:
        ref = weakref.ref(obj)
    except TypeError:  # not weakly referenceable: not cached
        ref = None
    mutable = (
        isinstance(obj, type)
        and bool(obj.__flags__ & _HEAPTYPE)
        and not obj.__flags__ & _IMMUTABLETYPE
    )
    with _origin_lock:
        hit = _identity_cache.get(key) if ref is not None else None
    if (
        hit is not None
        and hit[0]() is obj
        and (not mutable or _same_snapshot(hit[3], obj))
        and all(
            _registered_module(n) is m and getattr(m, "__spec__", None) is spec
            for n, m, spec in hit[2]
        )
    ):
        for n, m, _spec in hit[2]:
            _note_dependency(n, m)
        return hit[1], hit[4]
    stack = getattr(_identity_local, "stack", None)
    if stack is None:
        stack = _identity_local.stack = []
    deps: dict[tuple[str, int], tuple[str, Any, Any]] = {}
    stack.append(deps)
    try:
        out = compute()
    finally:
        stack.pop()
    for n, m, _spec in deps.values():
        _note_dependency(n, m)
    projects = _projects(deps.values())
    if ref is None:
        return out, projects
    ref = weakref.ref(obj, functools.partial(_forget_identity, key))
    with _origin_lock:
        _identity_cache[key] = (
            ref,
            out,
            tuple(deps.values()),
            _snapshot(obj) if mutable else None,
            projects,
        )
    return out, projects


def _forget_identity(key: int, ref: Any) -> None:
    """Weak-reference callback: drop the entry of a collected object (O-R8-d), unless the id
    was reused for a new entry meanwhile. No lock: it may run inside the garbage collector on
    a thread that holds one; the worst a race can do is drop a live entry (a cache miss)."""
    hit = _identity_cache.get(key)
    if hit is not None and hit[0] is ref:
        _identity_cache.pop(key, None)


# --- shared libraries linked by a binary -------------------------------------------
#: ``(path, signature, record hashes) -> [[file name, digest], ...]``.
_links_cache: dict[tuple[str, tuple[int, ...], frozenset[str]], list[list[str]]] = {}
#: ``image base -> install name`` (Mach-O ``LC_ID_DYLIB`` of a loaded image).
_install_names: dict[int, str | None] = {}
#: ``(path, signature) -> linked_libraries() of that file version``.
_lib_info_cache: dict[tuple[str, tuple[int, ...]], dict[str, Any] | None] = {}
_real_cache: dict[str, str] = {}

#: Directories of the operating system's own libraries, which are not keyed (they change
#: only with the operating system; graph.md, "Still not covered").
_SYSTEM_DIRS = (
    ("/usr/lib/", "/System/", "/Library/Apple/")
    if sys.platform == "darwin"
    else ("/lib/", "/lib32/", "/lib64/", "/usr/lib/", "/usr/lib32/", "/usr/lib64/", "/usr/libx32/")
)


def _real(name: str) -> str:
    hit = _real_cache.get(name)
    if hit is None:
        hit = _real_cache[name] = os.path.realpath(name) if os.path.isabs(name) else name
    return hit


def _is_system_library(path: str) -> bool:
    if os.name == "nt":  # pragma: no cover - Windows only
        root = os.path.join(os.path.realpath(os.environ.get("SystemRoot", r"C:\Windows")), "")
        return os.path.normcase(path).startswith(os.path.normcase(root))
    return path.startswith(_SYSTEM_DIRS)


def _lib_info(path: str, sig: tuple[int, ...], like: str) -> dict[str, Any] | None:
    key = (path, sig)
    with _file_lock:
        if key in _lib_info_cache:
            return _lib_info_cache[key]
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            if (st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(f.fileno(), st)) != sig:
                return None
            got = _native.linked_libraries(_native.file_reader(f), like)
    except OSError:
        return None
    with _file_lock:
        _lib_info_cache[key] = got
    return got


def _memory_image_id(base: int) -> str | None:
    with _file_lock:
        if base in _memory_image_ids:
            return _memory_image_ids[base]
    mem = _native.image_id_in_memory(base)
    with _file_lock:
        _memory_image_ids[base] = mem
    return mem


def _expand_macho(name: str, loader: str, rpaths: list[str]) -> list[str]:
    """The paths dyld tries for the load-command ``name`` of the image file ``loader``
    (``@loader_path``, ``@executable_path``, ``@rpath`` through the loader's ``LC_RPATH``
    entries, then the main executable's), real paths of those that exist, in order."""
    exe_dir = os.path.dirname(os.path.realpath(sys.executable))

    def expand(p: str) -> str:
        for token, where in (
            ("@loader_path", os.path.dirname(loader)),
            ("@executable_path", exe_dir),
        ):
            if p == token or p.startswith(token + "/"):
                return os.path.normpath(where + p[len(token) :])
        return p

    if name.startswith("@rpath/"):
        rest = name[len("@rpath/") :]
        cands = [os.path.join(expand(r), rest) for r in rpaths]
    else:
        cands = [expand(name)]
    return [os.path.realpath(c) for c in cands if os.path.isabs(c) and os.path.exists(c)]


#: ``path -> (stat signature, DT_SONAME)``: only the dynamic section is read, not the file.
_soname_cache: dict[str, tuple[tuple[int, ...], str | None]] = {}


def _soname(path: str) -> str | None:
    """``DT_SONAME`` of the ELF file ``path`` (None if it has none or cannot be read)."""
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            sig = (st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(f.fileno(), st))
            with _file_lock:
                hit = _soname_cache.get(path)
            if hit is not None and hit[0] == sig:
                return hit[1]
            lib = _native.linked_libraries(_native.file_reader(f), "elf-uuid:")
    except OSError:
        return None
    got = None if lib is None else lib.get("id")
    with _file_lock:
        _soname_cache[path] = (sig, got)
    return got


def _file_key(path: str) -> tuple[Any, ...]:
    """The file ``path`` names, by device and inode (by its real path if it cannot be read):
    two names of one file are one candidate, two files are two."""
    try:
        st = os.stat(path)
    except OSError:
        return ("path", path)
    return ("file", st.st_dev, st.st_ino)


def _resolve_linked(
    name: str, loader: str, lib: dict[str, Any], images: list[tuple[str, int]], what: str
) -> tuple[str, int] | None:
    """The loaded image the loader bound the dependency ``name`` of ``loader`` to, as
    ``(real path, base)``; None if no loaded image matches.

    A loader reuses an image it has already loaded when the name matches it: dyld by install
    name (``LC_ID_DYLIB``) or by the path the name resolves to (``@loader_path``,
    ``@executable_path``, ``@rpath`` through the loader's ``LC_RPATH`` entries; checked: a
    second copy with the same install name loaded first is the one an extension calls),
    glibc by file name or ``DT_SONAME`` (both collected, then told apart by device and inode),
    Windows by base name. Exactly one loaded image (one file) must match. If several do, which one was bound depends on the order they were loaded in, which
    cannot be read back: :class:`UnattributableCodeError` (ambiguous)."""
    if os.name == "nt":  # pragma: no cover - Windows: the loader reuses a module by base name
        return _resolve_by_base_name(name, loader, images, what)
    by_base: dict[int, str] = {}
    if lib.get("format") == "macho":
        order = _expand_macho(name, loader, list(lib.get("rpaths", ())))
        for n, b in images:
            if b not in _install_names:
                _install_names[b] = _native.install_name_in_memory(b)
            if _install_names[b] == name or _real(n) in order:
                by_base[b] = _real(n)
    else:
        # glibc binds DT_NEEDED to a loaded object whose name or DT_SONAME matches, else to
        # the file its search finds, reusing a loaded object of the same device and inode.
        # Candidates by file name and by DT_SONAME are collected together and told apart by
        # the file they are (device and inode): two different files are ambiguous.
        leaf = name.rpartition("/")[2]
        files: dict[tuple[Any, ...], tuple[str, int]] = {}
        for n, b in images:
            if not os.path.isabs(n):
                continue
            real = _real(n)
            if leaf in (os.path.basename(n), os.path.basename(real)) or (
                not _is_system_library(real) and _soname(real) == leaf
            ):
                files.setdefault(_file_key(real), (real, b))
        for real, b in files.values():
            by_base[b] = real
    if not by_base:
        return None
    if len(by_base) == 1:
        b, p = next(iter(by_base.items()))
        return p, b
    raise UnattributableCodeError(
        f"{what}: the library {name!r} that {loader} links matches several loaded images "
        f"({', '.join(sorted(set(by_base.values())))}); which one the code calls cannot be "
        "told, so the node is uncacheable (graph.md, 'Compiled code')"
    )


def _resolve_by_base_name(
    name: str, loader: str, images: list[tuple[str, int]], what: str
) -> tuple[str, int] | None:
    """Windows: the loader binds an import to a loaded module of that base name (case
    ignored). With more than one loaded, which one the code calls cannot be read back
    (``GetModuleHandleW`` returns either), so that is ambiguous, as on POSIX."""
    leaf = name.lower()
    by_base = {b: _real(n) for n, b in images if os.path.basename(n).lower() == leaf}
    if not by_base:
        return None
    if len(by_base) == 1:
        b, p = next(iter(by_base.items()))
        return p, b
    raise UnattributableCodeError(
        f"{what}: the library {name!r} that {loader} links matches several loaded images "
        f"({', '.join(sorted(set(by_base.values())))}); which one the code calls cannot be "
        "told, so the node is uncacheable (graph.md, 'Compiled code')"
    )


def _linked_identities(
    path: str,
    base: int,
    sig: tuple[int, ...] | None,
    what: str,
    covered: frozenset[str] = frozenset(),
) -> list[list[str]]:
    """``[[file name, digest], ...]`` of the non-system shared libraries that the image of
    ``path`` loaded at ``base`` links, directly or through each other: Mach-O
    ``LC_LOAD_DYLIB`` (``@rpath``, ``@loader_path``), ELF ``DT_NEEDED``, PE imports, each
    matched to the loaded image the loader bound it to (:func:`_resolve_linked`), which must
    be the file that is hashed (:func:`_check_image`). Libraries of the operating system
    and of the interpreter are not keyed; nor are libraries listed in a ``RECORD`` whose
    hash is in ``covered`` (the distribution the binary belongs to: its ``RECORD`` hash is
    already in the key, as for every installed file). A required library that matches no
    loaded image, or several, makes the node uncacheable. Cached per file version."""
    if sig is None:
        return []
    key = (path, sig, covered)
    with _file_lock:
        hit = _links_cache.get(key)
    if hit is not None:
        return hit
    images = _native.loaded_images()
    out: dict[str, list[str]] = {}
    if images is not None:
        todo = [(path, base, sig)]
        seen = {path}
        while todo:
            p, b, s = todo.pop()
            like = _memory_image_id(b)
            needed: list[tuple[str, bool]]
            if os.name == "nt":  # pragma: no cover - Windows only
                imports = _native.pe_imports(b)
                if imports is None:
                    raise UnattributableCodeError(f"{what}: the imports of {p} cannot be read")
                needed = imports
                lib: dict[str, Any] | None = {"format": "pe", "rpaths": []}
            else:
                lib = _lib_info(p, s, like) if like is not None else None
                needed = [] if lib is None else list(lib["needed"])
            for name, weak in needed:
                if _is_system_library(name) or (
                    os.name == "nt" and name.lower().startswith(("api-ms-win-", "ext-ms-"))
                ):
                    continue
                got = _resolve_linked(name, p, lib or {}, images, what)
                if got is None:
                    if weak:
                        continue
                    raise UnattributableCodeError(
                        f"{what}: the library {name!r} that {p} links matches no loaded image; "
                        "which file the code calls cannot be told, so the node is uncacheable "
                        "(graph.md, 'Compiled code')"
                    )
                rp, rb = got
                if rp in seen or _is_system_library(rp) or _is_interpreter_image(rp, rb):
                    continue
                seen.add(rp)
                finfo = _file_info(rp)
                if finfo is None:
                    raise UnattributableCodeError(f"{what}: the linked library {rp} cannot be read")
                _check_image(rp, rb, finfo[0], what)
                if not _listed_in(rp, covered):
                    out[rp] = [os.path.basename(rp), finfo[2]]
                todo.append((rp, rb, finfo[0]))
    result = sorted(out.values())
    with _file_lock:
        _links_cache[key] = result
    return result


def _listed_in(path: str, records: frozenset[str]) -> bool:
    """True if ``path`` lies under a directory in ``records`` (entries ending with a path
    separator: the platform package, whose tree digest covers it) or is listed with a hash in
    a ``RECORD`` whose SHA-256 is in ``records``."""
    if not records:
        return False
    if any(path.startswith(r) for r in records if r.endswith(os.sep)):
        return True
    for base in _path_bases(path):
        rel = os.path.normpath(path[len(base) :]).replace(os.sep, "/")
        top = rel.partition("/")[0]
        for _d, record in _dist_records(base, top):
            if hashlib.sha256(record.encode()).hexdigest() in records:
                algo, want = _record_index(record).get(rel, ("", ""))
                if algo and want:
                    return True
    return False


def _module_links(mod: types.ModuleType, path: str, what: str, covered: frozenset[str]) -> Any:
    """:func:`_linked_identities` of the loaded image of extension module ``mod``."""
    info = _module_image(mod, path, what)
    if info is None:
        return []
    return _linked_identities(path, info[1], _hashed_signature(path), what, covered)


@dataclass(frozen=True)
class _Walk:
    """State of one identity computation."""

    runtime: frozenset[str] = frozenset()
    """Names declared in the node's ``runtime_state``: recorded by name only."""
    reached: set[int] = field(default_factory=set)
    """Ids of the project extension modules whose compiled code (or module object) the walk
    reached. Once any is, loaded project extensions enter the key
    (:func:`_project_extensions`)."""
    deep: list[int] = field(default_factory=lambda: [0])
    """Above zero while canonicalising what a project extension's or a project compiled
    class's namespace holds: every function reached from there, also inside containers,
    object state and enum values, is keyed with the globals it reads."""
    sentinels: dict[int, int] = field(default_factory=dict)
    """``id(bare object()) -> index`` in the order the walk met them: which globals
    share one sentinel is part of the key."""
    lazy: list[tuple[str, str, str]] = field(default_factory=list)
    """Installed submodules met on attribute chains that are not imported yet (keyed by
    their origin): a node process or a worker that computes another identity loads them and
    compares again (:func:`identity_after_lazy_links`)."""
    assume: frozenset[str] = frozenset()
    """Installed submodules to key as not imported even where they are: those the engine's
    process had not imported (``not_imported`` of its identity), for a node process or a
    worker that has."""


#: Path classes of the standard library: keyed by class name and text.
_PATH_TYPES: frozenset[type] = frozenset(
    {
        pathlib.PurePath,
        pathlib.PurePosixPath,
        pathlib.PureWindowsPath,
        pathlib.Path,
        pathlib.PosixPath,
        pathlib.WindowsPath,
    }
)

#: Builtin value types whose *subclasses* are hashed by their exact class, their base value
#: and their instance state, in this order (``bool`` cannot be subclassed).
_VALUE_BASES: tuple[type, ...] = (
    int,
    float,
    complex,
    str,
    bytes,
    bytearray,
    list,
    tuple,
    set,
    frozenset,
    dict,
)


_COMPLEX_REAL = complex.__dict__["real"].__get__
_COMPLEX_IMAG = complex.__dict__["imag"].__get__


def _base_view(v: Any, base: type) -> Any:
    """The builtin value of ``v`` as ``base`` sees it, read through ``base``'s own C slots
    (overridden ``__iter__``/``__int__``/... of the subclass are not called)."""
    if base is int:
        return {"int": int.__repr__(v)}
    if base is float:
        return {"float": _float_hex(v)}
    if base is complex:
        # read through complex's own descriptors (a subclass may override ``real``)
        return {"complex": _complex_hex(complex(_COMPLEX_REAL(v), _COMPLEX_IMAG(v)))}
    if base is str:
        return str.__str__(v)
    if base in (bytes, bytearray):
        return {base.__name__: base.hex(v)}
    if base is dict:
        return [list(kv) for kv in dict.items(v)]
    if base is list:
        return list(list.__iter__(v))
    if base is tuple:
        return {"tuple": list(tuple.__iter__(v))}
    return {base.__name__: list(base.__iter__(v))}  # set / frozenset: sorted when canonicalised


def _instance_state(v: Any) -> dict[str, Any]:
    """Instance ``__dict__`` plus ``__slots__`` values (and the C-level state of the stdlib
    containers that have some: ``defaultdict.default_factory``)."""
    state: dict[str, Any] = dict(getattr(v, "__dict__", None) or {})
    for c in type(v).__mro__:
        slots = c.__dict__.get("__slots__", ())
        for s in (slots,) if isinstance(slots, str) else slots:
            if s not in ("__dict__", "__weakref__") and hasattr(v, s):
                state[s] = getattr(v, s)
    if isinstance(v, collections.defaultdict):
        state["<default_factory>"] = v.default_factory
    return state


def _canon(
    v: Any,
    stack: tuple[int, ...],
    w: _Walk,
    ns: dict[str, Any] | None,
    *,
    member: bool = False,
) -> Any:
    """Canonical JSON-compatible form of a value that can influence a node's behaviour.

    Values are tagged by their *exact* type: a subclass of a builtin value type or of
    ``numpy.ndarray`` is hashed by its class, its base value and its instance state.
    Plain data maps to tagged JSON (numpy arrays by dtype, shape and a digest of their
    bytes; dicts in insertion order). Functions map to their code digest plus defaults,
    closure values and, for *member* functions and functions defined in the namespace ``ns``
    being walked, the current values of the globals their code references (recursively).
    Descriptors, ``cached_property``/``lru_cache`` wrappers and Python-defined callable
    objects map to their underlying functions (and instance state). Classes and modules map
    to their origin (stdlib, platform, installed distribution) or, for project code, to their
    content (:func:`_canon_class`, :func:`_canon_module`). Anything else raises
    :class:`UncacheableNodeError`.
    """
    if w.deep[0]:
        member = True  # reached from a project extension's namespace
    t = type(v)
    if v is None or t is bool or t is int or t is str:
        return v
    if t is float:
        return v if math.isfinite(v) and v != 0.0 else {"float": _float_hex(v)}
    if isinstance(v, enum.Enum):
        return {"enum": _qualname(t), "member": v.name, "class": _canon_class(t, stack, w, ns)}
    if t is complex:
        return {"complex": _complex_hex(v)}
    if t in (bytes, bytearray, range, slice):
        return {t.__name__: repr(v)}
    if v is NotImplemented or v is Ellipsis:
        return {"singleton": repr(v)}
    if v is PydanticUndefined:  # "no default" of pydantic fields and private attributes
        return {"singleton": "PydanticUndefined"}
    if isinstance(v, type):
        return _canon_class(v, stack, w, ns)
    if id(v) in stack:
        return {"recursive": t.__name__}
    stack = (*stack, id(v))
    if t is list:
        return {"list": [_canon(x, stack, w, ns) for x in v]}
    if t is tuple:
        return {"tuple": [_canon(x, stack, w, ns) for x in v]}
    if t is set or t is frozenset:  # exact tags: a frozenset is hashable, a set is not
        items = [_canon(x, stack, w, ns) for x in v]
        return {t.__name__: sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if t is dict or t is types.MappingProxyType:
        # insertion order is behaviour (iteration order, e.g. of a floating-point sum); a
        # mappingproxy is read-only, so it is tagged apart from a dict
        tag = "dict" if t is dict else "mappingproxy"
        return {tag: [[_canon(k, stack, w, ns), _canon(x, stack, w, ns)] for k, x in v.items()]}
    if isinstance(v, types.FunctionType):
        with_globals = (member or v.__globals__ is ns) and _globals_origin(v.__globals__) is None
        return _canon_function(v, stack, w, with_globals=with_globals)
    if isinstance(v, staticmethod | classmethod):
        return {type(v).__name__: _canon(v.__func__, stack, w, ns, member=member)}
    if isinstance(v, property):
        return {
            "property": [_canon(f, stack, w, ns, member=member) for f in (v.fget, v.fset, v.fdel)]
        }
    if isinstance(v, functools.cached_property):
        return {"cached_property": _canon(v.func, stack, w, ns, member=member)}
    if isinstance(v, functools.partial | functools.partialmethod):
        return {
            type(v).__name__: _canon(v.func, stack, w, ns, member=member),
            "args": _canon(v.args, stack, w, ns),
            "keywords": _canon(v.keywords, stack, w, ns),
        }
    if _modname(t) == "functools" and t.__name__ == "_lru_cache_wrapper":
        return {
            "lru_cache": _canon(v.__wrapped__, stack, w, ns, member=member),
            "parameters": _canon(v.cache_parameters(), stack, w, ns),
        }
    if isinstance(v, types.MethodType):
        return {
            "method": _canon(v.__func__, stack, w, ns, member=member),
            "self": _canon_self(v.__self__, stack, w, ns),
        }
    if isinstance(v, types.BuiltinFunctionType | types.BuiltinMethodType):
        # a C function: keyed by the binary that holds its code, not by its name
        owner = getattr(v, "__self__", None)
        qn = f"{getattr(v, '__module__', None)}.{v.__qualname__}"
        out: dict[str, Any] = {"builtin": qn}
        if isinstance(owner, type):  # a class method of a C type: the type's identity
            out["self"] = _canon_class(owner, stack, w, ns)
        elif owner is None or _is_module(owner) or _is_pybind11_record(owner):
            # a module-level function (or a pybind11 function, bound to its own C record):
            # the binary its PyMethodDef points into; the module it is bound to only if that
            # cannot be read (not CPython); cached per function object
            out.update(_compiled(v, lambda: _c_function_identity(v, owner, qn), stack, w))
        else:  # a method bound to an object: the object and its type
            out["self"] = _canon(owner, stack, w, ns)
            out["type"] = _canon_class(type(owner), stack, w, ns)
        return out
    if isinstance(v, _C_DESCRIPTORS):
        owner_t = getattr(v, "__objclass__", None) or type(getattr(v, "__self__", None))
        out = {"c_descriptor": f"{_qualname(owner_t)}.{v.__name__}"}
        if isinstance(owner_t, type):
            out["owner"] = _canon_class(owner_t, stack, w, ns)
        if isinstance(v, types.MethodWrapperType):
            out["self"] = _canon(v.__self__, stack, w, ns)
        return out
    if t in (operator.itemgetter, operator.attrgetter, operator.methodcaller):
        # e.g. the getter in a frozen pydantic model's generated ``__hash__``
        return {"operator": t.__name__, "reduce": _canon(v.__reduce__(), stack, w, ns)}
    if _is_module(v):
        return _canon_module(v, stack, w)
    if _is_cffi_lib(v):
        return _canon_cffi_lib(v, stack, w)
    if v is dataclasses.MISSING:
        return {"dataclass": "MISSING"}
    if isinstance(v, dataclasses.Field):  # the annotation (``type``) is not behaviour
        return {
            "dataclass_field": v.name,
            "default": _canon(v.default, stack, w, ns),
            "default_factory": _canon(v.default_factory, stack, w, ns),
            "flags": [v.init, v.repr, v.hash, v.compare, v.kw_only],
        }
    if _modname(t) == "dataclasses" and t.__name__ == "_DataclassParams":
        return {"dataclass_params": repr(v)}
    if _modname(t) == "dataclasses" and t.__name__ == "_FIELD_BASE":
        return {"dataclass": v.name}  # field-kind sentinels
    if _modname(t) == "collections" and t.__name__ == "_tuplegetter":
        return {"tuplegetter": _canon(v.__reduce__()[1], stack, w, ns)}  # (index, doc)
    if t is collections.deque:
        return {"deque": [_canon(x, stack, w, ns) for x in v], "maxlen": v.maxlen}
    if t is object:
        # a bare ``object()`` (a sentinel): no state, and behaviour is identity only,
        # so it is keyed by the order in which the walk met it: two globals holding one
        # sentinel get one index, two sentinels two
        return {"sentinel": w.sentinels.setdefault(id(v), len(w.sentinels))}
    if t in _PATH_TYPES:  # its class and its text are the whole value
        return {"path": t.__name__, "value": str(v)}
    if t is re.Pattern:  # a compiled regular expression: its source and flags
        return {"re": _canon(v.pattern, stack, w, ns), "flags": v.flags}
    np = _registered_module("numpy")
    if np is not None:
        if isinstance(v, np.ufunc):
            # keyed by the extension binary that defines it; a ufunc made at run time
            # (``np.frompyfunc``) is defined by no binary and makes the node uncacheable
            qn = f"ufunc {getattr(v, '__module__', None)}.{v.__name__}"
            return {
                "ufunc": v.__name__,
                **_compiled(
                    v,
                    lambda: _compute_c_code_identity(
                        v, v.__name__, getattr(v, "__module__", None), qn
                    ),
                    stack,
                    w,
                ),
            }
        elif _is_array_function_dispatcher(t):
            return _canon_array_function(v, stack, w, ns)
        elif v is _numpy_no_value():
            # the default of many numpy functions' optional arguments: a singleton
            return {"sentinel": "numpy._NoValue"}
        elif isinstance(v, np.dtype):
            return {"dtype": _canon(v.descr if v.fields else v.str, stack, w, ns)}
        elif isinstance(v, np.ndarray | np.generic) and v.dtype.kind not in "OV":
            data = v.view(np.ndarray) if isinstance(v, np.ndarray) else v
            a = np.ascontiguousarray(data)
            arr: dict[str, Any] = {
                "ndarray": a.dtype.str,
                "shape": list(a.shape),
                "sha256": hashlib.sha256(a.tobytes()).hexdigest(),
            }
            exact = t is np.ndarray if isinstance(v, np.ndarray) else t is v.dtype.type
            if not exact:  # numpy.matrix, masked arrays (mask, fill value), user subclasses
                arr["subclass"] = _canon_class(t, stack, w, ns)
                arr["state"] = _canon(_instance_state(v), stack, w, ns)
            return arr
    base = next((b for b in _VALUE_BASES if isinstance(v, b)), None)
    if base is not None:
        return {
            "instance": _canon_class(t, stack, w, ns),
            "base": _canon(_base_view(v, base), stack, w, ns),
            "state": _canon(_instance_state(v), stack, w, ns),
        }
    if _is_cython_function(v):
        # a function compiled by Cython: its extension binary plus its default values; a
        # Cython closure keeps its captured values in C, where they cannot be read
        qn = f"{getattr(v, '__module__', None)}.{v.__qualname__}"
        if getattr(v, "__closure__", None) is not None:
            raise UnattributableCodeError(f"{qn}: a Cython closure (captured values unreadable)")
        return {
            "cython": qn,
            **_compiled(v, lambda: _cython_identity(v, qn), stack, w),
            "defaults": _canon(getattr(v, "__defaults__", None), stack, w, ns),
            "kwdefaults": _canon(getattr(v, "__kwdefaults__", None), stack, w, ns),
        }
    if dataclasses.is_dataclass(v):  # a dataclass instance (a config object): class + fields
        return {
            "dataclass_instance": _canon_class(t, stack, w, ns),
            "state": _canon(_instance_state(v), stack, w, ns),
        }
    return _canon_object(v, stack, w, ns)


def _c_function_identity(v: Any, owner: Any, qn: str) -> Any:
    """Identity of the C function ``v`` bound to nothing, a module or a pybind11 record."""
    files = _code_files(v, qn)
    if files:
        return _one([_binary_identity(p, b, qn) for p, b in sorted(files.items())])
    if _is_module(owner):
        return _module_code_identity(owner, qn)
    return _c_code_identity(v, v.__name__, getattr(v, "__module__", None), qn)


def _compiled(
    obj: Any, compute: Callable[[], Any], stack: tuple[int, ...], w: _Walk
) -> dict[str, Any]:
    """``{"code": identity}`` of the compiled object ``obj`` (``compute()``, cached per object).
    If that identity depends on a *project* extension module, the walk is marked: compiled
    project code can call Python code through its module namespace (Cython's ``from helper
    import h``) and other project extensions' compiled code through
    capsules (Cython ``cimport``), so the node's key then holds every loaded project
    extension, binary and namespace (:func:`_project_extensions`). Installed and platform
    extensions are covered by their distribution's ``RECORD`` or the package tree."""
    ident, projects = _identity_and_projects(obj, compute)
    w.reached.update(id(m) for _, m in projects)
    return {"code": ident}


#: ``(name, id(module)) -> (module, spec, is a project extension)``.
_project_ext_cache: dict[tuple[str, int], tuple[Any, Any, bool]] = {}


def _is_project_extension(name: str, mod: Any) -> bool:
    """True if ``mod``, registered as ``name``, is an extension module of project code (no
    origin: not the stdlib, the platform or an installed distribution). Cached per module
    object and spec, as :func:`_module_origin` is."""
    if not _is_module(mod) or _registered_module(name) is not mod:
        return False
    spec = getattr(mod, "__spec__", None)
    hit = _project_ext_cache.get((name, id(mod)))
    if hit is not None and hit[0] is mod and hit[1] is spec:
        return hit[2]
    got = _is_extension_file(getattr(mod, "__file__", None)) and _module_origin(name) is None
    _project_ext_cache[(name, id(mod))] = (mod, spec, got)
    return got


def _is_python_code(x: Any) -> bool:
    """True for a Python function, or a method, ``staticmethod``, ``classmethod``,
    ``property`` or ``functools.partial`` around one."""
    if isinstance(x, staticmethod | classmethod | types.MethodType):
        x = x.__func__
    elif isinstance(x, functools.partial):
        x = x.func
    elif isinstance(x, property):
        return any(isinstance(f, types.FunctionType) for f in (x.fget, x.fset, x.fdel))
    return isinstance(x, types.FunctionType)


def _is_array_function_dispatcher(t: type) -> bool:
    """True for numpy's ``_ArrayFunctionDispatcher`` type (``np.sum``, ``np.interp``, ...)."""
    m = _registered_module("numpy._core._multiarray_umath")
    return m is not None and _module_dict(m).get("_ArrayFunctionDispatcher") is t


def _numpy_no_value() -> Any:
    """numpy's ``_NoValue`` singleton (``numpy._globals``), or a fresh object if not loaded."""
    m = _registered_module("numpy._globals")
    return _module_dict(m).get("_NoValue", _NOTHING) if m is not None else _NOTHING


_NOTHING = object()


def _canon_array_function(
    v: Any, stack: tuple[int, ...], w: _Walk, ns: dict[str, Any] | None
) -> dict[str, Any]:
    """A numpy array-function dispatcher (most public numpy functions: ``np.sum``,
    ``np.mean``, ``np.interp``, ``np.linspace``, ``np.dot``). Its behaviour is the
    C dispatch code (its type, in numpy's binary), the implementation it wraps (read-only
    ``_implementation``: a Python function or a C function) and a function that picks the
    arguments to check for ``__array_function__``, which the object does not expose. Keyed,
    like other library functions, by the module that exposes it under its name (checked by
    identity, in the module's namespace) with that module's origin (an installed
    distribution: name, version, ``RECORD`` hash), its qualified name, its implementation
    and its type. A dispatcher that no module with an origin exposes under its name (made
    with ``array_function_dispatch`` in project code) is uncacheable: its argument-picking
    function cannot be read."""
    modname = getattr(v, "__module__", None)
    qn = getattr(v, "__qualname__", None)
    mod = _registered_module(modname) if isinstance(modname, str) else None
    exposed = mod is not None and isinstance(qn, str) and _module_dict(mod).get(qn) is v
    origin = _module_origin(modname) if exposed else None  # type: ignore[arg-type]
    if origin is None:
        raise UncacheableNodeError(
            f"a numpy array-function dispatcher {modname}.{qn} that no installed module "
            "exposes under that name (made with array_function_dispatch in project code?): "
            "the function that picks its dispatch arguments cannot be read"
        )
    return {
        "array_function": f"{modname}.{qn}",
        "origin": origin,
        "implementation": _canon(v._implementation, stack, w, ns),
        "type": _canon_class(type(v), stack, w, ns),
    }


def _is_cffi_lib(x: Any) -> bool:
    """True for a cffi ``Lib``: the C functions, constants and variables of a cffi module.
    By identity with ``_cffi_backend.Lib`` (loaded whenever a ``Lib`` exists), not by the type's
    name, which any class can copy."""
    backend = sys.modules.get("_cffi_backend")
    return backend is not None and type(x) is getattr(backend, "Lib", None)


def _canon_cffi_lib(v: Any, stack: tuple[int, ...], w: _Walk) -> dict[str, Any]:
    """A cffi ``Lib`` (``from pkg._ffi import lib``). It passes for a module (``isinstance``
    says so and it is registered in ``sys.modules``) but is not one (:func:`_is_module`). An
    out-of-line API-mode cffi module compiles every C function, constant and variable its
    ``lib`` exposes into its extension module ``pkg._ffi``, which holds the ``Lib`` as
    ``lib``: keyed by that module's binary (:func:`_module_code_identity`: its installed
    distribution, or for project code the digest of the binary and the libraries it links,
    marked reached), so a rebuild changes the key. A ``Lib`` no registered extension
    module holds (``ffi.dlopen()`` of a shared library) calls code that is not keyed: the node
    is uncacheable."""
    name = getattr(v, "__name__", None)
    name = name if isinstance(name, str) else "?"
    mod = _registered_module(name.rpartition(".")[0])
    g = _module_dict(mod) if mod is not None else {}
    if g.get("lib") is not v:
        raise UnattributableCodeError(
            f"the cffi library {name!r} is not the ``lib`` of a loaded extension module (an "
            "``ffi.dlopen()`` library?): the compiled code it calls cannot be attributed to a "
            "binary, so the node is uncacheable (graph.md, 'Compiled code')"
        )
    if not _is_extension_file(g.get("__file__")):
        raise UnattributableCodeError(
            f"the cffi library {name!r} is held by the module {g.get('__name__')!r}, which "
            "has no extension binary of its own (a submodule another extension creates): "
            "the compiled code it calls cannot be attributed to a binary, so the node is "
            "uncacheable (graph.md, 'Compiled code')"
        )
    return {"cffi_lib": name, **_compiled(v, lambda: _module_code_identity(mod, name), stack, w)}


def _is_capsule(x: Any) -> bool:
    return type(x).__name__ == "PyCapsule" and type(x).__module__ == "builtins"


def _own_compiled(x: Any, mod: types.ModuleType) -> bool:
    """True for a compiled function defined by the extension module ``mod`` itself (bound to
    it, or a Cython function whose ``__globals__`` is its namespace): its binary is keyed."""
    if type(x) is types.BuiltinFunctionType:
        return getattr(x, "__self__", None) is mod
    return _is_cython_function(x) and getattr(x, "__globals__", None) is mod.__dict__


def _annotated(e: UncacheableNodeError, where: str, name: str) -> UncacheableNodeError:
    """``e`` with the place it arose and how to keep caching (O-R9-a): a global or attribute
    holding a logger, a lock or a cache makes a node uncacheable, and the reason says which
    and suggests ``runtime_state``. Compiled code that cannot be attributed to a binary
    (:class:`UnattributableCodeError`, e.g. an ``ffi.dlopen()`` library) gets the place but
    no such suggestion: it computes results. Only the innermost place is added; subclasses
    are passed through unchanged."""
    if getattr(e, "_placed", False):
        return e
    out: UncacheableNodeError
    if type(e) is UncacheableNodeError:
        out = UncacheableNodeError(
            f"{e} (held by {where} as {name!r}; if it does not affect results, add {name!r} "
            "to the node's runtime_state)"
        )
    elif type(e) is UnattributableCodeError:
        out = UnattributableCodeError(f"{e} (held by {where} as {name!r})")
    else:
        return e
    out._placed = True  # type: ignore[attr-defined]
    return out


class _OrphanImageError(UnattributableCodeError):
    """A loaded project extension image whose module left ``sys.modules``; a node
    process cannot load that image, so a process node fails."""

    def __init__(self, paths: list[str], message: str) -> None:
        super().__init__(message)
        self.paths = paths


class _ReachedThroughCompiledCode(UncacheableNodeError):
    """A value reached through a project extension's namespace cannot be canonicalised: the
    node is uncacheable, with a one-time :class:`CacheWarning` (O-R9-a)."""


def _extension_namespace(
    name: str, mod: types.ModuleType, stack: tuple[int, ...], w: _Walk
) -> dict[str, Any]:
    """Every global of the project extension module ``mod`` by value, as
    the globals of a module held as a value are, functions as members (code, defaults,
    closures and the globals their code references, transitively): helpers it imported
    (plain, ``lru_cache``-wrapped, ``partial``, callable objects, classes), data it imported
    (``from consts import GAIN``), modules, and compiled code of other extensions. Left out:
    dunder bookkeeping, capsules (C pointers; the binaries they point into are keyed:
    :func:`_project_extensions`), and the module's own compiled functions, which its binary
    covers. Another project extension module held there is named only; it is keyed by
    :func:`_project_extensions` itself. Cycles end at the module."""
    if id(mod) in stack:
        return {"recursive": name}
    stack = (*stack, id(mod))
    g = mod.__dict__
    out: list[list[Any]] = []
    for k in sorted(g):
        if k.startswith("__") and k.endswith("__"):
            continue
        x = g[k]
        if _own_compiled(x, mod) or _is_capsule(x):
            continue
        if k in w.runtime:
            out.append([k, {"runtime_state": True}])
            continue
        if _is_module(x):
            xn = getattr(x, "__name__", None)
            if isinstance(xn, str) and _is_project_extension(xn, x):
                w.reached.add(id(x))  # its compiled code is reachable from here
                out.append([k, {"project_extension": xn}])
                continue
        w.deep[0] += 1
        try:
            out.append([k, _canon(x, stack, w, g, member=True)])
        except UnattributableCodeError:
            raise
        except _LazyLinkError:
            raise  # names what a node process can load to compute the same identity
        except UncacheableNodeError as e:
            a = _annotated(e, f"the project extension module {name!r}", k)
            raise _ReachedThroughCompiledCode(str(a)) from e
        finally:
            w.deep[0] -= 1
    return {"module": name, "globals": out}


def _loaded_project_extensions() -> list[tuple[str, types.ModuleType]]:
    """``(name, module)`` of every loaded project extension module, sorted by name, each
    module once (under its own ``__name__`` if registered so). Computed once per
    :func:`_identity_pass` (one ``compute_inputs``), otherwise on each call."""
    cache = getattr(_identity_local, "pass_cache", None)
    if cache is not None and "project_extensions" in cache:
        return cache["project_extensions"]
    seen: dict[int, tuple[str, types.ModuleType]] = {}
    for n, m in sorted(_loaded_extension_modules(), key=lambda nm: nm[0]):
        if not _is_project_extension(n, m):
            continue
        if id(m) not in seen or getattr(m, "__name__", None) == n:
            seen[id(m)] = (n, m)
    got = sorted(seen.values(), key=lambda nm: nm[0])
    if cache is not None:
        cache["project_extensions"] = got
    return got


#: Extension suffixes that name the interpreter (``.cpython-313-darwin.so``,
#: ``.abi3.so``): an image with one is an extension module, not a linked library.
_TAGGED_EXT_SUFFIXES = tuple(
    sfx for sfx in importlib.machinery.EXTENSION_SUFFIXES if sfx not in (".so", ".pyd")
)


#: ``[stamp, orphan image ids]`` of the last :func:`_orphan_project_images` computation.
_orphan_cache: list[Any] = []


def _orphan_project_images() -> list[str]:
    """Paths of loaded project extension binaries that back no module in ``sys.modules``
    (a module removed from ``sys.modules`` after another extension took a capsule of
    it; the image stays loaded and its code callable), sorted. Only images with an
    interpreter-tagged suffix are recognised. Cached per pass and under a stamp."""
    cache = getattr(_identity_local, "pass_cache", None)
    if cache is not None and "orphans" in cache:
        return cache["orphans"]  # type: ignore[no-any-return]
    # unchanged while the loaded images and sys.modules are (count, size, module ids)
    mods = list(sys.modules.values())
    count = _native.image_count()
    stamp = None if count is None else (count, len(mods), sum(map(id, mods)))
    if stamp is not None and _orphan_cache and _orphan_cache[0] == stamp:
        got: list[str] = _orphan_cache[1]
        if cache is not None:
            cache["orphans"] = got
        return got
    images = _native.loaded_images()
    out: list[str] = []
    if images:
        files = set()
        for m in mods:
            if _is_module(m) and type(m).__name__ != "_LazyModule":
                f = _module_dict(m).get("__file__")
                if _is_extension_file(f):
                    files.add(os.path.realpath(f))
        skip = (*_site_dirs(), *_stdlib_dirs())
        for path, base in images:
            if not path.endswith(_TAGGED_EXT_SUFFIXES):
                continue
            real = os.path.realpath(path)
            if real in files or _under(real, skip) or _is_interpreter_image(path, base):
                continue
            out.append(path)
    out.sort()
    if stamp is not None:
        _orphan_cache[:] = [stamp, out]
    if cache is not None:
        cache["orphans"] = out
    return out


def _project_extensions(stack: tuple[int, ...], w: _Walk) -> list[dict[str, Any]]:
    """The loaded project extension modules, for a node whose walk reached compiled code of
    one. Which other extension a compiled function calls, and which values it reads,
    cannot always be read: Cython ``cimport`` and other capsules (``PyCapsule_Import``) keep
    the callee's function pointers in C statics, outside every namespace, and an extension
    may store a callback or a value into another one's C statics at start-up. So
    every loaded project extension is keyed by its binary (with the libraries it links) and
    its whole namespace by value (:func:`_extension_namespace`), sorted by name; a value
    there without a canonical form makes the node uncacheable, with a reason naming the
    extension and the name (``runtime_state`` restores caching). Each namespace is
    canonicalised once per :func:`_identity_pass` (one ``compute_inputs``) for all the
    nodes that need it. A project extension image still loaded whose module left
    ``sys.modules`` makes the node uncacheable (:func:`_orphan_project_images`)."""
    out: list[dict[str, Any]] = []
    for n, m in _loaded_project_extensions():
        ident, _ = _identity_and_projects(m, lambda m=m, n=n: _module_code_identity(m, n))
        out.append({"code": ident, **_pass_namespace(n, m, w)})
    orphans = _orphan_project_images()
    if orphans:
        raise _OrphanImageError(
            orphans,
            f"the project extension binary {orphans[0]} is loaded, but no module in "
            "sys.modules has it (removed after import?): its code stays callable (through a "
            "capsule another extension took) and reads a namespace that can no longer be "
            "keyed, so the node is uncacheable until the process is restarted (graph.md, "
            "'Compiled code')",
        )
    return out


def _pass_namespace(name: str, mod: types.ModuleType, w: _Walk) -> dict[str, Any]:
    """:func:`_extension_namespace` of ``mod`` for walk ``w``. It does not depend on the node
    (canonicalised with its own walk from an empty stack), only on ``w.runtime``, so it is
    computed once per pass; the sentinels it met are renumbered into ``w``."""
    cache = getattr(_identity_local, "pass_cache", None)
    key = ("namespace", id(mod), w.runtime)
    hit = cache.get(key) if cache is not None else None
    if hit is None or hit[0] is not mod:
        own = _Walk(runtime=w.runtime)
        try:
            hit = (mod, _extension_namespace(name, mod, (), own), list(own.sentinels), None)
        except UncacheableNodeError as e:
            hit = (mod, None, None, e)
        if cache is not None:
            cache[key] = hit
    if hit[3] is not None:
        raise hit[3]
    form, order = hit[1], hit[2]
    return _renumber_sentinels(form, order, w) if order else form  # type: ignore[no-any-return]


def _renumber_sentinels(form: Any, order: list[int], w: _Walk) -> Any:
    """``form`` with each ``{"sentinel": i}`` (index ``i`` of the object ``order[i]``)
    renumbered as walk ``w`` numbers that object."""
    if type(form) is dict:
        if len(form) == 1 and type(form.get("sentinel")) is int:
            oid = order[form["sentinel"]]
            return {"sentinel": w.sentinels.setdefault(oid, len(w.sentinels))}
        return {k: _renumber_sentinels(v, order, w) for k, v in form.items()}
    if type(form) is list:
        return [_renumber_sentinels(x, order, w) for x in form]
    return form


def loaded_project_extension_files() -> list[tuple[str, str | None]]:
    """``(name, file)`` of every loaded project extension module, for a spawned node
    process to load before it checks the implementation identity."""
    return [(n, _module_dict(m).get("__file__")) for n, m in _loaded_project_extensions()]


def load_project_extensions(exts: list[tuple[str, str | None]]) -> None:
    """Import the project extension modules ``exts`` (from
    :func:`loaded_project_extension_files` in the parent process) in a spawned node process:
    by name if the name finds the parent's file, otherwise from that file (another module of
    the same name may come first on this process's ``sys.path``). Raises ``ImportError`` naming
    the module if neither works: the node then fails; it is never run under a key that
    describes other code."""
    import importlib
    import importlib.util

    for n, f in exts:
        if n in sys.modules:
            continue
        err: BaseException | None = None
        try:
            # by name only if the name finds the parent's file; otherwise another module of
            # that name earlier on sys.path would be loaded
            spec = importlib.util.find_spec(n)
            origin = getattr(spec, "origin", None)
            if f is None or (origin and os.path.realpath(origin) == os.path.realpath(f)):
                importlib.import_module(n)
                continue
        except Exception as e:
            err = e
        spec = importlib.util.spec_from_file_location(n, f) if f else None
        if spec is not None and spec.loader is not None:
            try:
                mod = importlib.util.module_from_spec(spec)
                sys.modules[n] = mod
                spec.loader.exec_module(mod)
                continue
            except Exception as e:
                sys.modules.pop(n, None)
                err = e
        raise ImportError(
            f"the node process could not load the project extension module {n!r} ({f}) that "
            f"the engine's process had loaded and the cache key covers: {err}"
        ) from err


class _identity_pass:
    """Within this context (one ``Engine.compute_inputs``) the list of loaded project
    extension modules is computed once on this thread."""

    def __enter__(self) -> None:
        self._prev = getattr(_identity_local, "pass_cache", None)
        _identity_local.pass_cache = {}

    def __exit__(self, *exc: object) -> None:
        _identity_local.pass_cache = self._prev


def _canon_function(
    f: types.FunctionType, stack: tuple[int, ...], w: _Walk, *, with_globals: bool
) -> dict[str, Any]:
    cells = []
    for name, cell in zip(f.__code__.co_freevars, f.__closure__ or (), strict=True):
        try:
            val = cell.cell_contents
        except ValueError:  # cell not yet bound
            cells.append([name, {"unbound": True}])
            continue
        cells.append([name, _canon(val, stack, w, f.__globals__)])
    out: dict[str, Any] = {
        "function": _code_digest(f.__code__),
        "defaults": _canon(f.__defaults__, stack, w, f.__globals__),
        "kwdefaults": _canon(f.__kwdefaults__, stack, w, f.__globals__),
        "closure": cells,
    }
    origin = _globals_origin(f.__globals__)
    if origin is not None:  # the helpers it calls are fixed by its distribution / stdlib
        out["origin"] = origin
    wrapped = f.__dict__.get("__wrapped__")
    if wrapped is not None:  # functools.wraps: the wrapped function is behaviour too
        out["wrapped"] = _canon(wrapped, stack, w, f.__globals__, member=with_globals)
    if with_globals:
        out["globals"] = _referenced_globals(f, stack, w)
    return out


class _LazyLinkError(UncacheableNodeError):
    """An attribute chain reaches code that only importing a module, or calling a module's
    ``__getattr__``, would show: a project submodule not imported yet, or an attribute a
    module provides through ``__getattr__`` (graph.md, issue #185). ``links`` are the
    ``(module, attribute, kind)`` to resolve, so that a node process or a worker whose engine
    had them loaded can load them and compute the same identity
    (:func:`identity_after_lazy_links`). A :class:`CacheWarning` is emitted once."""

    def __init__(self, message: str, links: list[tuple[str, str, str]]) -> None:
        super().__init__(message)
        self.links = links


@dataclass(frozen=True)
class _PendingNamespace:
    """A namespace package not imported yet, met on an attribute chain: it has no code of
    its own; the chain is resolved further through its search path."""

    name: str
    search: tuple[str, ...]


def _not_executed(m: types.ModuleType) -> bool:
    """True for a module made by ``importlib.util.LazyLoader`` whose code has not run yet: it
    is registered, but its namespace holds only import bookkeeping until first use."""
    t = type(m)
    return t.__name__ == "_LazyModule" and t.__module__ == "importlib.util"


def _dynamic_module_type(m: types.ModuleType) -> bool:
    """True if the class of module ``m`` (a ``ModuleType`` subclass, as set by
    ``sys.modules[__name__].__class__ = ...``) defines ``__getattr__`` or
    ``__getattribute__``: it may provide names its namespace does not hold."""
    return any(
        "__getattr__" in c.__dict__ or "__getattribute__" in c.__dict__
        for c in type(m).__mro__
        if c is not types.ModuleType and c is not object
    )


def _find_submodule_spec(fullname: str, search: Iterable[str]) -> Any:
    """The spec the import system would use for ``fullname``, a submodule of a package whose
    ``__path__`` is ``search``, found by asking the ``sys.meta_path`` finders as
    :func:`importlib.util.find_spec` does once the parent package is imported. Unlike
    ``find_spec`` it neither imports the parent nor looks in ``sys.modules``: the standard
    finders only locate files, so no module code runs, and the answer does not depend on
    what is loaded."""
    path = list(search)
    for finder in list(sys.meta_path):
        find = getattr(finder, "find_spec", None)
        if find is None:
            continue
        spec = find(fullname, path, None)
        if spec is not None:
            return spec
    return None


def _submodule_link(
    fullname: str, loaded: types.ModuleType | None, spec: Any
) -> tuple[str, Any]:
    """An attribute-chain link to the submodule ``fullname``: ``loaded`` is the submodule if
    it is imported (then ``spec`` is None), else ``spec`` is where the import system would
    load it from. Returns

    * ``("installed", (form, loaded))`` for a submodule of the stdlib, AeroForge or an
      installed distribution (a file its ``RECORD`` vouches for): ``form`` is its origin,
      read from its file; :func:`_referenced_globals` keys the chain by it where the
      submodule is not imported, and follows ``loaded`` by value where it is;
    * ``("value", loaded)``: a loaded submodule of project code, followed through its
      namespace like any module;
    * ``("value", _PendingNamespace)``: a namespace package not imported yet (no code of
      its own; the chain goes on through its search path).

    Raises :class:`_LazyLinkError` for a project submodule that is not imported: what the
    chain reaches in it (a function it defines, re-exports, or makes at import) cannot be
    known without running its code."""
    if loaded is not None and _not_executed(loaded):  # keyed as before it is executed
        loaded, spec = None, _module_dict(loaded).get("__spec__")
    if loaded is not None:
        d = _module_dict(loaded)
        file = d.get("__file__")
        path = os.path.realpath(file) if isinstance(file, str) else None
        s = d.get("__spec__")
        spec_origin = getattr(s, "origin", None) if s is not None else None
    else:
        spec_origin = getattr(spec, "origin", None)
        has_file = bool(getattr(spec, "has_location", False)) and isinstance(spec_origin, str)
        path = os.path.realpath(spec_origin) if has_file else None
    origin = _path_origin(fullname, path, spec_origin)
    if origin is not None:
        return "installed", ({"submodule": fullname, "origin": origin}, loaded)
    if loaded is not None:
        return "value", loaded
    parent, _, attr = fullname.rpartition(".")
    search = getattr(spec, "submodule_search_locations", None)
    if spec_origin is None and search is not None:  # a namespace package: no code of its own
        try:
            # a nested namespace path is computed from its parent, which is not imported
            return "value", _PendingNamespace(fullname, tuple(search))
        except Exception:
            raise _LazyLinkError(
                f"the namespace package {fullname!r}, not imported yet",
                [(parent, attr, "submodule")],
            ) from None
    raise _LazyLinkError(
        f"the submodule {fullname!r}, project code not imported yet", [(parent, attr, "submodule")]
    )


def _chain_link(val: Any, attr: str, assume: frozenset[str] = frozenset()) -> tuple[str, Any]:
    """The next link of an attribute chain: attribute ``attr`` of the module ``val`` (or of a
    :class:`_PendingNamespace`). Read without importing anything or calling a module
    ``__getattr__``: ``("value", v)`` for an attribute in the module's namespace (followed
    further if it is a module), a submodule as :func:`_submodule_link` gives it, or
    ``("unresolved", None)`` for a name the module neither holds nor can import (the code
    fails there unless something sets it first). Raises :class:`_LazyLinkError` for a name
    only the module's ``__getattr__`` (or its class's) can provide. An installed submodule
    named in ``assume`` is given as not imported even where it is."""
    if type(val) is _PendingNamespace:
        fullname = f"{val.name}.{attr}"
        try:
            spec = _find_submodule_spec(fullname, val.search)
        except Exception:
            parent, _, name = val.name.rpartition(".")
            raise _LazyLinkError(
                f"the namespace package {val.name!r}, not imported yet", [(parent, name, "submodule")]
            ) from None
        if spec is None:
            return "unresolved", None
        return _submodule_link(fullname, None, spec)
    d = _module_dict(val)
    name = d.get("__name__")
    package = isinstance(name, str) and "__path__" in d and _registered_module(name) is val
    fullname = f"{name}.{attr}"
    if attr in d:
        v = d[attr]
        if package and _is_module(v) and _registered_module(fullname) is v:
            kind, got = _submodule_link(fullname, v, None)
            if kind == "installed" and fullname in assume:
                return kind, (got[0], None)  # keyed as the engine's process keyed it
            return kind, got
        return "value", v
    if package:
        spec = _find_submodule_spec(fullname, d["__path__"])
        if spec is not None:
            return _submodule_link(fullname, None, spec)
    if _not_executed(val):
        raise _LazyLinkError(
            f"{fullname!r}, in a module whose code has not run yet (importlib.util.LazyLoader)",
            [(str(name), attr, "attribute")],
        )
    if "__getattr__" in d or _dynamic_module_type(val):
        raise _LazyLinkError(
            f"{fullname!r}, which only the module's __getattr__ provides",
            [(str(name), attr, "attribute")],
        )
    return "unresolved", None


def _referenced_globals(f: types.FunctionType, stack: tuple[int, ...], w: _Walk) -> Any:
    """Current values of the globals ``f``'s code references, resolved in ``f.__globals__``
    (and the builtins), following attribute chains through modules (``helpers.f``).

    A chain is followed through the namespaces of loaded modules and keyed by the value it
    reaches. A submodule of the stdlib, AeroForge or an installed distribution that is not
    imported yet (issue #185) is keyed by its own origin, read from its file, and listed in
    ``w.lazy``; once it is imported the chain is followed through it by value, so that key
    changes once when it loads. A link that cannot be keyed without running module code (a
    project submodule not imported yet, a name only a module ``__getattr__`` provides) makes
    the node uncacheable (:class:`_LazyLinkError`)."""
    g = f.__globals__
    b = g.get("__builtins__", builtins)
    bdict = b if isinstance(b, dict) else getattr(b, "__dict__", builtins.__dict__)
    out: dict[str, Any] = {}
    where = f"a global of {g.get('__name__', '?')!r} read by {f.__qualname__}"
    for chain in _global_chains(f.__code__):
        head = chain[0]
        if head in w.runtime:
            out[head] = {"runtime_state": True}
            continue
        if head in g:
            val = g[head]
        elif head in bdict:
            val = bdict[head]
        else:
            out[head] = {"unresolved": True}
            continue
        path = [head]
        form: Any = None
        for attr in chain[1:]:
            if not (_is_module(val) or type(val) is _PendingNamespace):
                break
            path.append(attr)
            try:
                kind, got = _chain_link(val, attr, w.assume)
            except _LazyLinkError as e:
                mod, name, k = e.links[0]
                fix = (
                    f"import {mod}.{name} at module level"
                    if k == "submodule"
                    else f"import what provides it at module level ('from {mod} import {name}')"
                )
                raise _LazyLinkError(
                    f"the attribute chain {'.'.join(path)!r} ({where}) reaches {e}: what it "
                    f"names is known only by running module code, so the node is uncacheable "
                    f"while it is not loaded ({fix})",
                    [*w.lazy, *e.links],
                ) from e
            except UncacheableNodeError:
                raise
            except Exception as e:  # a finder failed: the link cannot be told
                raise UncacheableNodeError(
                    f"the attribute chain {'.'.join(path)!r} ({where}) could not be resolved "
                    f"without importing it: {type(e).__name__}: {e}"
                ) from e
            if kind == "installed":
                sub_form, loaded = got
                if loaded is None:  # not imported: keyed by its own origin
                    parent, _, name = sub_form["submodule"].rpartition(".")
                    if (parent, name, "submodule") not in w.lazy:
                        w.lazy.append((parent, name, "submodule"))
                    form = sub_form
                    break
                val = loaded  # imported: followed by value
                continue
            if kind == "unresolved":
                form = {"unresolved": True}
                break
            val = got
        if form is None and type(val) is _PendingNamespace:  # the chain ends there
            parent, _, name = val.name.rpartition(".")
            raise _LazyLinkError(
                f"the attribute chain {'.'.join(path)!r} ({where}) ends at the namespace "
                f"package {val.name!r}, not imported yet: the node is uncacheable while it is "
                f"not loaded (import {val.name} at module level)",
                [*w.lazy, (parent, name, "submodule")],
            )
        if form is None:
            try:
                form = _canon(val, stack, w, g)
            except UncacheableNodeError as e:
                raise _annotated(e, where, head) from e
        out[".".join(path)] = form
    return [[k, out[k]] for k in sorted(out)]


def _resolve_lazy_link(link: tuple[str, str, str]) -> None:
    """Load what a :class:`_LazyLinkError` link names: import the submodule, or read the
    attribute through the module's ``__getattr__``."""
    import importlib

    mod, attr, kind = link
    if kind == "submodule":
        importlib.import_module(f"{mod}.{attr}")
    else:
        getattr(importlib.import_module(mod), attr)


def identity_after_lazy_links(
    cls: type[AnalysisNode],
    ident: dict[str, Any],
    want: str | None,
    not_imported: Iterable[str] = (),
) -> dict[str, Any]:
    """``ident`` (this process's :func:`implementation_identity` of ``cls``), or, if it is
    not ``want`` because a submodule or a module attribute the engine's process had loaded is
    not loaded here (``lazy_links``), the identity once they are loaded. Used where the node
    is about to run anyway (a node process, a worker), so loading them runs no code the node
    would not. Loading errors leave the identity as it is: the caller then refuses to run
    the node. ``not_imported`` is passed on to :func:`implementation_identity`."""
    seen: set[tuple[str, str, str]] = set()
    while want is not None and ident.get("code") != want:
        todo = [tuple(x) for x in ident.get("lazy_links", ()) if tuple(x) not in seen]
        if not todo:
            break
        for link in todo:
            seen.add(link)  # type: ignore[arg-type]
            try:
                _resolve_lazy_link(link)  # type: ignore[arg-type]
            except Exception:
                return ident
        ident = implementation_identity(cls, not_imported=not_imported)
    return ident


def _canon_module(m: types.ModuleType, stack: tuple[int, ...], w: _Walk) -> dict[str, Any]:
    """A module used as a value (a class attribute, a global used without an attribute
    chain): its origin, or for project code its source digest and every public global by
    current value (functions and classes defined in it followed recursively)."""
    name = getattr(m, "__name__", "?")
    registered = _registered_module(name) is m
    origin = _module_origin(name) if registered else None
    if origin is not None:
        return {"module": name, "origin": origin}
    if _is_project_extension(name, m):
        w.reached.add(id(m))  # its compiled code is reachable through it
    out: dict[str, Any] = {}
    for k in sorted(m.__dict__):
        if k.startswith("__") and k.endswith("__"):
            continue  # interpreter bookkeeping (__name__, __loader__, __builtins__, ...)
        try:
            out[k] = (
                {"runtime_state": True}
                if k in w.runtime
                else _canon(m.__dict__[k], stack, w, m.__dict__)
            )
        except UncacheableNodeError as e:
            raise _annotated(e, f"the module {name!r}", k) from e
    return {
        "module": name,
        "file": _module_source_digest(name) if registered else None,
        "globals": [[k, out[k]] for k in out],
    }


#: Enum bookkeeping derived from the members (hashed explicitly as ``members``).
_ENUM_DERIVED = frozenset(
    {
        "_member_names_",
        "_member_map_",
        "_value2member_map_",
        "_hashable_values_",
        "_unhashable_values_",
        "_unhashable_values_map_",
    }
)
#: Per-member attributes that enum sets itself.
_ENUM_MEMBER_SKIP = frozenset({"_name_", "_value_", "__objclass__", "_sort_order_"})


def _pydantic_bookkeeping(k: str) -> bool:
    """Class-dict entries pydantic generates from the class definition. What they encode
    is hashed through the core schema (validators, serializers, defaults, nested models),
    the JSON Schema and the user-written attributes instead."""
    return k.startswith("__pydantic_") or k in ("__signature__", "__class_vars__")


def _core_view(node: Any) -> Any:
    """A pydantic core schema with what is not behaviour removed: ``metadata`` (JSON-Schema
    hooks, hashed through the JSON Schema digest) and the ``:<id>`` suffix pydantic appends
    to ``ref`` strings (an object address, different in every process)."""
    if isinstance(node, dict):
        out = {}
        for k, x in node.items():
            if k == "metadata":
                continue
            if k in ("ref", "schema_ref", "model_ref") and isinstance(x, str):
                x = re.sub(r":\d+$", "", x)
            out[k] = _core_view(x)
        return out
    if isinstance(node, list):
        return [_core_view(x) for x in node]
    return node


def _canon_class(
    v: type, stack: tuple[int, ...], w: _Walk, ns: dict[str, Any] | None
) -> dict[str, Any]:
    """A class: by origin (stdlib, platform, installed distribution: :func:`_class_origin`),
    or, for project code, by content. Content is every attribute resolved across the MRO up
    to the first base with an origin (:func:`_class_attrs`); for enum classes also the
    members (values and per-member state); for pydantic models also the JSON Schema and the
    core schema, which holds every validator, serializer, default factory and nested model.
    Every class also carries its metaclass when that is not ``type``: the
    metaclass's ``__call__`` runs on ``v()``, its other methods on class attribute access."""
    if issubclass(v, AnalysisNode) and v is not AnalysisNode:
        return {"node": _identity_doc(v, stack)}  # metaclass and cycles handled there
    out = _canon_class_body(v, stack, w, ns)
    meta = type(v)
    if meta is not type and "recursive" not in out and not _metaclass_keyed(v, meta, out):
        out["metaclass"] = _canon_class(meta, (*stack, id(v)), w, ns)
    return out


def _origin_source(origin: Any) -> Any:
    """An origin without the digest of the module file (``file``): what fixes every file of
    the stdlib, the platform package or a distribution (its ``RECORD`` hash)."""
    return {k: x for k, x in origin.items() if k != "file"} if isinstance(origin, dict) else origin


def _compiled_class_members(
    t: type, project: bool, stack: tuple[int, ...], w: _Walk
) -> list[list[Any]]:
    """What a compiled heap type's own namespace holds besides its compiled code:
    for a class of a project extension (``project``) every value by value
    (Python functions however wrapped, callable objects, data, other extensions' functions),
    as members; for another compiled class (installed: its ``RECORD`` covers its Python
    code) the Python functions only. Left out: bookkeeping entries, descriptors bound to the
    type, capsules (Cython's ``__pyx_vtable__``) and the compiled functions
    :func:`_type_code` already keys."""
    mod = _registered_module(_modname(t) or "")
    own = mod.__dict__ if mod is not None else None
    out: list[list[Any]] = []
    for k, x in sorted(t.__dict__.items()):
        if k in _IDENTITY_SKIP or _is_capsule(x):
            continue
        if type(x) in _BOUND_DESCRIPTORS and getattr(x, "__objclass__", None) is t:
            continue
        f = x.__func__ if isinstance(x, staticmethod | classmethod) else x
        if type(f) is types.BuiltinFunctionType or _is_cython_function(f):
            continue  # keyed by _type_code
        if not (project or _is_python_code(x)):
            continue
        if k in w.runtime:
            out.append([k, {"runtime_state": True}])
            continue
        w.deep[0] += project
        try:
            out.append([k, _canon(x, stack, w, own, member=True)])
        except UnattributableCodeError:
            raise
        except _LazyLinkError:
            raise  # names what a node process can load to compute the same identity
        except UncacheableNodeError as e:
            a = _annotated(e, f"the compiled class {_qualname(t)}", k)
            raise (_ReachedThroughCompiledCode(str(a)) if project else a) from e
        finally:
            w.deep[0] -= project
    return out


def _metaclass_keyed(v: type, meta: type, out: dict[str, Any]) -> bool:
    """True if ``v``'s canonical form ``out`` already keys its metaclass ``meta``: ``v`` is
    keyed by an origin whose source is also ``meta``'s (the same distribution: pydantic's
    ``ModelMetaclass``; the stdlib: ``ABCMeta``), or a base whose identity ``out`` contains has the same metaclass (a C
    type's bases; the bases a project class records by origin or as C types)."""
    if "origin" in out:  # the same distribution (its RECORD hash covers every file), stdlib
        mo = _class_origin(meta) if not _is_c_type(meta) else None
        return mo is not None and _origin_source(mo) == _origin_source(out["origin"])
    if "c" in out:
        return any(type(b) is meta for b in v.__bases__ if b is not object)
    return any(
        type(c) is meta and (_is_c_type(c) or _class_origin(c) is not None)
        for c in v.__mro__[1:]
        if c is not object
    )


def _canon_class_body(
    v: type, stack: tuple[int, ...], w: _Walk, ns: dict[str, Any] | None
) -> dict[str, Any]:
    qn = _qualname(v)
    if _is_c_type(v):
        # a C type (static or heap): keyed by the code that defines it (the
        # interpreter, or the extension binary with its distribution's identity), and by
        # its bases, whose code it inherits and which may lie in other binaries; a
        # compiled class holding Python functions also by those
        if id(v) in stack:
            return {"recursive": qn}
        stack = (*stack, id(v))
        ident, projects = _identity_and_projects(
            v, lambda: _compute_c_code_identity(v, v.__name__, _modname(v), qn)
        )
        w.reached.update(id(m) for _, m in projects)
        out: dict[str, Any] = {"class": qn, "c": ident}
        bases = [b for b in v.__bases__ if b is not object]
        if bases:
            out["bases"] = [_canon_class(b, stack, w, ns) for b in bases]
        if v.__flags__ & _HEAPTYPE:
            members = _compiled_class_members(v, bool(projects), stack, w)
            if members:
                out["python"] = members
        return out
    origin = _class_origin(v)
    if origin is not None:
        return {"class": qn, "origin": origin}
    if id(v) in stack:
        return {"recursive": qn}
    stack = (*stack, id(v))
    if issubclass(v, BaseModel) and v is not BaseModel:
        return {
            "model": qn,
            "schema": _schema_digest(v),
            "core": _canon(_core_view(v.__pydantic_core_schema__), stack, w, ns),
            "private": [
                [
                    k,
                    _canon(getattr(p, "default", None), stack, w, ns),
                    _canon(getattr(p, "default_factory", None), stack, w, ns),
                ]
                for k, p in (v.__dict__.get("__private_attributes__") or {}).items()
            ],
            "attrs": _class_attrs(
                v,
                stack,
                w,
                base={object},
                skip=lambda k: _pydantic_bookkeeping(k) or k == "__private_attributes__",
            ),
        }
    if issubclass(v, enum.Enum):
        members = []
        for name, m in v.__members__.items():
            extra = {k: x for k, x in vars(m).items() if k not in _ENUM_MEMBER_SKIP}
            members.append([name, _canon(m.value, stack, w, ns), _canon(extra, stack, w, ns)])
        names = frozenset(v.__members__)
        return {
            "enum_class": qn,
            "members": members,
            "attrs": _class_attrs(
                v, stack, w, base={object}, skip=lambda k: k in _ENUM_DERIVED or k in names
            ),
        }
    return {"class": qn, "attrs": _class_attrs(v, stack, w, base={object})}


def _canon_self(v: Any, stack: tuple[int, ...], w: _Walk, ns: dict[str, Any] | None) -> Any:
    """The object a method is bound to. An instance of a Python class (no compiled class in
    its MRO but ``object``) is keyed by its class and instance state even without a call or
    descriptor hook: the method runs on it (``partial(S().run)``)."""
    t = type(v)
    if (
        isinstance(v, type)
        or _is_module(v)
        or any(c is not object and _is_c_type(c) for c in t.__mro__)
        or id(v) in stack
    ):
        return _canon(v, stack, w, ns)
    try:
        return _canon(v, stack, w, ns)
    except UnattributableCodeError:
        raise
    except UncacheableNodeError:
        stack = (*stack, id(v))
        return {
            "object": _canon_class(t, stack, w, ns),
            "state": _canon(_instance_state(v), stack, w, ns),
        }


def _canon_object(v: Any, stack: tuple[int, ...], w: _Walk, ns: dict[str, Any] | None) -> Any:
    """Python-defined callable objects and descriptors: their class plus instance state."""
    t = type(v)
    hooks = ("__call__", "__get__", "__set__", "__delete__")
    if any(c is not object and _is_c_type(c) for c in t.__mro__) or not any(
        isinstance(getattr(t, h, None), types.FunctionType) for h in hooks
    ):
        raise UncacheableNodeError(f"cannot canonicalise a {_qualname(t)}")
    return {
        "object": _canon_class(t, stack, w, ns),
        "state": _canon(_instance_state(v), stack, w, ns),
    }


def _modname(t: Any) -> str | None:
    """``t.__module__`` if it is a string; None otherwise. A heap type made by
    ``PyType_FromSpec`` with an undotted name has no ``__module__`` at all."""
    name = getattr(t, "__module__", None)
    return name if isinstance(name, str) else None


def _qualname(t: type) -> str:
    return f"{_modname(t)}.{t.__qualname__}"


def _schema_digest(model: type[BaseModel]) -> str:
    try:
        schema = model.model_json_schema()
    except Exception as e:  # e.g. arbitrary types: the identity cannot be computed
        raise UncacheableNodeError(f"no JSON Schema for {_qualname(model)}: {e}") from e
    return hashlib.sha256(json.dumps(schema, sort_keys=True).encode("utf-8")).hexdigest()


def _class_attrs(
    cls: type,
    stack: tuple[int, ...],
    w: _Walk,
    *,
    base: set[type],
    skip: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Every attribute of ``cls`` resolved across its MRO, excluding the classes in ``base``.

    Each value is canonicalised by its current value (:func:`_canon`): methods and other
    functions by their code, closure values and referenced globals; descriptors and
    callable objects by their underlying functions and state; data by value. A value that
    cannot be canonicalised raises :class:`UncacheableNodeError`, except names declared in
    ``runtime_state``, which are recorded by name only. Bases (other than ``cls`` itself)
    that come from the stdlib, the platform or an installed distribution, and C types, are
    recorded by their identity (:func:`_canon_class`) in ``__bases_by_origin__`` instead of
    being walked; ``skip`` names further class-dict entries to leave out.
    """
    resolved: dict[str, tuple[Any, type]] = {}
    by_origin: list[Any] = []
    for c in reversed(cls.__mro__):
        if c in base:
            continue
        if c is not cls and (_is_c_type(c) or _class_origin(c) is not None):
            by_origin.append(_canon_class(c, stack, w, None))
            continue
        for k, v in c.__dict__.items():
            if k not in _IDENTITY_SKIP and not (skip is not None and skip(k)):
                resolved[k] = (v, c)
    out: dict[str, Any] = {}
    for k in sorted(resolved):
        v, owner = resolved[k]
        owner_mod = _modname(owner)
        mod = _registered_module(owner_mod) if owner_mod is not None else None
        ns = mod.__dict__ if mod is not None else None
        if k in w.runtime and k not in _DECLARED:
            out[k] = {"runtime_state": True}
        elif k in ("produces", "settings_model"):
            out[k] = None if v is None else _canon(v, stack, w, ns)
        else:
            try:
                out[k] = _canon(v, stack, w, ns, member=True)
            except UncacheableNodeError as e:
                raise _annotated(e, f"the class {_qualname(owner)}", k) from e
    if by_origin:
        out["__bases_by_origin__"] = by_origin
    return out


def _module_source_digest(modname: str) -> str | None:
    """SHA-256 of the file of module ``modname`` (``.py`` source or a compiled extension),
    or None if it has no readable file (``exec``-created or ``-c`` code, notebooks).

    This digest is supplementary: the code that runs is identified by the code objects,
    closure values and referenced globals hashed in :func:`implementation_identity`. The
    digest additionally makes *any* edit of a module (including code reached only
    dynamically, e.g. ``globals()[name]``) re-run its nodes. It is read from disk the first
    time it is needed after the module was (re)loaded (in practice while the module
    executes, because node classes compute their identity at creation) and then cached for
    that module object and spec, so editing the file later does not change the key of the
    code still loaded. A module edited on disk *between* its import and its first use
    (e.g. a mixin imported long before a subclass is created) gets the edited file's digest;
    see ``docs/modules/graph.md`` for what that leaves uncovered. ``\r\n`` is normalised to
    ``\n`` in ``.py`` files so checkouts on different platforms agree.
    """
    mod = _registered_module(modname)
    if mod is None:
        return None
    spec = getattr(mod, "__spec__", None)
    with _module_digest_lock:
        hit = _module_digest_cache.get(modname)
        if hit is not None and hit[0] is mod and hit[1] is spec:
            return hit[2]
    path = getattr(mod, "__file__", None)
    digest = _file_digest(str(path)) if isinstance(path, str) and path else None
    if digest is not None and _is_extension_file(path):
        _check_loaded_module(mod, str(path), modname)  # the loaded image was hashed
    with _module_digest_lock:
        _module_digest_cache[modname] = (mod, spec, digest)
    return digest


def _identity_doc(
    cls: type,
    stack: tuple[int, ...] = (),
    lazy: list[tuple[str, str, str]] | None = None,
    assume: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """The identity document of node class ``cls``; ``lazy`` receives the installed
    submodules not imported yet that its attribute chains are keyed through; those named in
    ``assume`` are keyed as not imported (:attr:`_Walk.assume`)."""
    if id(cls) in stack:
        return {"recursive": _qualname(cls)}
    stack = (*stack, id(cls))
    runtime = getattr(cls, "runtime_state", frozenset())
    if not isinstance(runtime, frozenset) or not all(isinstance(n, str) for n in runtime):
        raise UncacheableNodeError("runtime_state must be a frozenset of names")
    w = _Walk(runtime=runtime, assume=assume)
    framework = set(AnalysisNode.__mro__)
    mods = sorted({m for c in cls.__mro__ if c not in framework and (m := _modname(c))})
    doc: dict[str, Any] = {
        "class": _qualname(cls),
        "attrs": _class_attrs(cls, stack, w, base=framework),
        "modules": {m: _module_source_digest(m) for m in mods},
    }
    meta = type(cls)
    if meta is not type:
        if _is_c_type(meta) or _class_origin(meta) is not None:
            doc["metaclass"] = _canon_class(meta, stack, w, None)
        else:
            doc["metaclass"] = {
                "class": _qualname(meta),
                "attrs": _class_attrs(meta, stack, w, base={type, object}),
            }
            mm = type(meta)  # the metaclass's own metaclass, as for reached classes
            if mm is not type:
                doc["metaclass"]["metaclass"] = _canon_class(mm, (*stack, id(meta)), w, None)
    if w.reached:  # compiled code of a project extension was reached
        doc["project_extensions"] = _project_extensions(stack, w)
    if lazy is not None:
        lazy.extend(w.lazy)
    return doc


def implementation_identity(
    cls: type[AnalysisNode], *, not_imported: Iterable[str] = ()
) -> dict[str, Any]:
    """Implementation identity of a node class, computed from what will actually run.

    Returns ``{"class": module.qualname, "code": sha256 | None}`` and, for an uncacheable
    node, ``"uncacheable": reason``. ``code`` hashes, at call time (key schema ``/6``):

    * every attribute resolved across the MRO up to :class:`AnalysisNode` (mixins included)
      and across the metaclass's MRO up to ``type``, each by its current value: methods by
      a canonical digest of their code objects (bytecode, constants and nested code objects
      recursively, names, defaults, closure-cell values) plus the current values of the
      globals their code references (``LOAD_GLOBAL``, following ``module.attr`` chains,
      recursively through functions defined in the same namespace);
      ``staticmethod``/``classmethod``/``property``/``cached_property``/``lru_cache``/
      ``functools.wraps`` wrappers by the functions they wrap; Python-defined callable
      objects and descriptors by their class and instance state; data by value and exact
      type (subclasses of builtin types and of ``numpy.ndarray`` with their class and
      instance state; dicts in insertion order; ``frozenset``/``mappingproxy`` and the sign
      of NaN tagged apart; dataclass instances by class and fields);
    * compiled code (C functions, ufuncs, C types, Cython and pybind11 functions) by the
      binary that defines it (see :func:`_c_code_identity`); compiled code that cannot be
      attributed to a file makes the node uncacheable, with a one-time :class:`CacheWarning`;
    * every class and module reached (through a global, a closure, a default or a class
      attribute), from any module: project code by content (all attributes across the MRO,
      methods with their referenced globals; enum members and their state; pydantic JSON
      Schema and core schema, so validators, serializers, default factories and nested
      models), the stdlib by the interpreter version, installed distributions (a file listed
      with a matching hash in ``RECORD``) by name, version, ``RECORD`` hash and the module
      file's digest, AeroForge itself by the digest of its package tree (see
      :func:`_module_origin`);
    * an attribute chain through a submodule of the stdlib, AeroForge or an installed
      distribution that is not imported yet (``np.random.default_rng`` before
      ``numpy.random`` loads) by the submodule's origin, read from its file (key schema
      ``/13``); ``not_imported`` names those submodules (it enters the key, and a node
      process or a worker that has imported them keys them the same way) and
      ``lazy_links`` lists them for :func:`identity_after_lazy_links`. Once imported, the
      chain is followed by value, so the key changes once when the submodule loads. A
      project submodule that is not imported, or a name only a module's ``__getattr__``
      provides, makes the node uncacheable while it is not loaded, with a one-time
      :class:`CacheWarning`;
    * the JSON Schemas and core schemas of ``produces`` and ``settings_model``;
    * the source file of every module defining a class in that MRO (supplementary, see
      :func:`_module_source_digest`).

    Names listed in the class's ``runtime_state`` (class attributes or globals holding
    counters, caches, locks or loggers that do not affect outputs) are recorded by name only.

    Not covered (bump ``version``): globals read by *functions* defined in other project
    modules and reached through an attribute chain (their code is hashed, their globals are
    not), imports inside function bodies, code reached only dynamically
    (``getattr(obj, name)`` on objects not otherwise hashed, ``globals()[...]``, ``eval``),
    run-time patching of stdlib, AeroForge, installed-distribution or compiled code
    (identified by origin or binary), hand edits of other files of an installed
    distribution, and solver internals (covered by the solver id/version).

    If any of these values cannot be canonicalised the node is *uncacheable*: ``code`` is
    None and the engine always runs it, under a unique key.
    """
    ident = _qualname(cls)
    lazy: list[tuple[str, str, str]] = []
    try:
        doc = _identity_doc(cls, lazy=lazy, assume=frozenset(not_imported))
    except (UnattributableCodeError, _ReachedThroughCompiledCode, _LazyLinkError) as e:
        _warn_once(f"node {ident} is uncacheable: {e}")
        out: dict[str, Any] = {"class": ident, "code": None, "uncacheable": str(e)}
        if isinstance(e, _OrphanImageError):  # a process node cannot run it
            out["orphan_images"] = e.paths
        if isinstance(e, _LazyLinkError):  # what a node process may load to match the key
            out["lazy_links"] = [list(x) for x in e.links]
        return out
    except UncacheableNodeError as e:
        return {"class": ident, "code": None, "uncacheable": str(e)}
    except RecursionError:
        return {"class": ident, "code": None, "uncacheable": "identity nesting too deep"}
    out = {
        "class": ident,
        "code": hashlib.sha256(canonical_json(_hashed(doc)).encode()).hexdigest(),
    }
    if lazy:
        links = list(dict.fromkeys(lazy))
        # part of the key: the installed submodules keyed as not imported, which a node
        # process or a worker that has imported them keys the same way
        out["not_imported"] = sorted({f"{m}.{a}" for m, a, _k in links})
        # not part of the key: what a node process may load to compute the same code
        out["lazy_links"] = [list(x) for x in links]
    return out


def _hashed(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` as it is hashed: each project extension's namespace form replaced by the
    SHA-256 of its canonical JSON, computed once per pass for a form shared by the nodes of
    the pass (:func:`_pass_namespace`). The digest stands for the same content."""
    exts = doc.get("project_extensions")
    if not exts:
        return doc
    cache = getattr(_identity_local, "pass_cache", None)
    out = []
    for e in exts:
        g = e.get("globals")
        if g is None:
            out.append(e)
            continue
        key = ("digest", id(g))
        hit = cache.get(key) if cache is not None else None
        if hit is None or hit[0] is not g:
            hit = (g, hashlib.sha256(canonical_json(g).encode()).hexdigest())
            if cache is not None:
                cache[key] = hit
        out.append({**{k: v for k, v in e.items() if k != "globals"}, "globals": hit[1]})
    return {**doc, "project_extensions": out}


class AnalysisNode:
    """Base class of analysis node types. Subclass and set the class attributes.

    Class attributes
    ----------------
    type_id : str
        Dotted lowercase identifier, e.g. ``"aero.vlm_polar"``.
    version : str
        Bump whenever the computation changes; it is part of the cache key.
    reads : tuple[str, ...]
        JSON-pointer patterns into the model (``*`` wildcards; ``{setting}`` placeholders are
        filled from string settings). The node may read only these subtrees.
    needs : tuple[str, ...]
        Upstream roles; bound to node names by ``NodeSpec.inputs`` (default: same name).
    produces : type[BaseModel]
        Output model; every numeric field must carry unit metadata (``Q`` types).
    solver : str | None
        Required solver capability, resolved by the engine's :class:`SolverResolver`.
    fidelity, provenance, executor, timeout_s, uses_seed, settings_model, runtime_state
        See attribute docs below.
    """

    type_id: ClassVar[str]
    version: ClassVar[str]
    reads: ClassVar[tuple[str, ...]] = ()
    needs: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[type[BaseModel]]
    solver: ClassVar[str | None] = None
    fidelity: ClassVar[Fidelity] = "low"
    provenance: ClassVar[ProvenanceClass]
    """Defaults to ``solver_output`` if ``solver`` is set, else ``analytical``."""
    executor: ClassVar[Literal["thread", "process"]] = "thread"
    """``process`` runs each execution in a spawned child process that is killed on timeout
    or cancellation (for heavy pure-Python work). The class must be importable by module
    path, and its settings/outputs picklable."""
    timeout_s: ClassVar[float | None] = None
    uses_seed: ClassVar[bool] = False
    """If true the node receives ``ctx.seed`` and the seed enters the cache key."""
    settings_model: ClassVar[type[BaseModel] | None] = None
    """Optional pydantic model validating ``NodeSpec.settings``."""
    runtime_state: ClassVar[frozenset[str]] = frozenset()
    """Names of class attributes or module globals (referenced by the node's code) that hold
    run-time state which never affects outputs: counters, caches, locks, loggers. They are
    recorded in the implementation identity by name only, so their changing values do not
    change the cache key. Declaring a name whose value does affect outputs makes the cache
    serve stale results; everything not declared is hashed by value (see
    :func:`implementation_identity`)."""

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        # Abstractness is not inherited: only a class that itself sets ``__abstract__`` skips
        # validation (a concrete subclass of an abstract base must still be checked).
        if cls.__dict__.get("__abstract__", False):
            return
        for attr in ("type_id", "version", "produces"):
            if not hasattr(cls, attr):
                raise TypeError(f"{cls.__name__} must define {attr}")
        if not _TYPE_ID.match(cls.type_id):
            raise TypeError(f"{cls.__name__}.type_id {cls.type_id!r} is not dotted lowercase")
        if not (isinstance(cls.produces, type) and issubclass(cls.produces, BaseModel)):
            raise TypeError(f"{cls.__name__}.produces must be a pydantic model class")
        cls._units = output_units(cls.produces)
        for p in cls.reads:
            jp.split(p.replace("{", "").replace("}", ""))  # syntax check
        if "provenance" not in cls.__dict__ and not hasattr(cls, "provenance"):
            cls.provenance = "solver_output" if cls.solver else "analytical"
        if cls.provenance not in RUN_PROVENANCE:
            raise TypeError(
                f"{cls.__name__}.provenance {cls.provenance!r}: nodes may only claim "
                f"{sorted(RUN_PROVENANCE)}"
            )
        if cls.fidelity not in ("empirical", "low", "medium", "high"):
            raise TypeError(f"{cls.__name__}.fidelity {cls.fidelity!r} is invalid")
        ident = f"{cls.__module__}.{cls.__qualname__}"
        if "type_id" in cls.__dict__:
            # first declaration wins; a different class re-declaring the id is a duplicate
            owner = _TYPE_ID_OWNERS.setdefault(cls.type_id, ident)
            cls._duplicate_of = owner if owner != ident else None
        else:
            cls._duplicate_of = None
        # snapshot at class creation (informational); the engine recomputes the identity
        # every time it computes keys, so later method replacement is seen
        cls._impl = implementation_identity(cls)

    _units: ClassVar[dict[str, str]]
    _impl: ClassVar[dict[str, Any]]
    """Implementation identity at class creation (see :func:`implementation_identity`)."""
    _duplicate_of: ClassVar[str | None]

    def run(self, ctx: NodeContext) -> BaseModel | Mapping[str, Any]:
        """Compute outputs. Must be deterministic given ``ctx`` (and ``ctx.seed``)."""
        raise NotImplementedError

    @classmethod
    def relative_change_floors(cls, settings: Mapping[str, Any]) -> dict[str, float]:
        """Minimum baseline magnitudes for reporting relative changes.

        Keys are scalar output pointers. Values are positive thresholds in the
        output SI unit, inclusive of the unresolved region. Use only for
        diagnostics with a known numerical scale. These reporting thresholds
        do not change output values, error bars or convergence decisions.
        """
        return {}

    @classmethod
    def read_patterns(cls, settings: Mapping[str, Any]) -> tuple[str, ...]:
        """``reads`` with ``{setting}`` placeholders filled."""
        out = []
        for p in cls.reads:
            names = [f[1] for f in string.Formatter().parse(p) if f[1]]
            vals = {}
            for n in names:
                v = settings.get(n)
                if not isinstance(v, str) or not _NAME.match(v):
                    raise ValueError(
                        f"{cls.type_id}: read pattern {p!r} needs setting {n!r} to be an id"
                    )
                vals[n] = v
            out.append(p.format(**vals) if names else p)
        return tuple(out)


@dataclass(frozen=True)
class NodeLimits:
    """Run-time resource limits of one node execution (ARCHITECTURE §8).

    A node with any limit runs in its own spawned process (as ``executor = "process"``),
    whatever its ``executor``, so the limit can be enforced and the node killed; the
    engine samples the process tree with psutil and, on POSIX, also sets ``RLIMIT_CPU`` in
    the node process as a backstop. On Windows the node process runs in a kill-on-close Job
    Object whose job-wide user-time limit is the backstop (docs/modules/execution.md).
    Exceeding a limit fails the node with
    :class:`~aeroforge.portable.limits.ResourceLimitExceeded` (a typed failure record);
    outputs are never truncated and nothing is retried at lower fidelity. Limits are not part
    of the cache key: they decide whether a result is produced, never what it is.

    Parameters
    ----------
    cpu_seconds
        CPU time (user + system) of the node's process tree after the node process has
        started, i.e. excluding interpreter start-up and imports [s]. A lower bound: the
        engine measures the baseline itself (psutil, in its own process) when the node
        process's first ``start`` message arrives, never trusting a reported value, so the
        CPU used between that message and the sample (about one 20 ms pipe poll) is not
        counted; see :class:`~aeroforge.portable.limits.TreeMonitor` for the rest.
    memory_bytes
        Resident set of the node's process tree, including the node process's interpreter
        (≈ 50–150 MB with NumPy loaded) [bytes]. Sampled every ``Engine.limit_poll_s``: a
        node can overshoot between samples.
    """

    cpu_seconds: float | None = None
    memory_bytes: int | None = None

    def __post_init__(self) -> None:
        c, m = self.cpu_seconds, self.memory_bytes
        if c is not None and not (isinstance(c, int | float) and not isinstance(c, bool)
                                  and math.isfinite(c) and c > 0):
            raise ValueError(f"cpu_seconds must be a finite number > 0, got {c!r}")
        if m is not None and not (isinstance(m, int) and not isinstance(m, bool) and m > 0):
            raise ValueError(f"memory_bytes must be an int > 0, got {m!r}")

    @property
    def empty(self) -> bool:
        return self.cpu_seconds is None and self.memory_bytes is None

    def over(self, default: NodeLimits | None) -> NodeLimits:
        """These limits, with each unset field taken from ``default`` (a set field wins even
        when it is larger: use :meth:`within` where ``default`` is a ceiling)."""
        if default is None:
            return self
        return NodeLimits(
            self.cpu_seconds if self.cpu_seconds is not None else default.cpu_seconds,
            self.memory_bytes if self.memory_bytes is not None else default.memory_bytes,
        )

    def within(
        self, default: NodeLimits | None, *, may_exceed: bool = False
    ) -> tuple[NodeLimits, tuple[str, ...]]:
        """The effective limits of a node whose own limits are these, under ``default``.

        Per field: unset here takes ``default``'s; set here with ``default`` unset is kept;
        set in both is ``min(own, default)``, so a node's own limit can only **tighten** the
        default, unless ``may_exceed`` (a human approved the run, e.g. the service's
        ``override_budget``), when the node's own value is kept. Returns the effective limits
        and the names of the fields that were lowered to the default.
        """
        if default is None:
            return self, ()
        lowered: list[str] = []
        vals: dict[str, Any] = {}
        for f in ("cpu_seconds", "memory_bytes"):
            own, dflt = getattr(self, f), getattr(default, f)
            if own is None:
                vals[f] = dflt
            elif dflt is None or own <= dflt or may_exceed:
                vals[f] = own
            else:
                vals[f] = dflt
                lowered.append(f)
        return NodeLimits(**vals), tuple(lowered)


@dataclass(frozen=True)
class NodeSpec:
    """A node instance in a graph."""

    name: str
    node: type[AnalysisNode]
    settings: Mapping[str, Any] = field(default_factory=dict)
    inputs: Mapping[str, str] = field(default_factory=dict)
    """Role (from ``node.needs``) → upstream node name; unbound roles map to themselves."""
    solver: str | None = None
    """Preferred solver id for the node's capability."""
    timeout_s: float | None = None
    """Overrides ``node.timeout_s`` (wall-clock seconds, finite and > 0). Under an engine
    ``default_timeout_s`` it may only tighten that ceiling: see :meth:`timeout_within`."""
    limits: NodeLimits | None = None
    """Per-node CPU-time / memory limits (fields left ``None`` fall back to the engine's
    ``default_limits``; a field above the default is lowered to it unless the engine was
    built with ``allow_limits_above_default``, see :meth:`NodeLimits.within`)."""
    remote: bool = False
    """Run on the engine's remote worker (``Engine(remote=...)``, :mod:`aeroforge.worker`;
    experimental). The result is verified (content id, MAC, spec, key) and its outputs
    validated before it is stored like a local one."""

    def upstream(self) -> dict[str, str]:
        return {role: self.inputs.get(role, role) for role in self.node.needs}

    def __post_init__(self) -> None:
        t = self.timeout_s
        if t is not None and not (isinstance(t, int | float) and not isinstance(t, bool)
                                  and math.isfinite(t) and t > 0):
            raise ValueError(f"{self.name}: timeout_s must be finite and > 0, got {t!r}")

    def effective_timeout(self) -> float | None:
        """The node's own wall-clock timeout: the spec's, else the node class's [s]."""
        return self.timeout_s if self.timeout_s is not None else self.node.timeout_s

    def timeout_within(
        self, default: float | None, *, may_exceed: bool = False
    ) -> tuple[float | None, bool]:
        """The effective wall-clock timeout under the ceiling ``default`` [s], and whether
        the node's own timeout (:meth:`effective_timeout`) was lowered to it.

        The same rule as :meth:`NodeLimits.within`: the node's own timeout applies
        where ``default`` is unset; with no own timeout the node gets ``default``; otherwise
        ``min(own, default)``, so a graph (agent-writable) can only **tighten** the human's
        ceiling, unless ``may_exceed`` (a human approved the run with ``override_budget``).
        """
        own = self.effective_timeout()
        if default is None:
            return own, False
        if own is None:
            return default, False
        if own <= default or may_exceed:
            return own, False
        return default, True


# --- execution context -------------------------------------------------------------------
class NodeContext:
    """What a running node can see: its declared model slices, upstream outputs, settings,
    seed, solver, cancellation state and a per-run work directory."""

    def __init__(
        self,
        *,
        name: str,
        settings: Mapping[str, Any],
        reads: Mapping[str, Mapping[str, Any]],
        upstream: Mapping[str, BaseModel],
        seed: int | None,
        solver: ResolvedSolver | None,
        cancel_event: threading.Event | None = None,
        deadline: float | None = None,
        workdir_factory: Any = None,
        checkpoint: Any = None,
    ) -> None:
        self.name = name
        # private deep copies: a node mutating what it reads (or its settings) cannot alter
        # the cache-key document, the stored record, the graph, or what other nodes see
        self.settings = copy.deepcopy(dict(settings))
        self.reads = copy.deepcopy({k: dict(v) for k, v in reads.items()})
        self.upstream = {k: v.model_copy(deep=True) for k, v in upstream.items()}
        self._seed = seed
        self.solver = solver
        self._cancel = cancel_event or threading.Event()
        self.deadline = deadline
        """``time.monotonic()`` deadline or None; adapters should honour it."""
        self._workdir_factory = workdir_factory
        self._workdir: Path | None = None
        self.checkpoint = checkpoint
        """:class:`~aeroforge.graph.checkpoint.Checkpoint` of this execution, or ``None``
        (uncacheable node, or no engine); see :mod:`aeroforge.graph.checkpoint`."""
        self.warnings: list[str] = []
        self.validity: list[ValidityFlag] = []
        self.accuracy: dict[str, Accuracy] = {}

    # --- model access ---
    def read(self, pointer: str) -> Any:
        """Value at ``pointer``; it must lie inside a declared read subtree."""
        segs = jp.split(pointer)
        for matches in self.reads.values():
            for m, v in matches.items():
                ms = jp.split(m)
                if segs[: len(ms)] == ms:
                    return jp.resolve_pointer(v, jp.join(segs[len(ms) :]))
        raise UndeclaredReadError(f"{self.name}: {pointer!r} is not inside the declared reads")

    def match(self, pattern: str) -> dict[str, Any]:
        """All concrete pointers matching ``pattern`` within the declared reads."""
        q = jp.split(pattern)
        out: dict[str, Any] = {}
        covered = False
        for decl, matches in self.reads.items():
            p = jp.split(decl)
            if len(q) < len(p) or any(a != "*" and a != b for a, b in zip(p, q, strict=False)):
                continue
            if any(b == "*" and a != "*" for a, b in zip(p, q, strict=False)):
                continue
            covered = True
            rest = jp.join(q[len(p) :])
            for m, v in matches.items():
                ms = jp.split(m)
                if all(b == "*" or a == b for a, b in zip(ms, q, strict=False)):
                    for sub, val in jp.match(v, rest).items():
                        out[m + sub] = val
        if not covered:
            raise UndeclaredReadError(f"{self.name}: pattern {pattern!r} not covered by reads")
        return dict(sorted(out.items()))

    def input(self, role: str) -> BaseModel:
        """Outputs of the upstream node bound to ``role``."""
        return self.upstream[role]

    @property
    def seed(self) -> int:
        if self._seed is None:
            raise AttributeError(f"{self.name}: node type does not declare uses_seed = True")
        return self._seed

    # --- cancellation ---
    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        """Raise :class:`NodeCancelledError` if the run was cancelled or timed out."""
        if self._cancel.is_set():
            raise NodeCancelledError(self.name)

    # --- diagnostics ---
    def warn(self, message: str) -> None:
        self.warnings.append(str(message))

    def flag_domain(
        self,
        parameter: str,
        value: float | None,
        domain_min: float | None = None,
        domain_max: float | None = None,
        message: str | None = None,
        severity: Literal["info", "warning", "error"] = "warning",
    ) -> bool:
        """Record a validity-domain flag if ``value`` lies outside ``[min, max]``.

        Returns True if the value is inside the domain (no flag recorded).
        """
        inside = value is not None and (
            (domain_min is None or value >= domain_min)
            and (domain_max is None or value <= domain_max)
        )
        if not inside:
            self.validity.append(
                ValidityFlag(
                    parameter=parameter,
                    value=value,
                    domain_min=domain_min,
                    domain_max=domain_max,
                    severity=severity,
                    message=message
                    or f"{parameter} = {value!r} outside [{domain_min}, {domain_max}]",
                )
            )
        return inside

    def report_accuracy(
        self,
        output: str,
        *,
        numerical_error: float | None = None,
        numerical_error_method: str = "",
        model_uncertainty: float | None = None,
        model_uncertainty_source: str = "",
        validity: Literal["validated", "unvalidated"] = "unvalidated",
        validity_basis: str = "",
    ) -> None:
        """Attach error bars to output ``output`` (a pointer such as ``"/cl"``; it must be a
        key of the node's output units map). Magnitudes are absolute, in the output's SI
        unit, finite and ≥ 0; ``None`` means unquantified."""
        for name, v in (("numerical_error", numerical_error), ("model_uncertainty", model_uncertainty)):
            if v is not None and not (isinstance(v, int | float) and math.isfinite(v) and v >= 0):
                raise ValueError(f"{self.name}: {name} for {output!r} must be finite and >= 0")
        if numerical_error is not None and not numerical_error_method:
            raise ValueError(f"{self.name}: numerical_error for {output!r} needs a method")
        if model_uncertainty is not None and not model_uncertainty_source:
            raise ValueError(f"{self.name}: model_uncertainty for {output!r} needs a source")
        if validity == "validated" and not validity_basis:
            raise ValueError(f"{self.name}: a validated output needs a validity_basis")
        self.accuracy[output] = Accuracy(
            numerical_error=numerical_error,
            numerical_error_method=numerical_error_method,
            model_uncertainty=model_uncertainty,
            model_uncertainty_source=model_uncertainty_source,
            validity=validity,
            validity_basis=validity_basis,
        )

    # --- workspace ---
    @property
    def workdir(self) -> Path:
        """Per-execution scratch directory (created on first access)."""
        if self._workdir is None:
            if self._workdir_factory is None:
                raise RuntimeError("this engine was created without a workdir")
            self._workdir = Path(self._workdir_factory())
        return self._workdir
