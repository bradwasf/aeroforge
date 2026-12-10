"""TEST-ONLY script, not collected: run inside Docker gcc:14 (linux/arm64) with
``-v <dir holding _native.py and this file>:/ctx:ro``. R6-5 on ELF (linux/arm64): is a rebuilt shared library told apart from the loaded one by
_native's image identity (GNU build-id, or the executable segment's SHA-256 without one)?"""

import ctypes
import importlib.util
import json
import os
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("_native", "/ctx/_native.py")
N = importlib.util.module_from_spec(spec)
spec.loader.exec_module(N)
W = tempfile.mkdtemp()
SRC = {
    "data": "double v = VAL;\ndouble get(void) { return v; }\n",  # writable .data
    "rodata": 'static const char s[] = "VAL";\nconst char* name(void) { return s; }\ndouble get(void) { return 0.0; }\n',
    "code": "double get(void) { return VAL; }\n",
}


def build(kind, val, flags, n):
    c = os.path.join(W, f"{n}.c")
    with open(c, "w") as fh:
        fh.write(SRC[kind].replace("VAL", val))
    tmp = os.path.join(W, f"{n}.tmp")
    out = os.path.join(W, f"lib{n}.so")
    subprocess.run(["gcc", "-O2", "-shared", "-fPIC", *flags, "-o", tmp, c], check=True)
    os.replace(tmp, out)  # new inode
    return out


res = {}
cases = [
    ("code", []),
    ("data", []),
    ("data", ["-Wl,--build-id=none"]),
    ("rodata", ["-Wl,--build-id=none"]),
    ("code", ["-Wl,--build-id=none"]),
    ("data", ["-Wl,--build-id=0x1234abcd"]),
    ("rodata", ["-Wl,--build-id=none", "-Wl,-z,separate-code"]),
    ("rodata", ["-Wl,--build-id=none", "-Wl,-z,noseparate-code"]),
]
for i, (kind, flags) in enumerate(cases):
    n = f"t{i}"
    p = build(kind, "1.5", flags, n)
    lib = ctypes.CDLL(p)
    lib.get.restype = ctypes.c_double
    addr = ctypes.cast(lib.get, ctypes.c_void_p).value
    path, base = N.address_info(addr)
    mem = N.image_id_in_memory(base)
    same_file = N.image_id_of_bytes(open(p, "rb").read(), mem)
    build(kind, "2.5", flags, n)  # rebuilt on disk; v1 still loaded
    new_file = N.image_id_of_bytes(open(p, "rb").read(), mem)
    lib2 = ctypes.CDLL(p)
    lib2.get.restype = ctypes.c_double
    res[f"{kind} {' '.join(flags) or 'default'}"] = {
        "id_kind": mem.split(":", 1)[0] if mem else None,
        "loaded_equals_its_file": mem == same_file,
        "rebuilt_file_collides": mem == new_file,
        "redlopen_new_image": ctypes.cast(lib2.get, ctypes.c_void_p).value != addr,
    }
print(json.dumps(res, indent=1))
