"""Platform minimums are the maximum of the measured floors, stated once
(``desktop/platform-minimums.json``) and equal everywhere they are stated; nothing built may need
more. The measurement itself (``desktop/scripts/os_floor.py``) is tested on synthetic binaries."""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DESKTOP = REPO / "desktop"
sys.path.insert(0, str(DESKTOP / "scripts"))
import os_floor  # noqa: E402

M = json.loads((DESKTOP / "platform-minimums.json").read_text())
#: glibc of the Ubuntu LTS releases a Linux release runner can be (GitHub-hosted runners)
UBUNTU_GLIBC = {"22.04": "2.35", "24.04": "2.39"}


# ------------------------------------------------------------------------ synthetic binaries
def macho(minos: str, *, old_style: bool = False) -> bytes:
    a, b = (int(x) for x in minos.split("."))
    v = (a << 16) | (b << 8)
    if old_style:
        lc = struct.pack("<IIII", os_floor.LC_VERSION_MIN_MACOSX, 16, v, v)
    else:
        lc = struct.pack("<IIIIII", os_floor.LC_BUILD_VERSION, 24, 1, v, v, 0)
    hdr = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(lc), 0, 0)
    return hdr + lc


def fat(*slices: bytes) -> bytes:
    head = struct.pack(">II", 0xCAFEBABE, len(slices))
    off = 4096
    arch, body = b"", b""
    for s in slices:
        arch += struct.pack(">IIIII", 0x0100000C, 0, off + len(body), len(s), 12)
        body += s
    return (head + arch).ljust(off, b"\0") + body


def ar(members: dict[str, bytes]) -> bytes:
    out = b"!<arch>\n"
    for name, data in members.items():
        n = name.encode()
        body = n + data
        out += f"#1/{len(n):<13}{0:<12}{0:<6}{0:<6}{644:<8}{len(body):<10}`\n".encode() + body
        if len(body) % 2:
            out += b"\n"
    return out


def elf_with_needs(needs: dict[str, list[str]]) -> bytes:
    """A minimal ELF64 with a .gnu.version_r section (file -> version names)."""
    strtab = b"\0"
    offs: dict[str, int] = {}
    for f, names in needs.items():
        for x in [f, *names]:
            if x not in offs:
                offs[x] = len(strtab)
                strtab += x.encode() + b"\0"
    vern = b""
    files = list(needs.items())
    for i, (f, names) in enumerate(files):
        aux = b""
        for j, n in enumerate(names):
            aux += struct.pack("<IHHII", 0, 0, 2 + j, offs[n], 16 if j < len(names) - 1 else 0)
        size = 16 + len(aux)
        vern += struct.pack("<HHIII", 1, len(names), offs[f], 16, size if i < len(files) - 1 else 0) + aux
    data_off = 64
    vern_off, str_off = data_off, data_off + len(vern)
    sh_off = str_off + len(strtab)
    sh_off += (-sh_off) % 8
    def sh(stype, off, size, link, info):
        return struct.pack("<IIQQQQIIQQ", 0, stype, 0, 0, off, size, link, info, 1, 0)
    shdrs = sh(0, 0, 0, 0, 0) + sh(os_floor.SHT_GNU_VERNEED, vern_off, len(vern), 2, len(files)) + sh(3, str_off, len(strtab), 0, 0)
    ident = b"\x7fELF" + bytes([2, 1, 1]) + b"\0" * 9
    hdr = ident + struct.pack("<HHIQQQIHHHHHH", 3, 0xB7, 1, 0, 0, sh_off, 0, 64, 0, 0, 64, 3, 2)
    body = (hdr + vern + strtab).ljust(sh_off, b"\0") + shdrs
    return body


def pe(os_ver: tuple[int, int], sub: tuple[int, int]) -> bytes:
    b = bytearray(0x200)
    b[:2] = b"MZ"
    struct.pack_into("<I", b, 0x3C, 0x80)
    b[0x80:0x84] = b"PE\0\0"
    opt = 0x80 + 24
    struct.pack_into("<HH", b, opt + 40, *os_ver)
    struct.pack_into("<HH", b, opt + 48, *sub)
    return bytes(b)


