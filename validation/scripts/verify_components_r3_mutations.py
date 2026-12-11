"""Round-3 verification: independent mutation check of the round-2 fixes.

For each fix, the source text is reverted (or the check disabled) in the working tree, the guard
tests named here are run (they must FAIL), and the file is restored byte for byte; the same
guards are also run on the unmutated tree (they must PASS). A guard that passes with its fix
reverted is "weak". Writes JSON to the path given (default: stdout only).

Run only when nothing else reads these sources (not during a gate or a build).
Usage: uv run python validation/scripts/verify_components_r3_mutations.py [OUT.json]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = "scripts/components/binscan.py"
BUILD = "scripts/components/build_solver.py"
ARCH = "python/aeroforge/components/archive.py"
MGR = "python/aeroforge/components/manager.py"
LOCK = "python/aeroforge/components/lockfile.py"

# (id, file, old, new, pytest node selections)
MUTATIONS = [
    ("R2-B2 LC_DYLD_ENVIRONMENT parsed", BIN, "        elif cmd == LC_DYLD_ENVIRONMENT:\n",
     "        elif cmd == -1:\n",
     ["tests/verify_components_r2_binscan.py::test_dyld_environment_command_is_reported",
      "tests/verify_components_r3_binscan.py::test_dyld_environment_outside_or_unsupported_is_reported"]),
    ("R2-B3 filtees read", BIN, "        if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER):\n",
     "        if tag in (1, 14, 15, 29):\n",
     ["tests/verify_components_r2_binscan.py::test_elf_filtee_is_checked_like_a_needed_entry",
      "tests/verify_components_r3_binscan.py::test_filtee_forms_are_reported"]),
    ("R2-B1 verneed total cap", BIN, "            if len(out) >= _MAX_VERSION_ENTRIES:",
     "            if False:",
     ["tests/verify_components_r2_binscan.py::test_verneed_product_is_bounded",
      "tests/verify_components_r3_binscan.py::test_verneed_cap_is_on_the_total"]),
    ("R2-B4 no executable -> no @executable_path base", BIN,
     "    exe_dirs = sorted({posixpath.dirname(b.path) or \".\" for b in bins if b.executable})\n",
     "    exe_dirs = sorted({posixpath.dirname(b.path) or \".\" for b in bins if b.executable}) or [\".\"]\n",
     ["tests/verify_components_r2_binscan.py::test_executable_path_without_an_executable_is_reported",
      "tests/verify_components_r3_binscan.py::test_dyld_environment_executable_path_in_a_library_only_payload_is_reported"]),
    ("R2-P1 canonical PE paths", BIN,
     "                    if \"/\" in n or any(x in (\"\", \".\", \"..\") for x in parts[1:]) or \\\n",
     "                    if False and \\\n",
     ["tests/verify_components_r2_binscan.py::test_pe_system32_path_with_dotdot_is_reported",
      "tests/verify_components_r3_binscan.py::test_pe_path_import_forms"]),
    ("R2-L1 expression coverage", BIN, "    for lic in terms[1:]:\n", "    for lic in []:\n",
     ["tests/test_components_licence_r2.py::test_every_licence_in_the_expression_needs_a_notice_entry",
      "tests/verify_components_r3_licence.py::test_coverage_rule_requires_an_entry_for_a_third_party_licence"]),
    ("R2-L2 -l resolution", BUILD, "            elif x.startswith(\"-l\") and len(x) > 2:\n",
     "            elif False:\n",
     ["tests/verify_components_r2_licence.py::test_static_archive_found_through_dash_l_is_refused_unless_declared",
      "tests/verify_components_r3_licence.py::test_control_dash_l_archive_is_refused"]),
    ("R2-S1 bounded tar metadata size", ARCH, "        if self.size > MAX_META_BYTES:\n",
     "        if False:\n",
     ["tests/verify_components_r2_store.py::test_pax_size_override_cannot_hide_an_oversized_header_from_the_precheck",
      "tests/verify_components_r3_store.py::test_metadata_header_one_byte_over_is_refused"]),
    ("R2-S1 bounded tar metadata chain", ARCH, "        if depth >= _MAX_META_CHAIN:\n",
     "        if False:\n",
     ["tests/verify_components_r3_store.py::test_a_chain_of_nine_mixed_metadata_headers_is_refused"]),
    ("R2-S4 non-ok verify result confirmed under the lock", MGR,
     "            if res.status != \"ok\" and not self._record_unchanged(r):\n",
     "            if False:\n",
     ["tests/verify_components_r2_store.py::test_verify_does_not_report_a_concurrently_removed_component_as_failed"]),
    ("R2-T1 verify each link before the next fetch", MGR,
     "                    current = verify_transition(current, v, kraw, ksig)\n",
     "                    pass\n",
     ["tests/verify_components_r2_trust.py::test_refresh_does_not_fetch_an_unbounded_transition_chain",
      "tests/verify_components_r3_trust_service.py::test_garbage_after_valid_links_costs_one_request_pair"]),
    ("R2-F1 plan digest enforced", MGR,
     "            if expect_plan is not None and plan_digest(steps) != expect_plan:\n",
     "            if False:\n",
     ["tests/verify_components_r2_service.py::test_install_executes_the_plan_the_prompt_displayed",
      "tests/verify_components_r3_trust_service.py::test_a_changed_dependency_version_is_a_conflict"]),
    ("R2-S3 lock_component record chosen under the lock (faithful revert: read before the lock)", LOCK,
     "    lock_path = project_dir / LOCK_FILE\n    with manager.store.locked():\n"
     "        # The record is chosen under the store lock (R2-S3): a remove by another process between\n"
     "        # a check outside the lock and this write would leave a pin on a removed version.\n"
     "        recs = manager.installed(cid)\n        if version:\n"
     "            ver, _, rev = version.partition(\"+\")\n"
     "            recs = [r for r in recs if r[\"version\"] == ver and (not rev or str(r[\"revision\"]) == rev)]\n"
     "        if not recs:\n"
     "            raise NotFoundError(f\"{cid} {version or ''} is not installed; install it first\".strip())\n"
     "        rec = recs[-1]\n",
     "    recs = manager.installed(cid)\n    if version:\n"
     "        ver, _, rev = version.partition(\"+\")\n"
     "        recs = [r for r in recs if r[\"version\"] == ver and (not rev or str(r[\"revision\"]) == rev)]\n"
     "    if not recs:\n"
     "        raise NotFoundError(f\"{cid} {version or ''} is not installed; install it first\".strip())\n"
     "    rec = recs[-1]\n    lock_path = project_dir / LOCK_FILE\n    with manager.store.locked():\n",
     ["tests/verify_components_r2_store.py::test_lock_component_rechecks_the_record_under_the_lock",
      "tests/verify_components_r3_store.py::test_concurrent_processes_raise_no_raw_errors_and_report_no_false_failures"]),
]


def _pytest(nodes: list[str]) -> tuple[int, str]:
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *nodes],
                       cwd=ROOT, capture_output=True, text=True, timeout=1200)
    return p.returncode, (p.stdout.strip().splitlines() or [""])[-1]


def main() -> int:
    out = []
    only = os.environ.get("R3_MUTATION_ONLY")
    for mid, rel, old, new, nodes in MUTATIONS:
        if only and only not in mid:
            continue
        f = ROOT / rel
        orig = f.read_bytes()
        text = orig.decode()
        assert text.count(old) == 1, f"{mid}: anchor occurs {text.count(old)} times"
        t = time.time()
        try:
            f.write_text(text.replace(old, new))
            rc_mut, tail_mut = _pytest(nodes)
        finally:
            f.write_bytes(orig)
        rc_ok, tail_ok = _pytest(nodes)
        rec = {"fix": mid, "file": rel, "guards": nodes, "mutated_exit": rc_mut, "mutated": tail_mut,
               "control_exit": rc_ok, "control": tail_ok,
               "verdict": "real guard" if rc_mut != 0 and rc_ok == 0 else
                          ("weak guard" if rc_ok == 0 else "control failed"),
               "seconds": round(time.time() - t, 1)}
        out.append(rec)
        print(json.dumps(rec))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, indent=1) + "\n")
    subprocess.run(["git", "diff", "--exit-code", "--stat", "--", BIN, BUILD, ARCH, MGR, LOCK], cwd=ROOT, check=True)
    return 0 if all(r["verdict"] == "real guard" for r in out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
