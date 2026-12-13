#!/usr/bin/env python3
"""Mutation check of the round-3 fixes (R3-*, observations, GitHub Releases asset URLs).

Same method as ``verify_components_r2_mutations.py`` (whose runner this reuses): each fix is
reverted in the working tree by exact text substitutions, its guard tests run, the file is
restored with ``git checkout``. A guard is real if a test fails with the fix reverted.

The macOS links in the verifier's tests carry a linker map, which lists every archive the
linker loaded; with the map layer intact an argument-list mutation is masked there, so each
argument-list mutation is also guarded by ``test_argument_forms_without_a_map`` (logs with no
map) or by the GNU log-line tests.

Usage: ``uv run python validation/scripts/components_r3_fix_mutations.py --out FILE`` on a
clean tree (the implementation files must be committed). Never run it during the gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_components_r2_mutations as base

BS, AR, MGR = base.BS, base.AR, base.MGR
LC = "scripts/components/linkcheck.py"
SV = "python/aeroforge/components/service_api.py"
MI = "scripts/components/make_index.py"
CR = "scripts/components/check_release.py"
NF = "packaging/components/neuralfoil.json"
T = "tests/"
VB, VL, VS, VT = (f"{T}verify_components_r3_{x}.py" for x in ("binscan", "licence", "store", "trust_service"))
OWN = f"{T}test_components_r3_fixes.py"
OWN_L = f"{T}test_components_licence_r2.py"
NOMAP = f"{OWN}::test_argument_forms_without_a_map"


def _forms(*variants: str) -> list[str]:
    return [f"{NOMAP}[{v}-{lk}]" for v in variants for lk in ("ld64", "gnu")]


base.MUTATIONS[:] = [
    # R3-L1: the linker's own record of what it loaded
    ("R3-L1 map", LC, [("        for a in archives:\n", "        for a in []:\n")],
     [f"{OWN}::test_an_archive_only_the_map_shows_is_refused",
      f"{OWN}::test_ccwrap_records_the_map_of_a_real_link_and_the_libgcc_family_is_declared"]),
    ("R3-L1 require maps", LC, [("            if require_maps:\n                undeclared.append(f\"link with no",
                                 "            if False:\n                undeclared.append(f\"link with no")],
     [f"{OWN}::test_builds_require_a_readable_map_for_every_link"]),
    # R3-L1: the argument-list layer, judged by content
    ("R3-L1 content", LC, [("        if kind == \"archive\":\n",
                            "        if kind == \"archive\" and str(path).endswith(\".a\"):\n")],
     [f"{VL}::test_static_archive_variants_are_refused_unless_declared[archive_named_dot_o]",
      f"{VL}::test_ld64_static_archive_variants_are_refused_unless_declared[dylib_that_is_an_archive]",
      f"{VL}::test_gnu_static_archive_variants_are_refused_unless_declared[so_that_is_an_archive]",
      f"{OWN}::test_content_not_name_decides", *_forms("named_dot_o")]),
    ("R3-L1 driver @file", LC, [("            if a.startswith(\"@\") and len(a) > 1:\n                ld += self.driver",
                                 "            if False:\n                ld += self.driver")],
     [f"{VL}::test_static_archive_variants_are_refused_unless_declared[rsp_dash_l]", *_forms("driver_rsp")]),
    ("R3-L1 linker @file", LC, [("            if a.startswith(\"@\") and len(a) > 1:\n                self.linker_args(",
                                 "            if False:\n                self.linker_args(")],
     [f"{VL}::test_static_archive_variants_are_refused_unless_declared[wl_rsp]", *_forms("linker_rsp")]),
    ("R3-L1 -filelist", LC, [("            elif a == \"-filelist\" and take:", "            elif False:")],
     [f"{VL}::test_ld64_static_archive_variants_are_refused_unless_declared[filelist]", *_forms("filelist")]),
    ("R3-L1 LIBRARY_PATH", LC, [("        self.extra_dirs = [d for d in (library_path or \"\").split(\":\") if d]",
                                 "        self.extra_dirs = []")],
     [f"{VL}::test_ld64_static_archive_variants_are_refused_unless_declared[library_path]",
      *_forms("library_path")]),
    ("R3-L1 --library", LC, [("            elif a in (\"-l\", \"--library\") and take:",
                              "            elif a == \"-l\" and take:")],
     [f"{VL}::test_gnu_static_archive_variants_are_refused_unless_declared[wl_library_separate]",
      f"{VL}::test_gnu_static_archive_variants_are_refused_unless_declared[xlinker_library]"]),
    ("R3-L1 GNU linker script", LC, [("        elif kind == \"text\" and self.linker == \"gnu\":",
                                      "        elif False:")],
     [f"{VL}::test_gnu_static_archive_variants_are_refused_unless_declared[linker_script_group]"]),
    # R3-B1
    ("R3-B1", BS, [("        if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER, DT_AUDIT, DT_DEPAUDIT):",
                    "        if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER):")],
     [f"{VB}::test_elf_audit_module_is_checked_like_a_needed_entry",
      f"{OWN}::test_audit_lists_are_split_and_each_module_is_checked"]),
    ("R3-B1 split", BS, [("                out.needed += [m for m in s_.split(\":\") if m] or [s_]",
                          "                out.needed.append(s_)")],
     [f"{OWN}::test_audit_lists_are_split_and_each_module_is_checked"]),
    # R3-S1
    ("R3-S1 prune", AR, [("    for k in [k for k in d if k not in _PAX_KEPT]:\n", "    for k in []:\n")],
     [f"{VS}::test_global_pax_headers_do_not_accumulate",
      f"{OWN}::test_a_git_archive_comment_is_accepted_and_kept_nowhere"]),
    ("R3-S1 global header", AR, [("            if self.type == tarfile.XGLTYPE:", "            if False:")],
     [f"{OWN}::test_a_global_header_that_changes_members_is_refused",
      f"{OWN}::test_invalid_global_header_framing_is_refused"]),
    # R3-S2
    ("R3-S2", MGR, [("                \"install_id\": secrets.token_hex(16),\n                \"manifest\": m.raw,",
                     "                \"manifest\": m.raw,")],
     [f"{VS}::test_verify_does_not_report_failed_after_a_concurrent_remove_and_reinstall",
      f"{OWN}::test_every_install_has_its_own_identity"]),
    # R3-L2
    ("R3-L2 exact ids", BS, [("        return [] if t[1] in have else [t[1]]",
                              "        return [] if any(t[1] in h for h in have) else [t[1]]")],
     [f"{VL}::test_coverage_rule_matches_licence_ids_exactly[lgpl-covers-gpl]",
      f"{OWN_L}::test_coverage_compares_parsed_licence_ids"]),
    ("R3-L2 program licence named", BS,
     [("            probs.append(f\"{NOTICES_FILE}: program_licence (the program's own licence) is not named\")",
       "            pass")],
     [f"{OWN_L}::test_spdx_field_carries_the_ids_and_program_licence_is_required"]),
    # retargeted in fix round 4 (program_licence is one leaf now)
    ("R3-L2 program licence only", BS, [("            prog_leaves = {prog_tree[1]}",
                                          "            prog_leaves = spdx_leaves(tree_)")],
     [f"{OWN_L}::test_coverage_compares_parsed_licence_ids"]),
    # R3-W1: the round-2 pattern back
    ("R3-W1", NF, [(r'''    "pattern": "^site-packages/casadi/libcasadi_(conic_mosek(\\.3\\.7)?\\.dylib: @rpath/libmosek64|conic_xpress(\\.3\\.7)?\\.dylib: @rpath/libxprs|linsol_ma27(\\.3\\.7)?\\.dylib: @rpath/libhsl|nlpsol_(ccopt|madnlp)(\\.3\\.7)?\\.dylib: @rpath/libMad|nlpsol_conopt(\\.3\\.7)?\\.dylib: @rpath/libconopt\\.4|nlpsol_knitro(\\.3\\.7)?\\.dylib: @rpath/libknitro|nlpsol_snopt(\\.3\\.7)?\\.dylib: @rpath/libsnopt7)\\.dylib does not resolve inside the payload$",''',
                    r'''    "pattern": "^site-packages/casadi/lib(casadi_(conic|nlpsol|linsol)_[a-z0-9]+|matlab_ipc)(\\.3\\.7)?\\.dylib: @rpath/lib[A-Za-z0-9_]+(\\.[0-9]+)?\\.dylib does not resolve inside the payload$",''')],
     [f"{VL}::test_casadi_plugin_exception_does_not_cover_bundled_solvers"]),
    # observation: update bound to the confirmed plan (as R2-F1)
    ("update binding (service)", SV, [("        if action in (\"install\", \"update\"):", "        if action == \"install\":")],
     [f"{OWN}::test_update_is_bound_to_the_confirmed_plan"]),
    ("update binding (manager)", MGR,
     [("        if expect_plan is not None and plan_digest(s for _, steps in plans for s in steps) != expect_plan:",
       "        if False:")],
     [f"{OWN}::test_update_with_an_expected_plan"]),
    # observation: the GLIBCXX (D7) message is a platform problem
    ("D7 message", BS, [("                              r\"|^native files in a |: needs \\S+ from bundled .*, which does not define it$\")",
                         "                              r\"|^native files in a \")")],
     [f"{VL}::test_platform_problems_are_never_excepted",
      f"{OWN}::test_the_d7_abi_floor_message_is_never_excepted"]),
    # GitHub Releases asset URLs
    ("GitHub Releases make_index", MI, [("            url = distribution.asset_url(tag, a[\"name\"]) if urls == \"github\" else a[\"name\"]",
                                         "            url = a[\"name\"]")],
     [f"{OWN}::test_make_index_writes_release_asset_urls_and_a_release_plan"]),
    ("GitHub Releases check_release", CR, [("    if a.url != want:  # type: ignore[attr-defined]", "    if False:")],
     [f"{OWN}::test_check_release_refuses_other_hosting"]),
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
