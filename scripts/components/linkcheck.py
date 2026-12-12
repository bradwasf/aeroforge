"""Static-link declaration check for component builds (design §7, D8; R2-L2, R3-L1).

Static linking leaves no trace in the binary, so every compiler call of a build goes through
``scripts/components/ccwrap``, which logs ``CWD<TAB>'TOOL' 'ARG'...<TAB>quoting=sh[<TAB>KEY=VALUE]...``
(each argument shell-quoted, so the list read back is the one the tool got, issue #54 F2), copies
the call's response files and those they name (``rsp=``, F3, issue #89) and, for a link call,
asks the linker for its map (``map=PATH``) and records the SHA-256 of what the link wrote
(``out_sha256=``, issue #89 O6). Every call whose map was written is checked. Two independent
checks run on each link:

1. **The linker's own record** (primary). The map lists every archive member the linker loaded
   (ld64 ``-map`` "# Object files:", GNU ld ``-Map`` "Archive member included ..."), however the
   archive reached it: response files, ``-filelist``, linker scripts, ``LIBRARY_PATH``, the
   compiler driver's own directories, any file name. Each such archive must match a declared
   ``archive`` pattern. A build passes ``require_maps=True``: a link with no readable map fails.
2. **The argument list**, for logs without a map (and as a cross-check). Spellings are reduced to
   what the linker sees: driver and linker response files (``@file``) are expanded, ``-Wl,``/
   ``-Xlinker`` unwrapped, ld64 ``-filelist`` read, GNU ``--library``/``-l:``/``--library-path``
   and the ld64 ``-weak-l``/``-force_load``/... forms normalised. Every ``-L`` (and ``LIBRARY_PATH``
   and driver ``-B``) directory applies to every ``-l``, as both linkers do. Each input is judged
   by its **content**, not its name: an ``ar`` archive (``!<arch>``/``!<thin>``, or a universal
   file holding one) is an archive whatever it is called; a GNU text input is a linker script,
   whose ``INPUT``/``GROUP``/``AS_NEEDED`` entries are followed, and any other script command is
   refused. A ``-l`` that no directory resolves is refused unless it names an OS library.

Static runtime flags (``-static``, ``-static-lib*``, ``-Bstatic``) must match a declared ``flag``.
"""

from __future__ import annotations

import glob
import os
import posixpath
import re
import shlex
import struct
from pathlib import Path
from typing import Any

# Libraries the C library / libSystem provides as shared objects in every default search path;
# a -l naming one of them that no explicit directory resolves is linked dynamically.
OS_SHARED_LIBS = {"c", "m", "dl", "pthread", "rt", "util", "System"}
# Per directory, in the order each linker tries them (ld64: -search_paths_first, the default
# since Xcode 4; GNU ld without -Bstatic). The first directory holding any candidate wins.
LINKER_SUFFIXES = {"ld64": (".tbd", ".dylib", ".so", ".a"), "gnu": (".so", ".a")}
_ARCHIVE_MAGIC = (b"!<arch>\n", b"!<thin>\n")
# Link classification (R4-L1), the same rule as ``ccwrap``. Option values are skipped, so
# ``-Xlinker -S`` or ``-dumpdir DIR`` does not read as a compile-only flag; only the words below
# stop a call before the link; and anything that can name an input (a non-option, ``-l``,
# ``-Wl,``, a ``-X*`` value, ``@file``, ``--config``, ``-specs``) makes the call a link, so a call
# that cannot be classified is checked as one (fail closed).
_COMPILE_ONLY = {"-c", "-E", "-S", "-M", "-MM", "-fsyntax-only"}
_QUERIES = {"-dumpversion", "-dumpmachine", "-dumpspecs", "-dumpfullversion", "--version", "--help",
            "--target-help", "-###"}
_QUERY_PREFIX = ("-print-", "--print-", "--help=")
# Options whose next argument is a value that is never an input ...
_CLASSIFY_VALUE = {"-o", "-MF", "-MT", "-MQ", "-dumpdir", "-dumpbase", "-dumpbase-ext", "-x", "-arch",
                   "-isysroot", "--sysroot", "-include", "-imacros", "-I", "-isystem", "-iquote",
                   "-idirafter", "-iprefix", "-iwithprefix", "-iwithprefixbefore", "-imultilib", "-u",
                   "-target", "--target", "-mllvm", "-aux-info", "-J", "-L", "-B", "-F", "-e", "-z",
                   "-D", "-U", "-A", "-Xassembler", "-Xpreprocessor", "-Xclang"}
