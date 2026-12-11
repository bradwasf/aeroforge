#!/usr/bin/env python3
"""Mutation check of the round-2 fixes (R2-*) and the strengthened round-1 guards.

Same method as ``verify_components_r2_mutations.py`` (whose runner this reuses): each fix is
reverted in the working tree by exact text substitutions, its guard tests run, the file is
restored with ``git checkout``. A guard is real if a test fails with the fix reverted.

Usage: ``uv run python validation/scripts/components_r2_fix_mutations.py --out FILE`` on a
clean tree (the implementation files must be committed). Never run it during the gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_components_r2_mutations as base

BS, AR, MGR, KS = base.BS, base.AR, base.MGR, base.KS
LF = "python/aeroforge/components/lockfile.py"
SV = "python/aeroforge/components/service_api.py"
LC = "scripts/components/linkcheck.py"
T = "tests/"
RB, RL, RS, RT, RV = (f"{T}verify_components_r2_{x}.py" for x in ("binscan", "licence", "store", "trust", "service"))
OWN_B, OWN_L, OWN_F = (f"{T}test_components_{x}.py" for x in ("binscan_r2", "licence_r2", "r2_fixes"))
VB = f"{T}verify_components_binscan.py"

base.MUTATIONS[:] = [
    ("R2-B1", BS, [("            if len(out) >= _MAX_VERSION_ENTRIES:", "            if False:")],
     [f"{RB}::test_verneed_product_is_bounded", f"{OWN_B}::test_verneed_total_entry_cap_is_exact"]),
    ("R2-B2", BS, [("            for env in b.dyld_env:", "            for env in []:")],
     [f"{RB}::test_dyld_environment_command_is_reported", f"{OWN_B}::test_dyld_environment_rules"]),
    ("R2-B3", BS, [("        if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER, DT_AUDIT, DT_DEPAUDIT):",
                    "        if tag in (1, 14, 15, 29, DT_AUDIT, DT_DEPAUDIT):"),
                   ("            if tag in (1, DT_AUXILIARY, DT_FILTER):", "            if tag == 1:")],
     [f"{RB}::test_elf_filtee_is_checked_like_a_needed_entry"]),
    ("R2-B4", BS, [('''exe_dirs = sorted({posixpath.dirname(b.path) or "." for b in bins if b.executable})''',
                    '''exe_dirs = sorted({posixpath.dirname(b.path) or "." for b in bins if b.executable}) or ["."]''')],
     [f"{RB}::test_executable_path_without_an_executable_is_reported"]),
    ("R2-P1", BS, [('''                    if "/" in n or any(x in ("", ".", "..") for x in parts[1:]) or \\''',
                    '''                    if False and \\''')],
     [f"{RB}::test_pe_system32_path_with_dotdot_is_reported", f"{OWN_B}::test_pe_path_imports_are_canonical_system32_only"]),
    # round 3 replaced the text match by parsed SPDX ids (R3-L2); the coverage loop is the target
    ("R2-L1 (notices)", BS, [("        for miss in _uncovered(tree_, carried | prog_leaves):", "        for miss in []:")],
     [f"{OWN_L}::test_every_licence_in_the_expression_needs_a_notice_entry"]),
    # round 3 moved the link check to linkcheck.py and judges inputs by content (R3-L1)
    ("R2-L2 (-l)", LC, [("        if found is not None:\n            self.judge(written, found, depth)\n",
                         "        if found is not None:\n            pass\n")],
     [f"{RL}::test_static_archive_found_through_dash_l_is_refused_unless_declared", f"{OWN_L}::test_dash_l_resolves_like_the_linker"]),
    ("R2-L2 (-l:)", LC, [("        if found is not None:\n            self.judge(written, found, depth)\n",
                          "        if name.startswith(\":\"):\n            pass\n        elif found is not None:\n"
                          "            self.judge(written, found, depth)\n")],
     # the verifier's log has "-L." and no working directory, which fails closed on its own
     [f"{RL}::test_gnu_colon_archive_form_is_refused_unless_declared", f"{OWN_L}::test_gnu_colon_form"]),
    ("R2-S1", AR, [("        if self.size > MAX_META_BYTES:\n", "        if False:\n")],
     [f"{RS}::test_pax_size_override_cannot_hide_an_oversized_header_from_the_precheck"]),
    ("R2-S1 chain", AR, [("        if depth >= _MAX_META_CHAIN:", "        if False:")],
     [f"{OWN_F}::test_metadata_header_chain_is_bounded"]),
    ("R2-S2", AR, [("                if \"/\".join(parts[:i]) in seen_files:", "                if False:")],
     [f"{RS}::test_file_then_member_below_it_is_an_unsafe_archive_error"]),
    ("R2-S3", LF, [("        recs = manager.installed(cid)\n        if version:", "        recs = _pre\n        if version:"),
                   ("    lock_path = project_dir / LOCK_FILE\n    with manager.store.locked():",
                    "    lock_path = project_dir / LOCK_FILE\n    _pre = manager.installed(cid)\n    with manager.store.locked():")],
     [f"{RS}::test_lock_component_rechecks_the_record_under_the_lock"]),
    ("R2-S4 status", MGR, [("                state, current = self._confirm_record(r)\n",
                            "                state, current = \"same\", r\n")],
     [f"{RS}::test_verify_does_not_report_a_concurrently_removed_component_as_failed"]),
    ("R2-S4 OSError", MGR, [("        except (ComponentError, OSError) as e:\n            res.status = \"failed\"",
                             "        except ComponentError as e:\n            res.status = \"failed\"")],
     [f"{RS}::test_verify_does_not_raise_a_raw_oserror_when_a_tree_disappears"]),
    ("R2-T1", MGR, [("                    current = verify_transition(current, v, kraw, ksig)\n", "")],
     [f"{RT}::test_refresh_does_not_fetch_an_unbounded_transition_chain", f"{OWN_F}::test_refresh_stops_at_the_first_bad_link"]),
    ("R2-T1 span", KS, [("    if target_version - trusted.version > MAX_KEYSET_TRANSITIONS:", "    if False:")],
     [f"{OWN_F}::test_refresh_refuses_a_span_longer_than_the_bound_without_fetching"]),
    ("R2-F1", MGR, [("            if expect_plan is not None and plan_digest(steps) != expect_plan:", "            if False:")],
     [f"{RV}::test_install_executes_the_plan_the_prompt_displayed",
      f"{OWN_F}::test_republished_artifact_with_the_same_version_is_not_installed"]),
    ("VC-08a count", BS, [('if count > _MAX_ITEMS:\n        raise r.bad(f"implausible version-needs count {count}")', "pass")],
     [f"{VB}::test_each_verneed_loop_guard_decides_a_case"]),
    ("VC-08a aux count", BS, [('if cnt > _MAX_ITEMS:\n            raise r.bad(f"implausible version-needs aux count {cnt}")', "pass")],
     [f"{VB}::test_each_verneed_loop_guard_decides_a_case"]),
    ("VC-08a vn_next break", BS, [("        if nxt == 0:\n            break\n        off += nxt\n    return out\n\n\ndef _verdef",
                                   "        off += nxt\n    return out\n\n\ndef _verdef")],
     [f"{VB}::test_each_verneed_loop_guard_decides_a_case"]),
    ("VC-08a vna_next break", BS, [("            if anext == 0:\n                break\n            a += anext\n        if nxt == 0",
                                    "            a += anext\n        if nxt == 0")],
     [f"{VB}::test_each_verneed_loop_guard_decides_a_case"]),
]

if __name__ == "__main__":
    import subprocess

    # base.main() checks only the round-1 files; every file mutated here is restored with
    # ``git checkout``, so each must be committed first
    files = sorted({rel for _, rel, _, _ in base.MUTATIONS})
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=base.ROOT,
                           capture_output=True, text=True, check=True).stdout
    if dirty.strip():
        raise SystemExit(f"implementation files are modified; refusing:\n{dirty}")
    raise SystemExit(base.main())
