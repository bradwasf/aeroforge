# TEST-ONLY evidence script (round-8 re-check): census of compiled objects in installed namespaces.
import collections
import importlib
import json
import sys
import types
import warnings

warnings.simplefilter("ignore")
mods = [
    "numpy",
    "scipy",
    "pandas",
    "pyarrow",
    "pydantic",
    "matplotlib",
    "casadi",
    "aerosandbox",
    "neuralfoil",
    "aeroforge",
]
if len(sys.argv) > 1:
    mods += sys.argv[1:]
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as e:
        print("import failed", m, e, file=sys.stderr)
import numpy as np  # noqa: E402

from aeroforge.graph import node as N  # noqa: E402

W = N._Walk()
std = sys.stdlib_module_names
seen = set()
counts = collections.Counter()
interp = []
unattr = []
other = []
kinds = collections.Counter()
nmods = 0
for name, m in sorted(list(sys.modules.items())):
    if not isinstance(m, types.ModuleType) or name.partition(".")[0] in std:
        continue
    nmods += 1
    for k, v in list(vars(m).items()):
        if id(v) in seen:
            continue
        try:
            if isinstance(v, type):
                if not N._is_c_type(v):
                    continue
                kind = "C type"
            elif isinstance(v, types.BuiltinFunctionType):
                o = getattr(v, "__self__", None)
                if not (o is None or isinstance(o, types.ModuleType) or N._is_pybind11_record(o)):
                    continue
                kind = "C function"
            elif isinstance(v, np.ufunc):
                kind = "ufunc"
            elif N._is_cython_function(v):
                kind = "Cython function"
            else:
                continue
        except Exception:
            continue
        seen.add(id(v))
        try:
            doc = N._canon(v, (), W, None)
            ident = doc.get("c") if kind == "C type" else doc.get("code")
            if ident == {"python": N._python_identity()} and not any(
                isinstance(sm, types.ModuleType)
                and sn.partition(".")[0] in std
                and any(x is v for x in list(vars(sm).values()))
                for sn, sm in list(sys.modules.items())
            ):
                interp.append(
                    f"{name}.{k} ({type(v).__name__}, {N._qualname(v) if isinstance(v, type) else ''})"
                )
                counts["interpreter only (no stdlib exposer)"] += 1
            elif ident == {"python": N._python_identity()}:
                counts["stdlib object (interpreter)"] += 1
            else:
                counts["attributed"] += 1
                kinds[kind] += 1
        except N.UnattributableCodeError:
            counts["unattributable"] += 1
            unattr.append(f"{name}.{k}")
        except Exception as e:
            counts["other"] += 1
            other.append(f"{name}.{k}: {type(e).__name__}: {str(e)[:80]}")
print(
    json.dumps(
        {
            "modules": nmods,
            "counts": counts,
            "kinds": kinds,
            "interpreter_only": interp,
            "unattributable": unattr,
            "other": other,
        },
        indent=1,
    )
)