def test_macho_thin_fat_and_old_style():
    assert os_floor.macho_floors(macho("26.0")) == [("26.0", "LC_BUILD_VERSION")]
    assert os_floor.macho_floors(macho("10.13", old_style=True)) == [("10.13", "LC_VERSION_MIN_MACOSX")]
    assert sorted(v for v, _ in os_floor.macho_floors(fat(macho("11.0"), macho("26.0")))) == ["11.0", "26.0"]
    assert os_floor.macho_floors(b"\xca\xfe\xba\xbe\x00\x00\x00\x34" + b"\0" * 64) == []  # a Java class


def test_static_archive_members_are_measured(tmp_path):
    """A statically linked runtime's objects set the real floor (Homebrew GCC: 26.0)."""
    a = tmp_path / "libgfortran.a"
    a.write_bytes(ar({"bounds.o": macho("26.0"), "old.o": macho("11.0"), "notes.txt": b"hello"}))
    got = {(f.version, f.file.split("(")[-1]) for f in os_floor.measure_file(a)}
    assert got == {("26.0", "bounds.o)"), ("11.0", "old.o)")}


def test_elf_glibc_and_libstdcxx_needs():
    data = elf_with_needs({"libc.so.6": ["GLIBC_2.17", "GLIBC_2.38"], "libstdc++.so.6": ["GLIBCXX_3.4.30", "CXXABI_1.3.13"]})
    assert os_floor.elf_version_needs(data) == ["GLIBC_2.17", "GLIBC_2.38", "GLIBCXX_3.4.30", "CXXABI_1.3.13"]
    s = os_floor.summary(os_floor.measure_bytes(data, "x"))
    assert s["glibc"]["floor"] == "2.38" and s["glibcxx"]["floor"] == "3.4.30"


def test_pe_fields_and_wheel_tags():
    assert os_floor.pe_versions(pe((6, 0), (10, 0))) == [("6.0", "MajorOperatingSystemVersion"),
                                                       ("10.0", "MajorSubsystemVersion")]
    t = os_floor.wheel_tag_floors
    assert t("cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64") == [("glibc", "2.27"), ("glibc", "2.28")]
    assert t("cp313-cp313-manylinux2014_aarch64") == [("glibc", "2.17")]
    assert t("cp312-abi3-macosx_11_0_arm64") == [("macos", "11.0")]
    assert t("py3-none-any") == [] and t("cp313-cp313-win_amd64") == []


def test_limits_compare_numerically_and_the_cli_fails_closed(tmp_path):
    (tmp_path / "a").write_bytes(macho("26.1"))
    (tmp_path / "b").write_bytes(elf_with_needs({"libc.so.6": ["GLIBC_2.9"]}))
    assert os_floor.main([str(tmp_path), "--max-macos", "26.0"]) == 1
    assert os_floor.main([str(tmp_path), "--max-macos", "26.1", "--max-glibc", "2.10"]) == 0  # 2.9 < 2.10
    lim = tmp_path / "m.json"
    lim.write_text(json.dumps({"macos": "26.0", "glibc": "2.38"}))
    assert os_floor.main([str(tmp_path), "--minimums", str(lim)]) == 1


@pytest.mark.skipif(shutil.which("otool") is None, reason="needs otool (macOS)")
def test_agrees_with_otool_on_a_real_binary():
    exe = Path(sys.executable).resolve()
    out = subprocess.run(["otool", "-l", str(exe)], capture_output=True, text=True).stdout
    expect = sorted(set(re.findall(r"minos (\S+)", out)))
    got = sorted({v for v, _ in os_floor.macho_floors(exe.read_bytes())})
    assert got == expect and got


