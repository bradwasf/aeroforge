"""Round-4 verification (R3-L1) with GNU ld 2.44: real links through ccwrap, judged by linkcheck.

Run inside gcc:14, offline, with the repository mounted read-only at /src:

    docker run --rm --network none --platform linux/arm64 -v "$PWD":/src:ro gcc:14 \
        python3 /src/validation/scripts/verify_components_r4_gnu_links.py [CASE ...]

Every case links main.o against an undeclared libfoo.a (main exits 7 only if foo() is linked) after
a clean link of the same build has been recorded, and prints the link result and linkcheck's
verdict. The last block cuts and empties a real GNU map to check that a damaged map fails closed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/src/scripts/components")
from linkcheck import check_static_links

CCWRAP = "/src/scripts/components/ccwrap"


def sh(cmd: str, cwd: Path, env: dict[str, str] | None = None) -> tuple[int, str]:
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, shell=True)
    return r.returncode, r.stdout + r.stderr


def checked(log: Path) -> str:
    try:
        return "ACCEPTED " + str(check_static_links(log, [], linker="gnu", require_maps=True))
    except SystemExit as e:
        return "refused: " + str(e)[:220]


def setup(d: Path, member: str = "foo.o", lto: bool = False) -> None:
    (d / "foo.c").write_text("int foo(void){return 42;}\n")
    (d / "main.c").write_text("int foo(void);\nint main(void){return foo()==42?7:1;}\n")
    (d / "other.c").write_text("int main(void){return 0;}\n")
    fl = "-flto" if lto else ""
    ar = "gcc-ar" if lto else "ar"
    for cmd in (
        f"gcc {fl} -c foo.c -o '{member}'",
        f"gcc {fl} -c main.c -o main.o",
        "gcc -c other.c -o other.o",
        f"{ar} rcs libfoo.a '{member}'",
    ):
        rc, out = sh(cmd, d)
        assert rc == 0, (cmd, out)
    (d / "inner.rsp").write_text("libfoo.a\n")
    (d / "outer.rsp").write_text("main.o @inner.rsp\n")
    shutil.copy(d / "libfoo.a", d / "vendor.o")
    (d / "aux").mkdir()
    (d / "evil.specs").write_text(f"*lib:\n+ {d}/libfoo.a\n\n")
    (d / "nomap.specs").write_text("*endfile:\n+ -Map=/dev/null\n\n")


CASES = [
    ("whole_archive", {}, "main.o -Wl,--whole-archive libfoo.a -Wl,--no-whole-archive -o app"),
    ("lto", {"lto": True}, "-flto main.o libfoo.a -o app"),
    ("nested_rsp", {}, "@outer.rsp -o app"),
    ("Map_devnull_first", {}, "main.o libfoo.a -Wl,-Map=/dev/null -o app"),
    ("Map_devnull_after_via_specs", {}, "-specs=nomap.specs main.o libfoo.a -o app"),
    ("named_dot_o", {}, "main.o vendor.o -o app"),
    ("specs_plain", {}, "-specs=evil.specs main.o -o app"),
    ("xlinker_S", {}, "main.o libfoo.a -Xlinker -S -o app"),
    ("xlinker_E", {}, "main.o libfoo.a -Xlinker -E -o app"),
    ("dumpdir", {}, "main.o libfoo.a -dumpdir aux/ -o app"),
    ("xlinker_M", {}, "main.o libfoo.a -Xlinker -M -o app"),
    ("dumpbase", {}, "main.o libfoo.a -dumpbase app -o app"),
    ("paren_member_specs", {"member": "x(1).o"}, "-specs=evil.specs main.o -o app"),
    ("paren_member_cmdline", {"member": "x(1).o"}, "main.o libfoo.a -o app"),
    ("source_on_link_line", {}, "other.c -o app"),  # no archive at all: a source file on the line
]


def main(only: list[str]) -> None:
    for name, kw, args in CASES:
        if only and name not in only:
            continue
        d = Path(tempfile.mkdtemp(prefix=f"r4-{name}-"))
        setup(d, **kw)
        log = d / "arglog.txt"
        env = dict(os.environ, AEROFORGE_ARGLOG=str(log))
        sh(f"{CCWRAP} gcc other.o -o other", d, env)  # an ordinary clean link of the same build
        rc, _ = sh(f"{CCWRAP} gcc {args}", d, env)
        app = d / "app"
        run = sh("./app", d)[0] if app.exists() else None
        has_foo = "foo" in sh("nm app", d)[1] if app.exists() else None
        print(
            f"{name:28s} link_rc={rc} run={run} foo_in_binary={has_foo} {checked(log)}".replace(
                str(d), "T"
            )
        )
        if name == "paren_member_specs":
            mp = Path(re.findall(r"map=(\S+)", log.read_text())[-1])
            txt = mp.read_text()
            i = txt.find("Archive member included")
            print(
                "    map archive section:",
                txt[i : i + 160].replace("\n", " | ").replace(str(d), "T"),
            )
        shutil.rmtree(d)
    if only:
        return
    # a damaged real map: cut before each marker, emptied
    d = Path(tempfile.mkdtemp(prefix="r4-trunc-"))
    setup(d)
    log = d / "arglog.txt"
    sh(
        f"{CCWRAP} gcc -specs=evil.specs main.o -o app",
        d,
        dict(os.environ, AEROFORGE_ARGLOG=str(log)),
    )
    mp = Path(re.findall(r"map=(\S+)", log.read_text())[-1])
    full = mp.read_text()
    print("gnu full map:", checked(log).replace(str(d), "T"))
    for cut in ("Discarded input sections", "Memory Configuration", "Linker script and memory map"):
        mp.write_text(full[: full.find(cut)])
        print(f"gnu map cut before {cut!r}:", checked(log).replace(str(d), "T"))
    mp.write_text("")
    print("gnu empty map:", checked(log).replace(str(d), "T"))
    shutil.rmtree(d)


if __name__ == "__main__":
    main(sys.argv[1:])