# ... and options whose value is, or may add, a linker input.
_CLASSIFY_INPUT_VALUE = {"-l", "-T", "-Xlinker", "-specs", "--specs", "--config", "-framework"}
_INPUT_PREFIX = ("-l", "-Wl,", "@", "-specs=", "--specs=", "--config=")
_MAX_EXPANSION = 16  # nested response files / linker scripts
# Linker options that take the next argument(s) as a value (not an input file).
_LD_VALUE_OPTS = {
    "-o": 1, "-rpath": 1, "-install_name": 1, "-dylib_install_name": 1, "-soname": 1, "-h": 1,
    "-e": 1, "--entry": 1, "-arch": 1, "-syslibroot": 1, "-u": 1, "-U": 1, "--undefined": 1,
    "-y": 1, "--defsym": 1, "-z": 1, "-m": 1, "-Map": 1, "-map": 1, "-exported_symbols_list": 1,
    "-unexported_symbols_list": 1, "-exported_symbol": 1, "-unexported_symbol": 1,
    "-order_file": 1, "-dynamic-linker": 1, "--dynamic-linker": 1, "-I": 1,
    "--version-script": 1, "-current_version": 1, "-compatibility_version": 1,
    "-macos_version_min": 1, "-macosx_version_min": 1, "-object_path_lto": 1, "-lto_library": 1,
    "-headerpad": 1, "-rpath-link": 1, "-undefined": 1, "-multiply_defined": 1, "-image_base": 1,
    "-stack_size": 1, "-mllvm": 1, "-sectalign": 3, "-sectcreate": 3, "-segaddr": 2,
    "-platform_version": 3, "-alias": 2, "-sectorder": 3, "-dylib_file": 1, "-final_output": 1,
    "-dependency_info": 1, "-cache_path_lto": 1, "-add_ast_path": 1, "-reexported_symbols_list": 1,
}
# Linker options whose value is an input file (ld64).
_LD_FILE_OPTS = {"-force_load", "-load_hidden", "-weak_library", "-reexport_library",
                 "-lazy_library", "-needed_library", "-upward_library"}
_LD_FRAMEWORK_OPTS = {"-framework", "-weak_framework", "-needed_framework", "-reexport_framework",
                      "-lazy_framework", "-upward_framework"}
_LD64_LIB_PREFIX = re.compile(r"^-(weak|needed|reexport|lazy|upward|hidden)-l(.+)$")
# Driver options that take the next argument as a value.
_DRIVER_VALUE_OPTS = {"-o", "-x", "-arch", "-isysroot", "-MF", "-MT", "-MQ", "-include", "-imacros",
                      "-I", "-isystem", "-iquote", "-idirafter", "-u", "-target", "--target",
                      "-mllvm", "-Xassembler", "-Xpreprocessor", "-Xclang", "-aux-info", "-J"}


# Inputs the compiler driver compiles itself (GCC's suffix table; clang adds a few), so the
# linker never sees them: a link line may name sources (compile and link in one call, R4-L4).
# With ``-x LANG`` in effect, every later file is compiled as LANG until ``-x none``.
_SOURCE_SUFFIXES = frozenset(
    ".c .i .ii .m .mi .mm .M .mii .h .H .hh .hp .hxx .hpp .HPP .h++ .tcc .cc .cp .cxx .cpp .CPP .c++ .C "
    ".f .for .ftn .F .FOR .fpp .FPP .FTN .f77 .F77 .f90 .f95 .f03 .f08 .F90 .F95 .F03 .F08 "
    ".s .S .sx .go .d .di .dd .ads .adb .m2 .cl .cu .hip .cppm .ixx".split())


def is_source(name: str) -> bool:
    """Whether the compiler driver compiles ``name`` (by suffix) rather than passing it on."""
    base = posixpath.basename(name)
    dot = base.rfind(".")
    return dot > 0 and base[dot:] in _SOURCE_SUFFIXES


def is_link(argv: list[str]) -> bool:
    """The same rule as ``ccwrap`` (R4-L1): no compile-only or query word outside an option's
    value, and at least one argument that names or may add an input."""
    inputs = False
    i, args = 0, argv[1:]
    while i < len(args):
        a = args[i]
        value_input = None
        if a in _COMPILE_ONLY or a in _QUERIES or a.startswith(_QUERY_PREFIX):
            return False
        if a in _CLASSIFY_VALUE:
            value_input = False
        elif a in _CLASSIFY_INPUT_VALUE or (a.startswith("-X") and "=" not in a):
            value_input = True  # -Xlinker, -Xarch_*, any other -X option: value skipped
        elif a == "-" or not a.startswith("-") or a.startswith(_INPUT_PREFIX):
            inputs = True
        if value_input is not None:
            i += 1
            if value_input and i < len(args) and not args[i].startswith("-"):
                inputs = True
        i += 1
    return inputs