# --------------------------------------------------------------- one value, stated everywhere
MAJOR = M["macos"].split(".")[0]
WIN = M["windows"].split(".")[0]
#: Every place a document states a minimum (DV-22), parsed exactly: (file, pattern, count, the
#: values its groups must equal). Text is compared with whitespace collapsed, so a statement may
#: wrap. A changed, removed or duplicated statement fails, and so does any value that differs.
STATEMENTS: list[tuple[str, str, int, tuple[str, ...]]] = [
    ("docs/release/notes/0.1.0.md", r"- \*\*macOS (\S+) or later\*\* \(Apple silicon; or Intel, on "
     r"the Intel Macs that run macOS (\d+):", 1, (M["macos"], MAJOR)),
    ("docs/release/notes/0.1.0.md", r"- \*\*Windows (\d+) or later\*\* \(", 1, (WIN,)),
    ("docs/release/notes/0.1.0.md", r"- \*\*Linux with glibc (\S+) or later\*\* \(", 1, (M["glibc"],)),
    ("docs/release/notes/0.1.0.md", r"the solvers' GCC runtime, built for macOS (\S+), and the "
     r"solver payloads' glibc (\S+)\)\.", 1, (M["macos"], M["glibc"])),
    ("docs/design/desktop-updater.md", r"On macOS they target the app's minimum, macOS (\S+):", 1,
     (M["macos"],)),
    ("docs/design/desktop-updater.md", r"\| \*\*Minimum \(maximum of the above\)\*\* \| \*\*macOS "
     r"(\S+)\*\* \| \*\*glibc (\S+)\*\* \| \*\*Windows (\d+)\*\* \|", 1, (M["macos"], M["glibc"], WIN)),
    ("docs/design/desktop-updater.md", r"macOS before (\S+) is unsupported, and on Intel only the "
     r"four Intel Macs that run macOS (\d+) qualify", 1, (M["macos"], MAJOR)),
    ("docs/design/desktop-updater.md", r"Linux needs glibc (\S+) or later \(", 1, (M["glibc"],)),
    ("docs/design/desktop-updater.md", r"\| `aarch64-apple-darwin` \| natively, on an Apple-silicon Mac "
     r"\(its Homebrew GCC targets the stated minimum, macOS (\S+)\) \|", 1, (M["macos"],)),
    ("docs/design/desktop-updater.md", r"\| `x86_64-apple-darwin` \| an Intel Mac \(not built by the "
     r"pipeline yet\)\. macOS (\d+) is the last macOS for Intel Macs, .*? so with the (\S+) minimum", 1,
     (MAJOR, M["macos"])),
    ("docs/design/desktop-updater.md", r"not newer than the glibc (\S+) floor", 1, (M["glibc"],)),
    ("docs/design/desktop-updater.md", r"runs it on macOS (\d+) and in the Windows VM", 1, (MAJOR,)),
    ("docs/release/process.md", r"\| `macos-arm64` \| natively, on an Apple-silicon Mac \| macOS (\S+) \|", 1,
     (M["macos"],)),
    ("docs/release/process.md", r"\| `linux-arm64` \| [^|]* \| glibc (\S+) \|", 1, (M["glibc"],)),
    ("docs/release/process.md", r"\| `windows-x64` \| [^|]* \| Windows (\d+) \|", 1, (WIN,)),
    ("docs/release/process.md", r"the lifecycle test on macOS (\d+) and in the Windows VM", 1, (MAJOR,)),
    ("docs/release/testing.md", r"on fresh builds with the stated minimum \(macOS (\S+)\)", 1,
     (M["macos"],)),
    ("docs/release/code-signing.md", r"On the supported macOS \((\S+) or later, the stated minimum\)", 1,
     (M["macos"],)),
]
#: documents swept for any statement of a minimum, so a new one cannot drift unparsed
SWEPT = ["README.md", "docs/release", "docs/install", "docs/modules/desktop.md",
         "docs/design/desktop-updater.md"]
#: macOS marketing names (a minimum stated by name, DV-30)
MACOS_NAMES = {"big sur": "11", "monterey": "12", "ventura": "13", "sonoma": "14",
               "sequoia": "15", "tahoe": "26"}
#: "this or a later version", after the version (DV-30): "+", "or/and later/newer/above/higher"
_LATER = r"(?:\+|\s+(?:or|and)\s+(?:later|newer|above|higher|up))"
#: ... or before the OS name: "at least", "requires", "minimum", ">=", "≥" (not "needs": the
#: docs say what a measured binary needs, e.g. "the deb needs glibc 2.34")
_ATLEAST = r"(?:at\s+least|requires?|required|minimum(?:\s+(?:is|of))?:?|>=|≥)\s+"
_VER = r"\**(\d+(?:\.\d+)*)\**"  # any number of components (DV-29), bold allowed
_OS = r"(macOS|glibc|Windows|Ubuntu)"


