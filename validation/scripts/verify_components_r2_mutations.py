#!/usr/bin/env python3
"""Mutation check of the round-1 fixes (components round 2; validation/reports/components-verification.md).

For each fix, the fixed code is reverted *in the working tree* by one exact text substitution,
the guard tests named for that fix are run, and the file is restored with ``git checkout``. A
guard is real if at least one of its tests fails with the fix reverted. Writes a JSON summary.

Usage: ``uv run python validation/scripts/verify_components_r2_mutations.py --out FILE``.
Never run it while another process uses this worktree's sources (e.g. the gate).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MGR = "python/aeroforge/components/manager.py"
KS = "python/aeroforge/components/keysets.py"
BS = "scripts/components/binscan.py"
AR = "python/aeroforge/components/archive.py"
ST = "python/aeroforge/components/store.py"
BU = "python/aeroforge/components/bundle.py"
VT, VB, VL, VS = (
    f"tests/verify_components_{x}.py" for x in ("trust", "binscan", "licence", "store")
)
R2 = "tests/verify_components_r2_store.py"

# (id, file, [(old, new), ...], [tests])
MUTATIONS: list[tuple[str, str, list[tuple[str, str]], list[str]]] = [
    (
        "VC-01",
        KS,
        [
            ("if len({p.raw for p in parsed}) != len(parsed):", "if False:"),
            ("distinct = {by_id[kid] for kid in valid}", "distinct = set(valid)"),
        ],
        [f"{VT}::test_one_private_key_cannot_meet_a_two_key_threshold"],
    ),
    (
        "VC-02",
        MGR,
        [
            ("if stored and ks_version < trusted.version:", "if False:"),
            ("self.stale_sources[d.name] = str(e)\n                continue", "raise"),
        ],
        [f"{VT}::test_rotation_in_one_source_does_not_break_other_sources"],
    ),
    (
        "VC-03",
        BS,
        [
            (
                'if r.b[:4] in (b"\\xca\\xfe\\xba\\xbe", b"\\xca\\xfe\\xba\\xbf"):',
                'if r.b[:4] == b"\\xca\\xfe\\xba\\xbe":',
            )
        ],
        [f"{VB}::test_fat64_dylib_with_absolute_reference_is_reported"],
    ),
    (
        "VC-04",
        BS,
        [("        if want:\n", "        if False:\n")],
        [f"{VB}::test_binary_for_another_cpu_is_reported"],
    ),
    (
        "VC-05",
        BS,
        [
            (
                'return p.startswith("/") and posixpath.normpath(p) == p',
                'return True or p.startswith("/")',
            )
        ],
        [f"{VB}::test_dotdot_path_under_usr_lib_is_reported"],
    ),
    (
        "VC-06a PT_DYNAMIC",
        BS,
        [("dyn = [p for p in phs if p[0] == 2]", "dyn = []")],
        [f"{VB}::test_elf_without_section_headers_is_still_checked"],
    ),
    (
        "VC-06b PT_INTERP",
        BS,
        [("if b.interpreter is not None:", "if False:")],
        [f"{VB}::test_elf_nonstandard_interpreter_is_reported"],
    ),
    (
        "VC-07",
        BS,
        [
            (
                'if joined.startswith("../") or joined == ".." or joined.startswith("/"):\n        return False, False',
                'if joined.startswith("../") or joined == ".." or joined.startswith("/"):\n        return True, False',
            )
        ],
        [f"{VB}::test_run_path_escaping_the_payload_is_reported"],
    ),
    (
        "VC-08a loop guard",
        BS,
        [
            (
                'if off in seen:\n            raise r.bad("version-needs entries form a loop")',
                "pass",
            ),
            (
                'if count > _MAX_ITEMS:\n        raise r.bad(f"implausible version-needs count {count}")',
                "pass",
            ),
        ],
        [f"{VB}::test_malformed_verneed_does_not_hang", f"{VB}::test_each_verneed_loop_guard_decides_a_case"],
    ),
    (
        "VC-08a' all verneed loop guards",
        BS,
        [
            (
                'if off in seen:\n            raise r.bad("version-needs entries form a loop")',
                "pass",
            ),
            (
                'if count > _MAX_ITEMS:\n        raise r.bad(f"implausible version-needs count {count}")',
                "pass",
            ),
            (
                "        if nxt == 0:\n            break\n        off += nxt\n    return out\n\n\ndef _verdef",
                "        off += nxt\n    return out\n\n\ndef _verdef",
            ),
        ],
        [f"{VB}::test_malformed_verneed_does_not_hang", f"{VB}::test_each_verneed_loop_guard_decides_a_case"],
    ),
    (
        "VC-08b bounds",
        BS,
        [
            ("if not 0 <= off <= self.n - size:", "if off < -(1 << 70):"),
            (
                "except (struct.error, IndexError, OverflowError, UnicodeError, MemoryError) as e:",
                "except (UnicodeError,) as e:",
            ),
        ],
        [f"{VB}::test_huge_section_offset_is_a_reported_error_not_a_crash"],
    ),
    (
        "VC-09",
        MGR,
        [
            (
                "art = None if installed else self.preflight(m, src, from_upstream=from_upstream)",
                "art = None if installed else next(iter(m.payloads()))",
            )
        ],
        [
            f"{VL}::test_refused_dependant_installs_no_dependency",
            f"{VL}::test_platform_refusal_downloads_nothing_even_with_dependencies",
        ],
    ),
    (
        "VC-10",
        BU,
        [
            (
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n",
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n        return None\n",
            )
        ],
        [f"{VL}::test_bundle_import_refuses_component_without_its_dependency"],
    ),
    (
        "VC-10 weak-guard probe",
        BU,
        [
            (
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n",
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n        return None\n",
            )
        ],
        [f"{VL}::test_bundle_import_skips_dependant_of_blocked_dependency"],
    ),
    (
        "VC-11a display",
        MGR,
        [('            display(m.label, m.licence["terms"])\n', "            pass\n")],
        [f"{VL}::test_cli_shows_the_terms_it_records_as_accepted"],
    ),
    (
        "VC-11b per component",
        MGR,
        [("            return accept.get(m.id) == tsha", "            return bool(accept)")],
        [f"{VL}::test_dependency_terms_need_their_own_acceptance"],
    ),
    (
        "VC-12",
        ST,
        [('if (txn / ".live").exists():', "if False:")],
        [f"{VS}::test_recovery_by_another_process_does_not_break_a_running_verify"],
    ),
    (
        "VC-13",
        AR,
        [('folded = unicodedata.normalize("NFC", rel).casefold()', "folded = rel.casefold()")],
        [f"{VS}::test_unicode_normalisation_collision_is_refused"],
    ),
    (
        "VC-13 (round-2 test)",
        AR,
        [('folded = unicodedata.normalize("NFC", rel).casefold()', "folded = rel.casefold()")],
        [f"{R2}::test_normalisation_and_case_collisions_are_refused"],
    ),
    (
        "VC-10 (round-2 test)",
        BU,
        [
            (
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n",
                "    def dep_ok(dep: dict[str, str]) -> str | None:\n        return None\n",
            )
        ],
        [
            "tests/verify_components_r2_licence.py::test_bundle_import_never_installs_a_dependant_without_its_closure"
        ],
    ),
    (
        "VC-15",
        AR,
        # round-2 fix R2-S1 moved the guard into _BoundedTarInfo (tarfile is the single source)
        [("        if self.size > MAX_META_BYTES:\n", "        if False:\n")],
        [f"{R2}::test_oversized_pax_header_is_refused_before_tarfile_reads_it"],
    ),
    (
        "VC-16",
        MGR,
        [
            (
                "        removed = []\n        with self.store.locked():\n",
                "        removed = []\n        _pre = self.installed(cid)\n        with self.store.locked():\n",
            ),
            (
                '            recs = self.installed(cid)\n            if not recs:\n                raise NotFoundError(f"{cid} is not installed")',
                '            recs = _pre\n            if not recs:\n                raise NotFoundError(f"{cid} is not installed")',
            ),
        ],
        [f"{VS}::test_remove_rechecks_the_record_under_the_lock"],
    ),
]


def run_tests(tests: list[str]) -> tuple[bool, str]:
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--runxfail", *tests],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    tail = "\n".join(p.stdout.strip().splitlines()[-3:])
    return p.returncode == 0, tail


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", MGR, KS, BS, AR, ST, BU],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    if dirty.strip():
        raise SystemExit(f"implementation files are modified; refusing:\n{dirty}")
    results = []
    for mid, rel, subs, tests in MUTATIONS:
        f = ROOT / rel
        orig = f.read_text()
        text = orig
        for old, new in subs:
            if text.count(old) != 1:
                raise SystemExit(f"{mid}: pattern not found exactly once in {rel}: {old[:60]!r}")
            text = text.replace(old, new)
        baseline_ok, _ = run_tests(tests)
        try:
            f.write_text(text)
            mutated_ok, tail = run_tests(tests)
        finally:
            subprocess.run(["git", "checkout", "--", rel], cwd=ROOT, check=True)
        assert f.read_text() == orig
        verdict = (
            "real guard"
            if baseline_ok and not mutated_ok
            else "WEAK GUARD (passes with the fix reverted)"
            if mutated_ok
            else "baseline fails"
        )
        results.append(
            {
                "id": mid,
                "file": rel,
                "tests": tests,
                "baseline_pass": baseline_ok,
                "pass_with_fix_reverted": mutated_ok,
                "verdict": verdict,
                "tail": tail,
            }
        )
        print(f"{mid:24s} {verdict}")
    args.out.write_text(json.dumps(results, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
