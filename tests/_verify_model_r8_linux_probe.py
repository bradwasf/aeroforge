# TEST-ONLY evidence script (round-8 re-check). Run in Docker gcc:14 (linux/arm64, --network none)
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


out = {"mode": mode}
os.makedirs(os.path.join(W, "libs"), exist_ok=True)
os.makedirs(os.path.join(W, "other"), exist_ok=True)


def L(*p):
    return os.path.join(W, *p)


if mode == "transitive":
    leaf(L("libs", "libr8leaf.so"), 1.0)
    gcc(
        "double r8leaf(void);\ndouble r8mid(void){return r8leaf();}\n",
        L("libr8mid.so"),
        "-L" + L("libs"),
        "-lr8leaf",
        "-Wl,-rpath,$ORIGIN/libs",
    )
    gcc(
        "double r8mid(void);\ndouble f(void){return r8mid();}\n",
        L("wrap.so"),
        "-L" + W,
        "-lr8mid",
        "-Wl,-rpath,$ORIGIN",
    )
    w = ctypes.CDLL(L("wrap.so"))
    w.f.restype = ctypes.c_double
    out["f"] = w.f()
    out["links"] = links(L("wrap.so"))
    out["want"] = sorted(
        [
            ["libr8leaf.so", digest(L("libs", "libr8leaf.so"))[:12]],
            ["libr8mid.so", digest(L("libr8mid.so"))[:12]],
        ]
    )
    leaf(L("libs", "libr8leaf.so"), 2.0)  # rebuilt after load (new inode): same process
    G["_links_cache"].clear()
    out["after_rebuild_same_process"] = links(L("wrap.so"))
elif mode in ("soname", "soname_other_basename"):
    leaf(L("libs", "libr8leaf.so.1.2"), 1.0, "-Wl,-soname,libr8leaf.so.1")
    os.symlink("libr8leaf.so.1.2", L("libs", "libr8leaf.so.1"))
    gcc(
        "double r8leaf(void);\ndouble f(void){return r8leaf();}\n",
        L("wrap.so"),
        L("libs", "libr8leaf.so.1"),
        "-Wl,-rpath," + L("libs"),
    )
    ctypes.CDLL(L("libs", "libr8leaf.so.1.2"))  # loaded first under its full name
    if mode == "soname_other_basename":
        leaf(L("other", "libr8leaf.so.1"), 9.0, "-Wl,-soname,libr8leaf.so.1")
        ctypes.CDLL(L("other", "libr8leaf.so.1"))  # another copy, named like DT_NEEDED
    w = ctypes.CDLL(L("wrap.so"))
    w.f.restype = ctypes.c_double
    out["f"] = w.f()
    out["links"] = links(L("wrap.so"))
    out["bound_file_digest"] = digest(L("libs", "libr8leaf.so.1.2"))[:12]
    if mode == "soname_other_basename":
        out["other_file_digest"] = digest(L("other", "libr8leaf.so.1"))[:12]
    out["images"] = [
        os.path.basename(n) for n, b in _native.loaded_images() if "r8leaf" in n or "wrap" in n
    ]
elif mode == "elf_nobuildid":
    # D: .data-only rebuild at a new inode vs in-place overwrite; device/inode agreement
    src = "double tab[4] = {VAL, 2, 3, 4};\ndouble get(void){ return tab[0]; }\n"
    gcc(src.replace("VAL", "1"), L("libd.so"))
    h = ctypes.CDLL(L("libd.so"))
    h.get.restype = ctypes.c_double
    b = base_of(L("libd.so"))
    st = os.stat(L("libd.so"))
    mp = _native.mapped_file(b)
    out["maps_vs_stat"] = [
        list(mp[:3]) if mp else None,
        [os.major(st.st_dev), os.minor(st.st_dev), st.st_ino],
    ]
    mem0 = _native.image_id_in_memory(b)
    with open(L("libd.so"), "rb") as f:
        file0 = _native.image_id_of_file(_native.file_reader(f), mem0)
    out["fresh_equal"] = mem0 == file0
    out["kind"] = (mem0 or "")[:9]
    gcc(src.replace("VAL", "5"), L("libd.so"))  # new inode
    mem1 = _native.image_id_in_memory(b)
    with open(L("libd.so"), "rb") as f:
        file1 = _native.image_id_of_file(_native.file_reader(f), mem1)
    out["new_inode_mem_cached_vs_file"] = mem0 == file1
    out["new_inode_recomputed"] = [mem1[:10], mem1 == file1]
    # in-place: restore v1 bytes under a new process-loaded image then overwrite in place
    gcc(src.replace("VAL", "1"), L("libe.so"))
    h2 = ctypes.CDLL(L("libe.so"))
    h2.get.restype = ctypes.c_double
    b2 = base_of(L("libe.so"))
    gcc(src.replace("VAL", "7"), L("libe_new.so"))
    with open(L("libe_new.so"), "rb") as s, open(L("libe.so"), "r+b") as d:
        d.write(s.read())
        d.truncate()
    mem2 = _native.image_id_in_memory(b2)
    with open(L("libe.so"), "rb") as f:
        file2 = _native.image_id_of_file(_native.file_reader(f), mem2)
    out["in_place_passes_check"] = mem2 == file2
    out["in_place_value_now"] = h2.get()
print(json.dumps(out))