def _minimum_ok(os_name: str, v: str) -> bool:
    """Whether ``v``, stated as the minimum of ``os_name`` (any case), equals the minimums."""
    o = os_name.lower()
    if o == "macos":
        return v in (M["macos"], MAJOR) or MACOS_NAMES.get(v.lower()) == MAJOR
    if o == "glibc":
        return v == M["glibc"]
    if o == "windows":
        return v == WIN
    # Ubuntu: a stated Ubuntu minimum must have at least the glibc minimum
    return v in UBUNTU_GLIBC and os_floor.vkey(UBUNTU_GLIBC[v]) >= os_floor.vkey(M["glibc"])


#: (pattern, check): each match of a pattern (case-insensitive) is a stated minimum; ``check``
#: gets the match and says whether it equals the minimums
SWEEP = [
    (_OS + r"\s+" + _VER + r"(?:/\d+)?" + _LATER, lambda m: _minimum_ok(m[1], m[2])),
    (_ATLEAST + r"(?:the\s+)?" + _OS + r"\s*" + _VER, lambda m: _minimum_ok(m[1], m[2])),
    (_OS + r"\s*(?:>=|≥)\s*" + _VER, lambda m: _minimum_ok(m[1], m[2])),
    (r"(macOS)\s+(" + "|".join(MACOS_NAMES) + r")" + _LATER, lambda m: _minimum_ok(m[1], m[2])),
    (r"\((\d+(?:\.\d+)*) or later, the stated minimum\)", lambda m: m[1] == M["macos"]),
    (r"\bmacos-(\d+)\b", lambda m: m[1] == MAJOR),
    (r"stated minimum \(macOS (\S+)\)", lambda m: m[1] == M["macos"]),
]


def _flat(text: str) -> str:
    return " ".join(text.split())


