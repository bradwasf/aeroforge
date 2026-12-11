# TEST-ONLY evidence script (round-9 re-check, B5c): soundness census of fix round 8's
# "metaclass keyed once" rule (_metaclass_keyed). Not collected by pytest. Run:
#   uv run python tests/_verify_model_r9_meta_census.py
"""For every class with a metaclass other than ``type`` reachable from the imported modules,
record each time ``_metaclass_keyed`` returns True, and check independently that the class's
canonical form already fixes the metaclass's code:

* origin branch: the metaclass's own file is listed, with a matching hash, in the ``RECORD``
  of the class's distribution (read with ``importlib.metadata``), or both are stdlib, or
  both lie in the AeroForge package tree;
* base branch: a base ``b`` with ``type(b) is meta`` whose canonical form contains the
  metaclass's canonical form, or whose origin covers it by the rule above.
"""

import base64
import collections
import hashlib
import importlib
import importlib.metadata as md
import json
import os
import sys
import sysconfig
import types
import warnings

warnings.simplefilter("ignore")
MODS = [
    "numpy",
    "scipy",
    "pandas",
    "pyarrow",
    "pydantic",
    "matplotlib",
    "casadi",
    "aerosandbox",
    "neuralfoil",
    "dill",
    "aeroforge",
    "abc",
    "enum",
    "typing",
    "collections.abc",
    "numbers",
    "io",
    "ctypes",
    "dataclasses",
]
for m in MODS:
    try:
        importlib.import_module(m)
    except Exception as e:
        print("import failed", m, e, file=sys.stderr)

from aeroforge.graph import node as N  # noqa: E402

W = N._Walk()
calls: list[tuple[type, type, bool, dict]] = []
orig = N._metaclass_keyed


def spy(v, meta, out):
    r = orig(v, meta, out)
    calls.append((v, meta, r, out))
    return r


N._metaclass_keyed = spy

STD = os.path.realpath(sysconfig.get_paths()["stdlib"])
AF = os.path.realpath(os.path.dirname(sys.modules["aeroforge"].__file__))


def file_of(c):
    m = sys.modules.get(getattr(c, "__module__", None) or "")
    f = getattr(m, "__file__", None)
    return os.path.realpath(f) if isinstance(f, str) else None


_rec: dict = {}


def record_covers(dist: str, path: str) -> bool:
    if dist not in _rec:
        try:
            d = md.distribution(dist)
            _rec[dist] = {os.path.realpath(d.locate_file(f)): f.hash for f in (d.files or [])}
        except Exception:
            _rec[dist] = {}
    h = _rec[dist].get(path)
    if h is None or h.mode != "sha256":
        return False
    got = (
        base64.urlsafe_b64encode(hashlib.sha256(open(path, "rb").read()).digest())
        .rstrip(b"=")
        .decode()
    )
    return got == h.value


def covered_by_origin(c, meta) -> bool:
    o = N._class_origin(c)
    fm = file_of(meta)
    if not isinstance(o, dict) or fm is None:
        return False
    if "python" in o:
        return fm.startswith(STD) and (meta.__module__.partition(".")[0] in sys.stdlib_module_names)
    if "dist" in o:
        return record_covers(o["dist"], fm)
    return fm.startswith(AF + os.sep)  # platform identity: the package tree digest


def holds(v, meta, mc, seen) -> bool:
    """True if some base of ``v`` that the rule relies on (direct bases of a C type, the
    MRO of a Python class) with metaclass ``meta`` fixes ``meta``: by origin, by containing
    its canonical form, or (a chain of skips) recursively."""
    if id(v) in seen:
        return False
    seen.add(id(v))
    pool = [b for b in v.__bases__ if b is not object] if N._is_c_type(v) else list(v.__mro__[1:])
    for b in pool:
        if type(b) is not meta:
            continue
        if covered_by_origin(b, meta):
            return True
        try:
            cb = j(N._canon_class(b, (), W, None))
        except Exception:
            continue
        if mc is not None and mc in cb:
            return True
        if holds(b, meta, mc, seen):
            return True
    return False


def j(x):
    return json.dumps(x, sort_keys=True, default=str)


seen = set()
classes = []
for mod in list(sys.modules.values()):
    if not isinstance(mod, types.ModuleType):
        continue
    for x in list(getattr(mod, "__dict__", {}).values()):
        if isinstance(x, type) and type(x) is not type and id(x) not in seen:
            seen.add(id(x))
            classes.append(x)

errors = collections.Counter()
for c in classes:
    try:
        N._canon_class(c, (), W, None)
    except Exception as e:
        errors[type(e).__name__] += 1

stats = collections.Counter()
bad = []
for v, meta, r, out in calls:
    if not r:
        stats["keyed"] += 1
        continue
    if "origin" in out:
        ok = covered_by_origin(v, meta)
        stats["skip_origin_ok" if ok else "skip_origin_BAD"] += 1
    else:
        try:
            mc = j(N._canon_class(meta, (), W, None))
        except Exception:
            mc = None
        ok = holds(v, meta, mc, set())
        stats["skip_base_ok" if ok else "skip_base_BAD"] += 1
    if not ok:
        bad.append(f"{N._qualname(v)} meta={N._qualname(meta)}")
print(
    json.dumps(
        {
            "classes": len(classes),
            "metaclass_decisions": dict(stats),
            "canon_errors": dict(errors),
            "bad": sorted(set(bad))[:40],
        }
    )
)
