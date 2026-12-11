# TEST-ONLY evidence script (round-9 re-check, R8-3). Run in Docker gcc:14 (linux/arm64, --network none)
# with this file, graph/_native.py and graph/node.py mounted read-only at /ctx; see the report.
"""Linux probe (gcc:14): real _native.py, and node.py's link-resolution functions with stubs."""

import ast
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(__file__))
import _native

SRC = open(os.path.join(os.path.dirname(__file__), "node.py")).read()
T = ast.parse(SRC)
want = {
    "_real",
    "_is_system_library",
    "_lib_info",
    "_memory_image_id",
    "_soname",
    "_resolve_linked",
    "_linked_identities",
    "_check_image",
    "_file_image_id",
    "_file_key",
}
G = {
    "os": os,
    "sys": sys,
    "_native": _native,
    "threading": threading,
    "hashlib": hashlib,
    "Any": object,
}


class UnattributableCodeError(Exception):
    pass


G["UnattributableCodeError"] = UnattributableCodeError
code = []
for n in T.body:
    if isinstance(n, ast.FunctionDef) and n.name in want:
        code.append(ast.unparse(n))
    if isinstance(n, (ast.Assign, ast.AnnAssign)):
        tgt = n.targets[0] if isinstance(n, ast.Assign) else n.target
        if isinstance(tgt, ast.Name) and tgt.id == "_SYSTEM_DIRS":
            code.append(ast.unparse(n))
G.update(
    _install_names={},
    _real_cache={},
    _lib_info_cache={},
    _links_cache={},
    _memory_image_ids={},
    _file_image_ids={},
    _file_lock=threading.Lock(),
    _soname_cache={},
)


def _file_info(path, algo="sha256"):
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            data = f.read()
    except OSError:
        return None
    return (
        (st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, st.st_ctime_ns),
        "",
        hashlib.sha256(data).hexdigest(),
    )


G.update(
    _file_info=_file_info,
    _listed_in=lambda p, c: False,
    _is_interpreter_image=lambda p, b: "python" in os.path.basename(p) or "libpython" in p,
)
exec("\n\n".join(code), G)
W = sys.argv[1]
mode = sys.argv[2]


def gcc(src, out, *flags):
    c = os.path.join(W, "_t.c")
    open(c, "w").write(src)
    tmp = out + ".tmp"
    subprocess.run(["gcc", "-shared", "-fPIC", "-O2", *flags, "-o", tmp, c], check=True)
    os.replace(tmp, out)


def leaf(path, v, *flags):
    gcc(f"double r8leaf(void) {{ return {v}; }}\n", path, *flags)


def base_of(path):
    real = os.path.realpath(path)
    for n, b in _native.loaded_images():
        if os.path.realpath(n) == real:
            return b


