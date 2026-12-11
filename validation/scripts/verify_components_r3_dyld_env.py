"""Round-3 verification (R2-B2 variants): which LC_DYLD_ENVIRONMENT values that binscan accepts
does dyld resolve *outside* the payload? For each value, build a payload (bin/app -> @rpath/
libfoo.dylib, LC_RPATH @loader_path/../lib, good libfoo returns 0) with
``-Wl,-dyld_env,<value>``, plant an "evil" libfoo (returns 99) where a cwd-relative reading of
the value would find it, run the app from that cwd, and scan the payload with binscan.
Usage: uv run python validation/scripts/verify_components_r3_dyld_env.py WORKDIR [OUT.json]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

GOOD = "int foo(void){return 0;}\n"
EVIL = "int foo(void){return 99;}\n"
MAIN = "int foo(void);\nint main(void){return foo();}\n"
MAC = {"os": "macos", "arch": "aarch64", "macos_min": "15.0"}
POLICY = {"format": "aeroforge-platform-policy/1", "max_floor": {"macos": "15.0", "glibc": "2.35"}}
# value -> directory (relative to the cwd) where a literal, cwd-relative reading finds libfoo
CASES = {
    "DYLD_LIBRARY_PATH=@loader_path/../lib": "lib",              # needs ./@loader_path to exist
    "DYLD_LIBRARY_PATH=@executable_path/../lib": "lib",
    "DYLD_LIBRARY_PATH=@loader_path": "@loader_path",
    "DYLD_LIBRARY_PATH=@loader_pathX": "@loader_pathX",
    "DYLD_LIBRARY_PATH=@executable_pathX": "@executable_pathX",
    "DYLD_FALLBACK_LIBRARY_PATH=@loader_path/../lib": "lib",
}


def cc(*a: str) -> None:
    subprocess.run(["cc", "-mmacosx-version-min=14.0", *a], check=True, capture_output=True)


def main() -> int:
    work = Path(sys.argv[1]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    src = work / "src"
    src.mkdir(exist_ok=True)
    for n, t in (("good.c", GOOD), ("evil.c", EVIL), ("main.c", MAIN)):
        (src / n).write_text(t)
    out = []
    for i, (value, plant) in enumerate(CASES.items()):
        case = work / f"case{i}"
        pay, cwd = case / "payload", case / "cwd"
        for d in (pay / "bin", pay / "lib", cwd / "@loader_path", cwd / "@executable_path", cwd / plant):
            d.mkdir(parents=True, exist_ok=True)
        cc("-dynamiclib", str(src / "good.c"), "-install_name", "@rpath/libfoo.dylib",
           "-o", str(pay / "lib" / "libfoo.dylib"))
        cc("-dynamiclib", str(src / "evil.c"), "-install_name", "@rpath/libfoo.dylib",
           "-o", str(cwd / plant / "libfoo.dylib"))
        cc(str(src / "main.c"), str(pay / "lib" / "libfoo.dylib"), "-Wl,-rpath,@loader_path/../lib",
           f"-Wl,-dyld_env,{value}", "-o", str(pay / "bin" / "app"))
        in_cwd = subprocess.run([str(pay / "bin" / "app")], cwd=cwd, capture_output=True, timeout=30)
        elsewhere = subprocess.run([str(pay / "bin" / "app")], cwd=case, capture_output=True, timeout=30)
        probs = [p for p in binscan.scan(pay, MAC, policy=POLICY).problems if "DYLD" in p]
        out.append({"value": value, "exit_in_planted_cwd": in_cwd.returncode,
                    "exit_elsewhere": elsewhere.returncode, "binscan_dyld_problems": probs})
        print(json.dumps(out[-1]))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
