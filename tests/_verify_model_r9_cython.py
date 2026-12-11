# TEST-ONLY evidence script (round-9 re-check); not collected by pytest. Run with Cython in a
# throw-away overlay (nothing installed in the project venv):
#   uv run --with cython --with setuptools python tests/_verify_model_r9_cython.py <workdir>
# Builds real Cython modules (cythonize -i) for the R9-1/R9-2/R9-3 shapes and runs a node in
# two fresh processes of the *project* interpreter against one ResultStore, the helper
# edited (or the callee rebuilt) in between. Prints one JSON line.
"""Real-Cython reproductions of R9-1 (lru_cache helper), R9-2 (data global, C static) and
R9-3 (cimport of another project module's cdef function), plus a control."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _verify_model_r6_helpers as H6  # noqa: E402

ROOT = HERE.parent
PROJECT_PY = str(ROOT / ".venv" / "bin" / "python")


def cythonize(d: Path, *names: str) -> None:
    for n in names:
        subprocess.run(
            [sys.executable, "-m", "cython", "-3", f"{n}.pyx"],
            cwd=d,
            check=True,
            capture_output=True,
        )
        # build the generated C file like setuptools would (same interpreter headers)
        import sysconfig

        tmp = d / f"_{n}.tmp"
        subprocess.run(
            [
                "cc",
                "-shared",
                "-fPIC",
                "-O1",
                *(["-undefined", "dynamic_lookup"] if sys.platform == "darwin" else []),
                "-I",
                sysconfig.get_paths()["include"],
                "-I",
                str(d),
                "-o",
                str(tmp),
                f"{n}.c",
            ],
            cwd=d,
            check=True,
            capture_output=True,
        )
        os.replace(tmp, d / f"{n}{sysconfig.get_config_var('EXT_SUFFIX')}")


def run(nodes: Path, ext: Path, store: Path, imports: str, expr: str) -> str:
    H6.node_module(nodes, "r9cyn", "r9.cy", imports, expr)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join([str(HERE)])}
    r = subprocess.run(
        [
            PROJECT_PY,
            "-c",
            H6.PROC,
            os.pathsep.join([str(nodes), str(ext)]),
            "r9cyn",
            "N",
            str(store),
            "",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if r.returncode != 0:
        return "ERROR " + r.stderr[-400:]
    return r.stdout.strip().splitlines()[-1].strip()


def case(work: Path, name: str, step1, step2, imports: str, expr: str) -> list[str]:
    d = work / name
    ext, nodes = d / "ext", d / "nodes"
    ext.mkdir(parents=True)
    nodes.mkdir()
    out = []
    for step in (step1, step2):
        step(ext)
        out.append(run(nodes, ext, d / "results", imports, expr))
    return out


def w(d: Path, files: dict[str, str]) -> None:
    for k, v in files.items():
        (d / k).write_text(v)


def main() -> None:
    work = Path(sys.argv[1])
    res = {}
    lru = "import functools\n\n@functools.lru_cache\ndef h():\n    return {v}\n"
    plain = "def h():\n    return {v}\n"
    res["control_plain_function"] = case(
        work,
        "plain",
        lambda e: (
            w(
                e,
                {
                    "r9cyh.py": plain.format(v=1.0),
                    "r9cyp.pyx": "from r9cyh import h\n\ndef f():\n    return h()\n",
                },
            ),
            cythonize(e, "r9cyp"),
        ),
        lambda e: w(e, {"r9cyh.py": plain.format(v=2.0)}),
        "from r9cyp import f",
        "f()",
    )
    res["R9-1_lru_cache_helper"] = case(
        work,
        "lru",
        lambda e: (
            w(
                e,
                {
                    "r9cyh.py": lru.format(v=1.0),
                    "r9cyl.pyx": "from r9cyh import h\n\ndef f():\n    return h()\n",
                },
            ),
            cythonize(e, "r9cyl"),
        ),
        lambda e: w(e, {"r9cyh.py": lru.format(v=2.0)}),
        "from r9cyl import f",
        "f()",
    )
    res["R9-2_data_global"] = case(
        work,
        "data",
        lambda e: (
            w(
                e,
                {
                    "r9cyc.py": "GAIN = 1.0\n",
                    "r9cyd.pyx": "from r9cyc import GAIN\n\ndef f():\n    return GAIN\n",
                },
            ),
            cythonize(e, "r9cyd"),
        ),
        lambda e: w(e, {"r9cyc.py": "GAIN = 2.0\n"}),
        "from r9cyd import f",
        "f()",
    )
    res["R9-2_cdef_static_from_python"] = case(
        work,
        "static",
        lambda e: (
            w(
                e,
                {
                    "r9cyc.py": "GAIN = 1.0\n",
                    "r9cys.pyx": "import r9cyc\n\ncdef double G = r9cyc.GAIN\n\ndef f():\n    return G\n",
                },
            ),
            cythonize(e, "r9cys"),
        ),
        lambda e: w(e, {"r9cyc.py": "GAIN = 2.0\n"}),
        "from r9cys import f",
        "f()",
    )
    res["R9-3_cimport_cdef_function"] = case(
        work,
        "cimport",
        lambda e: (
            w(
                e,
                {
                    "r9cyb.pxd": "cdef double val()\n",
                    "r9cyb.pyx": "cdef double val():\n    return 1.0\n",
                    "r9cya.pyx": "from r9cyb cimport val\n\ndef f():\n    return val()\n",
                },
            ),
            cythonize(e, "r9cyb", "r9cya"),
        ),
        lambda e: (
            w(e, {"r9cyb.pyx": "cdef double val():\n    return 2.0\n"}),
            cythonize(e, "r9cyb"),
        ),
        "from r9cya import f",
        "f()",
    )
    import Cython

    print(json.dumps({"cython": Cython.__version__, **res}))


if __name__ == "__main__":
    main()