def _docs(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in SWEPT:
        p = root / rel
        for f in sorted(p.rglob("*.md")) if p.is_dir() else [p] if p.is_file() else []:
            out[f.relative_to(root).as_posix()] = f.read_text()
    return out


def stated_minimum_errors(docs: dict[str, str]) -> list[str]:
    errors = []
    for rel, pat, count, want in STATEMENTS:
        found = [m.groups() for m in re.finditer(pat, _flat(docs.get(rel, "")))]
        if len(found) != count:
            errors.append(f"{rel}: {count} statement(s) /{pat}/ expected, {len(found)} found")
        errors += [f"{rel}: /{pat}/ states {g}, the minimums are {want}" for g in found if g != want]
    for rel, text in docs.items():
        for pat, ok in SWEEP:
            errors += [f"{rel}: {m.group(0)!r} differs from the minimums {M}"
                       for m in re.finditer(r"(?i)(?<![\w-])" + pat, _flat(text)) if not ok(m)]
    return errors


def test_the_stated_minimums_are_equal_everywhere():
    conf = json.loads((DESKTOP / "src-tauri" / "tauri.conf.json").read_text())
    assert conf["bundle"]["macOS"]["minimumSystemVersion"] == M["macos"]
    import build_solvers
    assert (build_solvers.MIN_MACOS, build_solvers.MAX_GLIBC) == (M["macos"], M["glibc"])
    docs = _docs(REPO)
    assert set(r for r, *_ in STATEMENTS) <= docs.keys()
    assert stated_minimum_errors(docs) == []


def test_any_single_drift_of_a_stated_minimum_is_caught():
    """Mutation check of the check above: every value of every parsed statement, changed alone
    (to a lower and to a higher version), must be reported, and so must a dropped statement."""
    docs = _docs(REPO)
    tried = 0
    for rel, pat, _count, _want in STATEMENTS:
        flat = _flat(docs[rel])
        m = re.search(pat, flat)
        for g in range(1, m.re.groups + 1):
            old = m.group(g)
            for new in (old.replace(old.split(".")[0], str(int(old.split(".")[0]) - 1), 1),
                        old.replace(old.split(".")[0], str(int(old.split(".")[0]) + 1), 1)):
                drifted = {**docs, rel: flat[:m.start(g)] + new + flat[m.end(g):]}
                assert stated_minimum_errors(drifted), (rel, pat, old, new)
                tried += 1
        assert stated_minimum_errors({**docs, rel: flat[:m.start()] + flat[m.end():]}), (rel, pat)
    assert tried >= 2 * 24
    # an unparsed new statement in a swept document is caught by the sweep
    for extra in ("Requires macOS 15.0 or later.", "glibc 2.35 or later", "runs on `macos-15`",
                  "Windows 7 or later"):
        assert stated_minimum_errors({**docs, "docs/release/new.md": extra}), extra


#: ``FROM`` lines of the Linux build image, with or without flags (``--platform=…``) and a stage name
_FROM = re.compile(r"^FROM\s+(?:--\S+\s+)*(\S+?)(?::([\w.-]+))?(?:\s+AS\s+\S+)?\s*$", re.M | re.I)


def test_linux_build_image_matches_the_minimums():
    """The local pipeline (scripts/release.sh, the only release path) builds Linux in the image
    of desktop/docker/Dockerfile. Its Ubuntu must never be newer than the glibc floor (a newer
    build host can raise what the build needs) and must be the closest maintained one to it (no
    image with exactly glibc 2.38 is maintained); release.sh's default image tag names it."""
    dockerfile = (DESKTOP / "docker" / "Dockerfile").read_text()
    froms = _FROM.findall(dockerfile)
    assert froms and len(froms) == len(re.findall(r"^FROM\b", dockerfile, re.M | re.I)), froms
    assert all(img == "ubuntu" and v in UBUNTU_GLIBC for img, v in froms), froms
    floor = os_floor.vkey(M["glibc"])
    for _img, v in froms:
        assert os_floor.vkey(UBUNTU_GLIBC[v]) <= floor, v
        closer = [u for u, g in UBUNTU_GLIBC.items()
                  if os_floor.vkey(UBUNTU_GLIBC[v]) < os_floor.vkey(g) <= floor]
        assert not closer, (v, closer)
    release = (REPO / "scripts" / "release.sh").read_text()
    tags = re.findall(r'LINUX_IMAGE="\$\{AEROFORGE_RELEASE_LINUX_IMAGE:-[\w.-]+:([\w.-]+)\}"', release)
    assert tags == [froms[0][1]], tags


def test_equal_to_the_component_policy_when_present():
    """#38 owns packaging/components/platform-policy.json (the single source of truth). Once it
    is in this tree, the desktop minimums must equal its max_floor."""
    policy = REPO / "packaging" / "components" / "platform-policy.json"
    if not policy.is_file():
        return  # fallback when platform-policy.json is absent
    floor = json.loads(policy.read_text())["max_floor"]
    assert {k: floor[k] for k in ("macos", "glibc")} == {"macos": M["macos"], "glibc": M["glibc"]}


# ------------------------------------------------------------------------- built artifacts
BUILT = [DESKTOP / "runtime", DESKTOP / "runtime-lifecycle",
         DESKTOP / "src-tauri" / "target" / "release" / "bundle" / "macos" / "AeroForge.app"]


def test_nothing_built_needs_more_than_the_minimums():
    present = [p for p in BUILT if p.exists()]
    if not present:
        pytest.skip("no built runtime or app bundle in this checkout (scripts/release/build_target.sh "
                    "and lifecycle L14 measure fresh builds)")
    floors = os_floor.measure(present)
    over = os_floor.exceeding(floors, {k: M[k] for k in ("macos", "glibc", "windows")})
    assert not over, [(f.os, f.version, f.how, f.file) for f in over[:20]]


def test_app_launches_never_restore_windows_on_macos_only():
    """Every lifecycle and live-test launch goes through Env.start with launch_args(): after
    L13c's crash AppKit's "reopen windows?" alert would otherwise block the next launch."""
    import lifecycle_test as LT

    assert LT.launch_args("darwin") == ["-ApplePersistenceIgnoreState", "YES"]
    assert LT.launch_args("linux") == [] and LT.launch_args("win32") == []
    src = (DESKTOP / "scripts" / "lifecycle_test.py").read_text()
    assert src.count("subprocess.Popen([str(self.drv.exe())") == 1
    assert "subprocess.Popen([str(self.drv.exe()), *launch_args()]" in src