def parse_log(arglog: Path, *, every_call: bool = False, require_quoting: bool = False,
              ) -> list[tuple[str | None, list[str], dict[str, str]]]:
    """``(cwd, argv, fields)`` for every recorded link call (with ``every_call``: every call).

    ``ccwrap`` writes the arguments shell-quoted and marks the line ``quoting=sh`` (issue #54
    F2), so ``argv`` is exactly the list the tool got; a marked line that does not parse stops
    the check (fail closed). Lines without the mark (older logs, hand-written tests) are split
    on spaces, as before; with ``require_quoting`` (builds) such a line stops the check.

    The log is split on ``\\n`` only, the one separator ``ccwrap`` refuses inside a line: text
    mode and ``str.splitlines`` also break at ``\\r``, ``\\v``, ``\\f``, ``\\x1c``-``\\x1e``,
    ``\\x85``, U+2028 and U+2029, which an argument may hold, and a field such as ``map=`` cut
    off onto a line of its own would never be read (PR #79 review B1)."""
    links = []
    lines = arglog.read_bytes().split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for n, raw in enumerate(lines, 1):
        ln = raw.decode("utf-8", "surrogateescape")
        parts = ln.split("\t")
        cwd, cmd, extra = (parts[0], parts[1], parts[2:]) if len(parts) > 1 else (None, ln, [])
        fields = dict(f.split("=", 1) for f in extra if "=" in f)
        if fields.get("quoting") == "sh":
            try:
                argv = shlex.split(cmd)
            except ValueError as e:
                raise SystemExit(f"{arglog} line {n} cannot be read ({e}); the build cannot be "
                                 "checked") from None
        elif require_quoting:
            raise SystemExit(f"{arglog} line {n} was not written by ccwrap (no quoting=sh); the "
                             "build cannot be checked")
        else:
            argv = cmd.split()
        if argv and (every_call or is_link(argv)):
            links.append((cwd, argv, fields))
    return links


def response_copies(fields: dict[str, str]) -> dict[str, str] | None:
    """``ccwrap``'s call-time copies of the call's response files (``rsp='FILE' 'COPY' ...``,
    issue #54 F3), by the file as written; ``None`` if the field cannot be read."""
    if "rsp" not in fields:
        return {}
    try:
        words = shlex.split(fields["rsp"])
    except ValueError:
        return None
    if len(words) % 2:
        return None
    return dict(zip(words[::2], words[1::2], strict=True))


def file_kind(p: Path) -> str:
    """``archive``, ``object`` (ELF, Mach-O, PE, ...), ``text``, ``missing`` or ``other``."""
    try:
        with open(p, "rb") as fh:
            head = fh.read(4096)
            if head[:8] in _ARCHIVE_MAGIC:
                return "archive"
            if head[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and len(head) >= 8:
                wide = head[3] == 0xBF
                n = struct.unpack(">I", head[4:8])[0]
                if 0 < n <= 64:  # a universal file (Java class files have n >= 45 << 16)
                    size = 32 if wide else 20
                    for i in range(n):
                        fh.seek(8 + i * size)
                        e = fh.read(size)
                        if len(e) < size:
                            break
                        off = struct.unpack(">Q", e[8:16])[0] if wide else struct.unpack(">I", e[8:12])[0]
                        fh.seek(off)
                        if fh.read(8) in _ARCHIVE_MAGIC:
                            return "archive"
                    return "object"
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return "missing"
    except OSError:
        return "other"
    if head[:4] in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
                    b"\xfe\xed\xfa\xce") or head[:2] == b"MZ":
        return "object"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return "other"
    return "text"


_SCRIPT_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\s*\(|\)|[^\s(),]+")
_SCRIPT_OK = {"INPUT", "GROUP", "AS_NEEDED", "OUTPUT_FORMAT", "OUTPUT_ARCH"}