def digest(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def links(path):
    info = _file_info(path)
    try:
        got = G["_linked_identities"](os.path.realpath(path), base_of(path), info[0], "w")
        return [[n, d[:12]] for n, d in got]
    except UnattributableCodeError as e:
        return "UNCACHEABLE: " + str(e)[:150]


def reset():
    for k in (
        "_real_cache",
        "_lib_info_cache",
        "_links_cache",
        "_soname_cache",
        "_install_names",
        "_memory_image_ids",
        "_file_image_ids",
    ):
        G[k].clear()


def L(*p):
    return os.path.join(W, *p)


def wrap(libdir, *extra):
    gcc(
        "double r8leaf(void);\ndouble f(void){return r8leaf();}\n",
        L("wrap.so"),
        os.path.join(libdir, "libx.so.1"),
        "-Wl,-rpath," + libdir,
        *extra,
    )


def leafx(path, v, soname=True, bid=False):
    flags = (["-Wl,-soname,libx.so.1"] if soname else []) + (["-Wl,--build-id"] if bid else [])
    leaf(path, v, *flags)


def run_wrap():
    w = ctypes.CDLL(L("wrap.so"))
    w.f.restype = ctypes.c_double
    return w.f()


def imgs():
    return [
        [
            n,
            os.stat(n).st_dev if os.path.exists(n) else None,
            os.stat(n).st_ino if os.path.exists(n) else None,
        ]
        for n, b in _native.loaded_images()
        if "libx" in n or "wrap" in n
    ]


out = {"mode": mode}
for d in ("libs", "libs2", "other"):
    os.makedirs(L(d), exist_ok=True)
bid = os.environ.get("BID") == "1"
if mode == "symlink_std":
    leafx(L("libs", "libx.so.1.2"), 1.0, bid=bid)
    os.symlink("libx.so.1.2", L("libs", "libx.so.1"))
    wrap(L("libs"))
    out["f"] = run_wrap()
    out["want"] = digest(L("libs", "libx.so.1.2"))[:12]
elif mode == "symlink_preloaded":
    leafx(L("libs", "libx.so.1.2"), 1.0, bid=bid)
    os.symlink("libx.so.1.2", L("libs", "libx.so.1"))
    wrap(L("libs"))
    ctypes.CDLL(L("libs", "libx.so.1.2"))
    ctypes.CDLL(L("libs", "libx.so.1"))  # the symlinked name too: same file
    out["f"] = run_wrap()
    out["want"] = digest(L("libs", "libx.so.1.2"))[:12]
elif mode in ("hardlink_soname", "hardlink_nosoname"):
    soname = mode == "hardlink_soname"
    leafx(L("libs", "libx.so.1.2"), 1.0, soname=soname, bid=bid)
    os.link(L("libs", "libx.so.1.2"), L("libs2", "libx.so.1"))  # two names, one inode
    wrap(L("libs2"))
    ctypes.CDLL(L("libs", "libx.so.1.2"))  # loaded first under the other name
    ctypes.CDLL(L("libs2", "libx.so.1"))
    out["f"] = run_wrap()
    out["want"] = digest(L("libs", "libx.so.1.2"))[:12]
elif mode == "two_files":
    leafx(L("libs", "libx.so.1.2"), 1.0, bid=bid)
    os.symlink("libx.so.1.2", L("libs", "libx.so.1"))
    leafx(L("other", "libx.so.1"), 9.0, bid=bid)
    wrap(L("libs"))
    ctypes.CDLL(L("libs", "libx.so.1.2"))
    ctypes.CDLL(L("other", "libx.so.1"))
    out["f"] = run_wrap()
    out["want"] = "uncacheable"
elif mode.startswith("relink_"):
    # C4: two different files loaded (both DT_SONAME libx.so.1); afterwards one path is
    # replaced by a hard link to the other file. order: which is loaded first (bound).
    _, first, target = mode.split("_")  # first in {libs, other}; target: path replaced
    leafx(L("libs", "libx.so.1.2"), 1.0, bid=bid)
    leafx(L("other", "libx.so.1"), 2.0, bid=bid)
    os.symlink(L("other", "libx.so.1"), L("libs2", "libx.so.1"))
    wrap(L("libs2"))
    order = [L("libs", "libx.so.1.2"), L("other", "libx.so.1")]
    if first == "other":
        order.reverse()
    for p in order:
        ctypes.CDLL(p)
    out["f"] = run_wrap()
    src_, dst = (L("libs", "libx.so.1.2"), L("other", "libx.so.1"))
    if target == "libs":
        src_, dst = dst, src_
    os.unlink(dst)
    os.link(src_, dst)
    out["now_same_inode"] = os.stat(src_).st_ino == os.stat(dst).st_ino
    out["digest_of_bound_code"] = None  # filled below by value
    out["want"] = "keyed by the file whose content is f()'s, or uncacheable"
    out["file_values"] = {}
    for p in (L("libs", "libx.so.1.2"), L("other", "libx.so.1")):
        out["file_values"][os.path.basename(os.path.dirname(p))] = digest(p)[:12]
elif mode == "bind_twice":
    # the same host directory at /b1 and /b2: DT_NEEDED found through /b2 after /b1's
    # copy was loaded by file name (no DT_SONAME): glibc compares device and inode
    d1, d2 = os.environ["B1"], os.environ["B2"]
    for d in (d1, d2):
        os.makedirs(os.path.join(d, "libs"), exist_ok=True)
    leafx(os.path.join(d1, "libs", "libx.so.1"), 1.0, soname=False, bid=bid)
    gcc(
        "double r8leaf(void);\ndouble f(void){return r8leaf();}\n",
        L("wrap.so"),
        os.path.join(d1, "libs", "libx.so.1"),
        "-Wl,-rpath," + os.path.join(d2, "libs"),
    )
    ctypes.CDLL(os.path.join(d1, "libs", "libx.so.1"))
    out["f"] = run_wrap()
    out["stat_dev"] = [os.stat(os.path.join(d, "libs", "libx.so.1")).st_dev for d in (d1, d2)]
    out["want"] = digest(os.path.join(d1, "libs", "libx.so.1"))[:12]
reset()
out["links"] = links(L("wrap.so"))
out["images"] = imgs()
print(json.dumps(out))
