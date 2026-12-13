"""TEST-ONLY: build the tests' small native fixtures (C extensions, shared libraries) portably.

``cc(args)`` runs ``cc *args`` on POSIX, unchanged. On Windows it builds the same thing with
MSVC (``cl`` and ``link`` from the Visual Studio build tools, found with ``vswhere`` and set up
by ``vcvarsall.bat`` for the interpreter's own architecture, so an arm64 Python gets arm64
DLLs). Only the POSIX flags the tests use are understood there; any other flag raises, so a
test never silently builds something other than what it asked for:

* ``-shared`` (a DLL), ``-c`` (an object only), ``-o OUT``, ``-I DIR``, ``-D NAME[=V]``,
  ``-O0``..``-O3``; ``-fPIC`` means nothing on Windows and is dropped;
* ``-L DIR`` and ``-lNAME``: links ``libNAME.dll`` (or ``NAME.dll``) found in a ``-L``
  directory, through an import library made from that DLL's exports at link time (so the
  name recorded is the DLL's name at that moment, as a POSIX link records a SONAME);
* ``-Wl,-rpath,DIR`` is dropped: Windows has no run-time search path. An extension module's
  own directory is searched for the DLLs it imports (Python 3.8+); a DLL elsewhere needs
  ``os.add_dll_directory``.

A DLL exports every external function its objects define (no ``__declspec(dllexport)`` is
needed in the sources), as a POSIX shared object does by default. Builds are reproducible
(``/Brepro``: no time stamps), as ``cc`` builds are: the same source gives the same bytes.
"""

from __future__ import annotations

import functools
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from collections.abc import Sequence
from pathlib import Path

WINDOWS = os.name == "nt"

#: the file-name suffix of a plain shared library on this platform
SHLIB = ".dll" if WINDOWS else (".dylib" if sys.platform == "darwin" else ".so")


def shlib(stem: str) -> str:
    """``lib<stem>`` + the platform's shared-library suffix (``libx.so``, ``libx.dll``)."""
    return f"lib{stem}{SHLIB}"


def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """Put the new binary ``src`` at ``dst`` as a new file, as compilers and installers do.

    POSIX: ``os.replace``. Windows does not let a loaded DLL's file be overwritten or deleted,
    but it may be renamed; so an installer (pip) moves the old file aside first and writes the
    new one in its place. Here an existing ``dst`` is moved into a fresh temporary directory
    on the same volume (it stays there while a process has it loaded)."""
    if WINDOWS and os.path.lexists(dst):
        aside = Path(tempfile.mkdtemp(prefix="replaced-", dir=_aside_root(Path(dst))))
        os.replace(dst, aside / Path(dst).name)
    os.replace(src, dst)


def _aside_root(dst: Path) -> str | None:
    """A directory on ``dst``'s volume for the files :func:`replace` moves aside: the system
    temporary directory when it is on that volume, else ``dst``'s parent."""
    tmp = tempfile.gettempdir()
    same = os.path.splitdrive(os.path.abspath(tmp))[0].lower() == (
        os.path.splitdrive(os.path.abspath(dst))[0].lower()
    )
    return tmp if same else str(dst.parent)