def script_inputs(text: str) -> list[str] | str:
    """Inputs named by a GNU implicit linker script (``INPUT``/``GROUP``/``AS_NEEDED``), or a
    reason why it cannot be checked (any other command)."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    out: list[str] = []
    stack: list[str] = []
    for tok in _SCRIPT_TOKEN.findall(text):
        if tok.endswith("("):
            cmd = tok[:-1].strip()
            if cmd not in _SCRIPT_OK:
                return f"linker script command {cmd}"
            stack.append(cmd)
        elif tok == ")":
            if not stack:
                return "unbalanced linker script"
            stack.pop()
        elif not stack:
            return f"linker script text {tok!r} outside INPUT/GROUP"
        elif stack[-1] in ("INPUT", "GROUP", "AS_NEEDED"):
            out.append(tok)
    if stack:
        return "unbalanced linker script"
    return out


def _archive_of(entry: str) -> str | None:
    """``ARCHIVE`` of a map entry ``ARCHIVE(MEMBER)``: the ``(`` that balances the entry's final
    ``)`` opens the member, so parentheses inside a member name (``x(1).o``) or a directory
    (``build(1)/``) keep their archive (R4-L2). ``None`` for an entry that is not of this form;
    ``""`` for one that cannot be split unambiguously (unbalanced, or a ``(`` or ``)`` left in the
    archive's file name), which makes the whole map "not understood" (fail closed)."""
    if not entry.endswith(")"):
        return None
    depth = 0
    for i in range(len(entry) - 1, -1, -1):
        if entry[i] == ")":
            depth += 1
        elif entry[i] == "(":
            depth -= 1
            if depth == 0:
                arch = re.sub(r"\[\d+\]$", "", entry[:i])  # ld64: libfoo.a[2](foo.o)
                base = posixpath.basename(arch)
                return arch if base and "(" not in base and ")" not in base else ""
    return ""


_GNU_SECTIONS = ("Discarded input sections", "Memory Configuration", "Allocating common",
                 "As-needed library", "Linker script and memory map", "Merging program properties")


def map_archives(text: str) -> list[str] | None:
    """Archives the linker loaded members from, per its map; ``None`` if not a map we know (or
    an entry in it cannot be read exactly)."""
    if "# Object files:" in text:  # ld64: "[  n] PATH" or "[  n] ARCHIVE(MEMBER)"
        sec = text.split("# Object files:", 1)[1]
        out = []
        for ln in sec.splitlines()[1:]:
            if ln.startswith("# "):
                break
            m = re.match(r"\[\s*\d+\]\s+(.*\S)\s*$", ln)
            if m:
                a = _archive_of(m.group(1))
                if a == "":
                    return None
                if a is not None:
                    out.append(a)
        return out
    if "Memory Configuration" in text or "Linker script and memory map" in text:  # GNU ld
        if "Archive member included" not in text:
            return []
        sec = text.split("Archive member included", 1)[1].splitlines()[1:]
        out = []
        for ln in sec:
            if not ln.strip() or ln[0].isspace():
                continue  # blank, or the "referenced by FILE (SYMBOL)" continuation line
            if ln.startswith(_GNU_SECTIONS):
                break
            # GNU ld prints ARCHIVE(MEMBER), pads to column 30 and prints FILE (SYMBOL) on the
            # same line when the entry is shorter than 29 characters, else on the next line
            short = len(ln) > 30 and ln[29] == " " and ln[30] != " "
            a = _archive_of(ln[:30].rstrip() if short else ln.rstrip())
            if not a:
                return None  # an unknown line or an entry that cannot be split exactly
            out.append(a)
        return out
    return None


def map_problem(text: str) -> str | None:
    """Why a map is not complete (R4-L3), or ``None``. ld64 writes ``# Object files:`` first, so a
    map cut inside the object list would hide every archive after the cut: the ``# Sections:``
    and ``# Symbols:`` sections must follow it. GNU ld writes the archive list before
    ``Memory Configuration``, which must follow it."""
    if "# Object files:" in text:
        i = text.index("# Object files:")
        j = text.find("\n# Sections:", i)
        k = text.find("\n# Symbols:", j) if j >= 0 else -1
        if j < 0 or k < 0 or not text.endswith("\n"):
            return "ld64 map is incomplete (no '# Sections:' and '# Symbols:' after the object list)"
        return None
    i = text.find("Archive member included")
    if text.find("Memory Configuration", max(i, 0)) < 0:
        return "GNU ld map is incomplete (no 'Memory Configuration' after the archive list)"
    return None


class _Link:
    """Reduce one link call to the linker's inputs and judge each by content."""

    def __init__(self, linker: str, cwd: str | None, path_map: dict[str, Path] | None,
                 library_path: str | None, copies: dict[str, str] | None = None, *,
                 require_copies: bool = False) -> None:
        self.linker, self.cwd, self.path_map = linker, cwd, path_map or {}
        self.copies = copies or {}  # response file as written -> ccwrap's call-time copy
        # builds: every response file (at any depth) must be read from ccwrap's call-time copy
        self.require_copies = require_copies
        self.lib_dirs: list[str] = []
        self.extra_dirs = [d for d in (library_path or "").split(":") if d]
        self.fw_dirs: list[str] = []
        self.items: list[tuple[str, str, bool]] = []  # (kind, value, static_mode)
        self.flags: list[str] = []
        self.static = False
        self.lang: str | None = None  # driver -x LANG in effect
        self.compiled: list[str] = []  # sources on the link line, compiled by the driver
        self.problems: list[str] = []
        self.archives: list[tuple[str, str]] = []  # (as written, resolved path)

    def host(self, d: str, base: str | None = None) -> Path | None:
        if not posixpath.isabs(d):
            base = base or self.cwd
            if base is None:
                return None
            d = posixpath.join(base, d)
        for prefix, to in self.path_map.items():
            if d == prefix or d.startswith(prefix.rstrip("/") + "/"):
                return to / posixpath.relpath(d, prefix)
        return Path(d)

    def _read(self, ref: str, what: str, depth: int) -> str | None:
        """Text of a response file or file list; records a problem (fail closed) if unreadable."""
        if depth > _MAX_EXPANSION:
            self.problems.append(f"{what} {ref} nested more than {_MAX_EXPANSION} deep")
            return None
        copy = self.copies.get(ref)
        if copy is None and self.require_copies and what == "response file":
            # ccwrap copies every response file it can read, nested ones too (issue #89): one
            # without a copy was not what the tool read, or was missing when the call ran
            self.problems.append(f"{what} {ref} has no call-time copy (the link cannot be checked)")
            return None
        # the copy ccwrap made when the call ran (Ninja deletes the file afterwards, F3); it
        # is what the tool read, even if the file was rewritten since. ccwrap writes absolute
        # copy paths, so a relative one is not followed.
        hp = self.host(ref) if copy is None else self.host(copy) if posixpath.isabs(copy) else None
        try:
            if hp is None:
                raise OSError
            return hp.read_text()
        except (OSError, UnicodeDecodeError):
            self.problems.append(f"{what} {ref} cannot be read (the link cannot be checked)")
            return None

    def _rsp(self, ref: str, depth: int) -> list[str]:
        text = self._read(ref, "response file", depth)
        try:
            return shlex.split(text) if text is not None else []
        except ValueError:
            self.problems.append(f"response file {ref} cannot be parsed")
            return []

    def expand_driver_files(self, args: list[str], depth: int = 0) -> list[str]:
        """``args`` with driver response files (``@file``) replaced by their contents."""
        out: list[str] = []
        for a in args:
            if a.startswith("@") and len(a) > 1:
                out += self.expand_driver_files(self._rsp(a[1:], depth + 1), depth + 1)
            else:
                out.append(a)
        return out

    # -- driver level ---------------------------------------------------------------------
    def driver(self, args: list[str], depth: int = 0) -> list[str]:
        """Linker-level argument list of a compiler driver call (argv[1:])."""
        ld: list[str] = []
        i = 0
        while i < len(args):
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else None
            if a.startswith("@") and len(a) > 1:
                ld += self.driver(self._rsp(a[1:], depth + 1), depth + 1)
            elif a.startswith("-Wl,"):
                ld += a.split(",")[1:]
            elif a == "-Xlinker" and nxt is not None:
                ld.append(nxt)
                i += 1
            elif a in _LD_FRAMEWORK_OPTS and nxt is not None:
                ld += [a, nxt]
                i += 1
            elif a in ("-l", "-L") and nxt is not None:
                ld.append(a + nxt)
                i += 1
            elif a.startswith(("-l", "-L")):
                ld.append(a)
            elif a in ("-static", "-Bstatic", "-Bdynamic") or a.startswith("-static-lib"):
                ld.append(a)
            elif a == "-B" and nxt is not None:
                self.extra_dirs.append(nxt)
                i += 1
            elif a.startswith("-B"):
                self.extra_dirs.append(a[2:])
            elif a in ("-F",) and nxt is not None:
                self.fw_dirs.append(nxt)
                i += 1
            elif a.startswith("-F") and len(a) > 2:
                self.fw_dirs.append(a[2:])
            elif a in ("-T",) and nxt is not None:
                ld += [a, nxt]
                i += 1
            elif a == "-x" and nxt is not None:
                self.lang = None if nxt == "none" else nxt
                i += 1
            elif a.startswith("-x") and len(a) > 2:
                self.lang = None if a[2:] == "none" else a[2:]
            elif a in _DRIVER_VALUE_OPTS and nxt is not None:
                i += 1
            elif a.startswith("-"):
                pass
            elif self.lang is not None or is_source(a):
                self.compiled.append(a)  # compiled by the driver; its object is in the map
            else:
                ld.append(a)
            i += 1
        return ld

    # -- linker level ---------------------------------------------------------------------
    def linker_args(self, args: list[str], depth: int = 0) -> None:
        i = 0
        while i < len(args):
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else None
            take = nxt is not None
            if a.startswith("@") and len(a) > 1:
                self.linker_args(self._rsp(a[1:], depth + 1), depth + 1)
            elif a == "-filelist" and take:
                path, _, d = nxt.partition(",")  # type: ignore[union-attr]
                for f in (self._read(path, "-filelist", depth + 1) or "").splitlines():
                    if f.strip():
                        self.items.append(("file", posixpath.join(d, f.strip()) if d else f.strip(), self.static))
                i += 1
            elif a in _LD_FILE_OPTS and take:
                self.items.append(("file", nxt, self.static))  # type: ignore[arg-type]
                i += 1
            elif a in _LD_FRAMEWORK_OPTS and take:
                self.items.append(("framework", nxt, self.static))  # type: ignore[arg-type]
                i += 1
            elif a in _LD_VALUE_OPTS and take:
                i += _LD_VALUE_OPTS[a]
            elif a in ("-l", "--library") and take:
                self.items.append(("lib", nxt, self.static))  # type: ignore[arg-type]
                i += 1
            elif a.startswith("--library="):
                self.items.append(("lib", a.split("=", 1)[1], self.static))
            elif a in ("-L", "--library-path") and take:
                self.lib_dirs.append(nxt)  # type: ignore[arg-type]
                i += 1
            elif a.startswith("--library-path="):
                self.lib_dirs.append(a.split("=", 1)[1])
            elif a.startswith("-L") and len(a) > 2:
                self.lib_dirs.append(a[2:])
            elif (m := _LD64_LIB_PREFIX.match(a)) is not None:
                self.items.append(("lib", m.group(2), self.static))
            elif a.startswith("-l") and len(a) > 2:
                self.items.append(("lib", a[2:], self.static))
            elif a == "-F" and take:
                self.fw_dirs.append(nxt)  # type: ignore[arg-type]
                i += 1
            elif a.startswith("-F") and len(a) > 2:
                self.fw_dirs.append(a[2:])
            elif a in ("-T", "--script", "-dT", "--default-script") and take:
                self.items.append(("script", nxt, self.static))  # type: ignore[arg-type]
                i += 1
            elif a.startswith(("--script=", "--default-script=")):
                self.items.append(("script", a.split("=", 1)[1], self.static))
            elif a in ("-static", "-Bstatic", "-dn", "-non_shared"):
                self.static = True
                self.flags.append(a)
            elif a in ("-Bdynamic", "-dy", "-call_shared"):
                self.static = False
            elif a.startswith("-static-lib"):
                self.flags.append(a)
            elif a.startswith("-"):
                pass
            else:
                self.items.append(("file", a, self.static))
            i += 1

    # -- resolution -----------------------------------------------------------------------
    def _find_lib(self, name: str, static: bool) -> tuple[Path | None, list[str]]:
        dirs = [*self.lib_dirs, *self.extra_dirs]
        if name.startswith(":"):
            names = [name[1:]]
        else:
            sfx = (".a",) if static else LINKER_SUFFIXES[self.linker]
            names = [f"lib{name}{s}" for s in sfx]
        for d in dirs:
            hd = self.host(d)
            if hd is None:
                self.problems.append(f"-l{name} (relative directory {d} with no recorded working directory)")
                return None, dirs
            for n in names:
                if (hd / n).is_file():
                    return hd / n, dirs
        return None, dirs

    def judge(self, written: str, path: Path, depth: int) -> None:
        kind = file_kind(path)
        if kind == "archive":
            self.archives.append((written, str(path)))
        elif kind == "text" and self.linker == "gnu":
            if depth > _MAX_EXPANSION:
                self.problems.append(f"{written}: linker scripts nested more than {_MAX_EXPANSION} deep")
                return
            try:
                got = script_inputs(path.read_text())
            except (OSError, UnicodeDecodeError):
                got = "unreadable linker script"
            if isinstance(got, str):
                self.problems.append(f"{written} -> {path}: {got} (cannot be checked)")
                return
            for tok in got:
                if tok.startswith("-l"):
                    self.resolve_lib(tok[2:], False, f"{written} -> {tok}", depth + 1)
                elif posixpath.isabs(tok):
                    self.judge(f"{written} -> {tok}", self.host(tok) or Path(tok), depth + 1)
                else:  # GNU ld: the current directory, then the library search path
                    cands = [self.host(posixpath.join(d, tok)) for d in (".", *self.lib_dirs, *self.extra_dirs)]
                    hit = next((c for c in cands if c is not None and c.is_file()), None)
                    if hit is not None:
                        self.judge(f"{written} -> {tok}", hit, depth + 1)

    def resolve_lib(self, name: str, static: bool, written: str, depth: int = 0) -> None:
        found, dirs = self._find_lib(name, static)
        if found is not None:
            self.judge(written, found, depth)
        elif static or name.lstrip(":") not in OS_SHARED_LIBS:
            self.problems.append(f"-l{name} (not found in {dirs}; the linker may take an archive "
                                 "from the compiler's own directories)")

    def resolve(self) -> None:
        for kind, value, static in self.items:
            if kind == "lib":
                self.resolve_lib(value, static, f"-l{value}")
            elif kind == "file":
                hp = self.host(value)
                if hp is not None:
                    self.judge(value, hp, 0)
            elif kind == "script":
                hp = self.host(value)
                if hp is None or file_kind(hp) != "text":
                    self.problems.append(f"linker script {value} cannot be read")
                elif self.linker != "gnu":
                    self.problems.append(f"linker script {value} on ld64")
                else:
                    self.judge(value, hp, 0)
            elif kind == "framework":
                for d in self.fw_dirs:
                    hd = self.host(d)
                    if hd is not None and (hd / f"{value}.framework" / value).is_file():
                        self.judge(f"-framework {value}", hd / f"{value}.framework" / value, 0)
                        break


def _map_written(cwd: str | None, fields: dict[str, str], linker: str,
                 path_map: dict[str, Path] | None) -> bool:
    """Whether the linker wrote the call's map (``ccwrap`` creates it empty with ``mktemp``)."""
    mp = fields.get("map")
    hp = _Link(linker, cwd, path_map, None).host(mp) if mp else None
    try:
        return hp is not None and hp.stat().st_size > 0
    except OSError:
        return False


def _calls_to_check(calls: list[tuple[str | None, list[str], dict[str, str]]], linker: str,
                    path_map: dict[str, Path] | None, *, require_copies: bool = False,
                    ) -> list[tuple[str | None, list[str], dict[str, str]]]:
    """The link calls. Every call whose linker map was written is one: the linker ran, whatever
    the logged arguments look like (issue #54, R5-L1). Otherwise ``is_link`` on the logged
    arguments, after expanding driver response files (a call whose ``@file`` holds ``-c`` is a
    compile; ``ccwrap`` cannot see inside it and asks for a map anyway). A response file that
    cannot be read keeps the call a link (fail closed)."""
    out = []
    for cwd, argv, fields in calls:
        if _map_written(cwd, fields, linker, path_map):
            out.append((cwd, argv, fields))
            continue
        if not is_link(argv):
            continue
        if any(a.startswith("@") and len(a) > 1 for a in argv[1:]):
            probe = _Link(linker, cwd, path_map, None, response_copies(fields),
                          require_copies=require_copies)
            expanded = probe.expand_driver_files(argv[1:])
            if not probe.problems and not is_link([argv[0], *expanded]):
                continue
        out.append((cwd, argv, fields))
    return out


def _output_of(argv: list[str]) -> str:
    """The file a compiler driver call writes (``-o FILE`` / ``-oFILE``; ``a.out`` without)."""
    out, i = "a.out", 1
    while i < len(argv):
        a = argv[i]
        if a == "-o" and i + 1 < len(argv):
            out = argv[i + 1]
            i += 1
        elif a.startswith("-o") and len(a) > 2 and not a.startswith("-objc"):
            out = a[2:]
        i += 1
    return out


def linked_outputs(arglog: Path, *, linker: str, path_map: dict[str, Path] | None = None,
                   ) -> dict[str, str]:
    """SHA-256 of each file a checked link wrote (a call whose linker map was written), by
    path; read before the maps are deleted. A build ties its binary to one of them (O6), so a
    binary linked outside ``ccwrap`` (a recipe ignoring ``$FC``/``$CC``) is refused.

    The hash is the one ``ccwrap`` logged (``out_sha256=``) when the link's tool exited, not the
    file's content now (issue #89): a binary overwritten after its checked link is not tied. A
    mapped link with no logged hash (it failed, wrote no file, or the line is not ccwrap's)
    ties nothing.
    """
    out: dict[str, str] = {}
    for cwd, argv, fields in parse_log(arglog, every_call=True):
        if not _map_written(cwd, fields, linker, path_map):
            continue
        sha = fields.get("out_sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            continue
        hp = _Link(linker, cwd, path_map, None).host(_output_of(argv))
        out[str(hp) if hp is not None else _output_of(argv)] = sha
    return out


def check_static_links(arglog: Path, declared: list[dict[str, Any]], *, linker: str | None = None,
                       path_map: dict[str, Path] | None = None, require_maps: bool = False,
                       delete_maps: bool = False, require_quoting: bool = False,
                       require_rsp_copies: bool = False) -> dict[str, Any]:
    """Every static library that reaches a link must be declared by the definition (D8).

    Each ``-static``/``-static-lib*``/``-Bstatic`` flag must match a declared ``flag``; each
    archive (by content) the arguments name, and each archive the linker's map says it loaded,
    must match a declared ``archive`` pattern. ``path_map`` maps container paths (``/w``) to the
    host. ``require_maps`` (builds): every link must have a readable, complete linker map of its
    own (R4-L3: no two links may name one map), and every non-empty ``ccwrap`` map file on disk
    (``ARGLOG.map.*``) must be one a checked link names: a map the log does not account for is
    a link that was never checked (PR #79 review B1), whatever happened to its log line.
    ``require_quoting`` (builds): every log line must be ``ccwrap``'s quoted form.
    ``require_rsp_copies`` (builds): every response file a link reads, nested ones included, must
    be ``ccwrap``'s call-time copy (issue #89), never the file as it is when the check runs.
    ``delete_maps`` (builds): every map file and response-file copy the log names (and every
    unaccounted map) is deleted once read. Returns the number of link lines, the declared entries used
    and the archives the maps list.
    """
    import sys

    linker = linker or ("ld64" if sys.platform == "darwin" else "gnu")
    if linker not in LINKER_SUFFIXES:
        raise SystemExit(f"unknown linker {linker}")
    if not arglog.is_file():
        raise SystemExit("no compiler calls were recorded (ccwrap was bypassed)")
    calls = parse_log(arglog, every_call=True, require_quoting=require_quoting)
    links = _calls_to_check(calls, linker, path_map, require_copies=require_rsp_copies)
    if not links:
        raise SystemExit("no link step was recorded")
    seen_maps: set[str] = set()

    used: set[str] = set()
    undeclared: list[str] = []
    mapped: set[str] = set()

    def match_archive(path: str) -> dict[str, Any] | None:
        return next((s for s in declared if "archive" in s and re.search(s["archive"], path)), None)

    for cwd, argv, fields in links:
        copies = response_copies(fields)
        lk = _Link(linker, cwd, path_map, fields.get("LIBRARY_PATH"), copies,
                   require_copies=require_rsp_copies)
        if copies is None:
            undeclared.append(f"response-file copies of {' '.join(argv[:3])} ... cannot be read")
        lk.linker_args(lk.driver(argv[1:]))
        lk.resolve()
        undeclared += lk.problems
        for f in lk.flags:
            hit = next((s for s in declared if s.get("flag") == f), None)
            if hit is None:
                undeclared.append(f)
            else:
                used.add(hit["name"])
        for written, path in lk.archives:
            hit = match_archive(path)
            if hit is None:
                undeclared.append(written if written == path else f"{written} -> {path}")
            else:
                used.add(hit["name"])
        mp = fields.get("map")
        if mp is None:
            if require_maps:
                undeclared.append(f"link with no linker map ({' '.join(argv[:3])} ...)")
            continue
        hp = lk.host(mp)
        key = posixpath.normpath(str(hp) if hp is not None else mp)
        if key in seen_maps:
            undeclared.append(f"linker map {mp} is named by more than one link")
            continue
        seen_maps.add(key)
        try:
            text = hp.read_text(errors="replace") if hp is not None else None
        except OSError:
            text = None
        archives = map_archives(text) if text is not None else None
        if archives is None:
            if require_maps or text is not None:
                undeclared.append(f"linker map {mp} missing or not understood")
            continue
        incomplete = map_problem(text) if text is not None else None
        if incomplete is not None:
            undeclared.append(f"linker map {mp}: {incomplete}")
            continue
        for a in archives:
            norm = posixpath.normpath(a)
            mapped.add(norm)
            hit = match_archive(norm)
            if hit is None:
                undeclared.append(f"{norm} (loaded by the linker, per its map)")
            else:
                used.add(hit["name"])
    orphans: list[Path] = []
    if require_maps:
        claimed = {os.path.realpath(k) for k in seen_maps}
        for f in sorted(arglog.parent.glob(glob.escape(arglog.name) + ".map.*")):
            try:
                written = f.is_file() and f.stat().st_size > 0
            except OSError:
                written = True  # cannot tell: fail closed
            if os.path.realpath(f) not in claimed:
                orphans.append(f)
                if written:
                    undeclared.append(f"linker map {f.name} is named by no checked link (a link "
                                      "the log does not account for)")
    if delete_maps:  # and ccwrap's response-file copies
        for f in orphans:
            f.unlink(missing_ok=True)
        for cwd, _, fields in calls:
            mp = fields.get("map")
            lk = _Link(linker, cwd, path_map, None)
            for f in ([mp] if mp else []) + [c for c in (response_copies(fields) or {}).values()
                                              if posixpath.isabs(c)]:
                hp = lk.host(f)
                if hp is not None:
                    hp.unlink(missing_ok=True)
    if undeclared:
        raise SystemExit("static libraries on the link line are not declared in build.static_libraries "
                         f"(declare them with their licences): {sorted(set(undeclared))}")
    return {"link_lines": len(links), "used": sorted(used), "linker_map_archives": sorted(mapped)}