def have_cc() -> bool:
    """A C compiler the tests can use: ``cc`` on POSIX, MSVC on Windows."""
    if WINDOWS:
        return _msvc_env() is not None
    try:
        subprocess.run(["cc", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def cc(args: Sequence[str], *, cwd: str | os.PathLike[str] | None = None) -> None:
    """``cc *args`` (POSIX); its MSVC equivalent on Windows. Raises ``CalledProcessError``
    (with the compiler's output attached as a note) when the build fails."""
    if not WINDOWS:
        _run(["cc", *args], cwd=cwd)
        return
    _msvc_build(list(args), Path(cwd) if cwd is not None else None)


def _run(cmd: list[str], *, cwd=None, env=None) -> subprocess.CompletedProcess[bytes]:
    r = subprocess.run(cmd, capture_output=True, cwd=cwd, env=env)
    if r.returncode != 0:
        e = subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
        out = (r.stdout + r.stderr).decode(errors="replace").strip()
        e.add_note(out[-4000:])
        raise e
    return r


# --- Windows: MSVC --------------------------------------------------------------------------
_TARGET = {"win-amd64": "x64", "win-arm64": "arm64", "win32": "x86"}
_HOST = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64", "x86": "x86"}
_MACHINE = {"x64": "X64", "arm64": "ARM64", "x86": "X86"}


def _target() -> str:
    return _TARGET[sysconfig.get_platform()]


@functools.cache
def _msvc_env() -> dict[str, str] | None:
    """The environment ``vcvarsall.bat`` sets for building this interpreter's architecture,
    or None when no Visual Studio C++ build tools for it are installed."""
    if not WINDOWS:
        return None
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = Path(pf86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        return None
    target = _target()
    host = _HOST.get(platform.machine().lower(), target)
    component = "Microsoft.VisualStudio.Component.VC.Tools." + (
        "ARM64" if target == "arm64" else "x86.x64"
    )
    try:
        found = (
            subprocess.run(
                [
                    str(vswhere),
                    "-latest",
                    "-products",
                    "*",
                    "-requires",
                    component,
                    "-property",
                    "installationPath",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            .stdout.strip()
            .splitlines()
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    if not found:
        return None
    vcvars = Path(found[0]) / "VC" / "Auxiliary" / "Build" / "vcvarsall.bat"
    if not vcvars.is_file():
        return None
    spec = target if host == target else f"{host}_{target}"
    try:
        out = subprocess.run(
            f'cmd /u /c ""{vcvars}" {spec} && set"', capture_output=True, check=True
        ).stdout.decode("utf-16-le", errors="replace")
    except (OSError, subprocess.CalledProcessError):
        return None
    env: dict[str, str] = {}
    for line in out.splitlines():
        key, sep, value = line.partition("=")
        if sep and key and not key.startswith("="):
            env[key] = value
    path = next((v for k, v in env.items() if k.upper() == "PATH"), "")
    if not (shutil.which("cl", path=path) and shutil.which("link", path=path)):
        return None
    return env


def _tool(env: dict[str, str], name: str) -> str:
    path = next(v for k, v in env.items() if k.upper() == "PATH")
    found = shutil.which(name, path=path)
    assert found, name
    return found


def _exported_functions(env: dict[str, str], objs: list[Path]) -> list[str]:
    """Every external function the objects define (``dumpbin /symbols``)."""
    names: list[str] = []
    for obj in objs:
        text = _run([_tool(env, "dumpbin"), "/nologo", "/symbols", str(obj)], env=env)
        for line in text.stdout.decode(errors="replace").splitlines():
            # e.g. "008 00000000 SECT3  notype ()    External     | get"
            m = re.search(r"\bSECT[0-9A-F]+\s+\w+\s+\(\)\s+External\s+\|\s+(\S+)", line)
            if m and not m.group(1).startswith(("__", "?")):
                names.append(m.group(1))
    return sorted(set(names))


def _import_lib(env: dict[str, str], dll: Path, work: Path) -> Path:
    """An import library for ``dll`` made from its export table, naming it as it is now."""
    text = _run([_tool(env, "dumpbin"), "/nologo", "/exports", str(dll)], env=env)
    names: list[str] = []
    table = False
    for line in text.stdout.decode(errors="replace").splitlines():
        if re.match(r"\s*ordinal\s+hint\s+RVA\s+name", line):
            table = True
            continue
        if table:
            m = re.match(r"\s*\d+\s+[0-9A-F]+\s+[0-9A-F]+\s+(\S+)", line)
            if m:
                names.append(m.group(1))
            elif line.strip() and names:
                break
    deffile = work / f"{dll.name}.def"
    deffile.write_text(f'LIBRARY "{dll.name}"\nEXPORTS\n' + "".join(f"  {n}\n" for n in names))
    lib = work / f"{dll.name}.lib"
    _run(
        [
            _tool(env, "lib"),
            "/nologo",
            f"/def:{deffile}",
            f"/out:{lib}",
            f"/machine:{_MACHINE[_target()]}",
        ],
        env=env,
    )
    return lib


def _msvc_build(args: list[str], cwd: Path | None) -> None:
    env = _msvc_env()
    if env is None:
        raise FileNotFoundError("no MSVC C compiler (Visual Studio C++ build tools) found")
    base = cwd if cwd is not None else Path.cwd()

    def at(p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else base / q

    shared = compile_only = False
    out: Path | None = None
    cflags: list[str] = []
    sources: list[Path] = []
    objects: list[Path] = []
    libdirs: list[Path] = []
    libs: list[str] = []
    it = iter(args)
    for a in it:
        if a == "-shared":
            shared = True
        elif a == "-c":
            compile_only = True
        elif a == "-fPIC":
            pass
        elif a == "-o":
            out = at(next(it))
        elif a == "-I":
            cflags.append(f"/I{at(next(it))}")
        elif a == "-D":
            cflags.append(f"/D{next(it)}")
        elif a == "-L":
            libdirs.append(at(next(it)))
        elif a.startswith("-I"):
            cflags.append(f"/I{at(a[2:])}")
        elif a.startswith("-D"):
            cflags.append(f"/D{a[2:]}")
        elif a.startswith("-L"):
            libdirs.append(at(a[2:]))
        elif a.startswith("-l"):
            libs.append(a[2:])
        elif a in ("-O0", "-O1", "-O2", "-O3"):
            cflags.append({"-O0": "/Od", "-O1": "/O1"}.get(a, "/O2"))
        elif a.startswith("-Wl,-rpath,"):
            pass  # no run-time search path on Windows (see the module docstring)
        elif a.endswith(".c"):
            sources.append(at(a))
        elif a.endswith((".o", ".obj")):
            objects.append(at(a))
        else:
            raise NotImplementedError(f"cc flag {a!r} has no MSVC equivalent in _native_build")
    if out is None:
        raise NotImplementedError("_native_build needs -o on Windows")
    with tempfile.TemporaryDirectory(prefix="native-build-") as work_s:
        work = Path(work_s)
        # /Brepro: no time stamps, so the same source builds the same bytes, as cc does
        cl = [_tool(env, "cl"), "/nologo", "/c", "/MD", "/W1", "/Brepro", *cflags]
        if compile_only:
            if len(sources) != 1:
                raise NotImplementedError("-c with -o takes one source")
            _run([*cl, str(sources[0]), f"/Fo{out}"], cwd=base, env=env)
            return
        for i, src in enumerate(sources):
            obj = work / f"{i}_{src.stem}.obj"
            _run([*cl, str(src), f"/Fo{obj}"], cwd=base, env=env)
            objects.append(obj)
        link = [
            _tool(env, "link"),
            "/nologo",
            "/INCREMENTAL:NO",
            "/MANIFEST:NO",
            "/Brepro",
            f"/OUT:{out}",
            f"/LIBPATH:{Path(sys.base_prefix) / 'libs'}",
        ]
        for d in libdirs:
            link.append(f"/LIBPATH:{d}")
        for name in libs:
            dll = next(
                (
                    d / f
                    for d in libdirs
                    for f in (f"lib{name}.dll", f"{name}.dll")
                    if (d / f).is_file()
                ),
                None,
            )
            if dll is None:
                raise FileNotFoundError(f"-l{name}: no lib{name}.dll in {libdirs}")
            link.append(str(_import_lib(env, dll, work)))
        if shared:
            link += ["/DLL", f"/IMPLIB:{work / 'out.lib'}"]
            link += [f"/EXPORT:{n}" for n in _exported_functions(env, objects)]
        _run([*link, *map(str, objects)], cwd=base, env=env)
