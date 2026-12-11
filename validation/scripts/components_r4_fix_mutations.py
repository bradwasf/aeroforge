#!/usr/bin/env python3
"""Mutation check of the round-4 fixes (R4-L1 to R4-L5, fragment staleness).

Same method as ``verify_components_r2_mutations.py`` (whose runner this reuses): each fix is
reverted in the working tree by exact text substitutions, its guard tests run, the file is
restored with ``git checkout``. A guard is real if a test fails with the fix reverted.

Usage: ``uv run python validation/scripts/components_r4_fix_mutations.py --out FILE`` on a
clean tree (the implementation files must be committed). Never run it during the gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_components_r2_mutations as base

BS = base.BS
LC = "scripts/components/linkcheck.py"
CW = "scripts/components/ccwrap"
T = "tests/"
VL, VLIC = f"{T}verify_components_r4_link.py", f"{T}verify_components_r4_licence.py"
V3L = f"{T}verify_components_r3_licence.py"
OWN = f"{T}test_components_r4_fixes.py"
BUILD = f"{T}test_components_build.py"

base.MUTATIONS[:] = [
    # R4-L1: classification
    ("R4-L1 option values (linkcheck)", LC, [("        if value_input is not None:\n            i += 1\n",
                                              "        if value_input is not None:\n            i += 0\n")],
     [f"{VL}::test_a_link_with_these_options_is_still_a_link", f"{OWN}::test_these_calls_are_links"]),
    ("R4-L1 -dump* queries (linkcheck)", LC, [('_QUERY_PREFIX = ("-print-", "--print-", "--help=")',
                                               '_QUERY_PREFIX = ("-print-", "--print-", "--help=", "-dump")')],
     [f"{VL}::test_a_link_with_these_options_is_still_a_link[dumpdir]",
      f"{VL}::test_a_link_with_these_options_is_still_a_link[dumpbase]"]),
    ("R4-L1 inputs through options (linkcheck)", LC,
     [('        elif a == "-" or not a.startswith("-") or a.startswith(_INPUT_PREFIX):',
       '        elif a == "-" or not a.startswith("-"):')],
     [f"{OWN}::test_these_calls_are_links"]),
    ("R4-L1 option values (ccwrap)", CW, [('    if [ "$skip" = 1 ]; then\n', '    if false; then\n')],
     [f"{OWN}::test_ccwrap_and_linkcheck_classify_every_call_alike",
      f"{VL}::test_ld64_link_with_xlinker_s_is_checked", f"{VL}::test_ld64_link_with_dumpdir_is_checked"]),
    ("R4-L1 unreadable @file stays a link", LC,
     [("            if not probe.problems and not is_link([argv[0], *expanded]):",
       "            if not is_link([argv[0], *expanded]):")],
     [f"{OWN}::test_a_response_file_holding_a_compile_flag_is_a_compile"]),
    # R4-L2: map entries
    ("R4-L2 balanced split", LC, [("            if depth == 0:\n                arch = ", "            if True:\n                arch = ")],
     [f"{VL}::test_member_names_with_parentheses_keep_their_archive",
      f"{VL}::test_ld64_real_link_member_with_parentheses_through_a_config_file",
      f"{OWN}::test_map_entries_are_split_exactly"]),
    ("R4-L2 ambiguous name refused", LC,
     [('                return arch if base and "(" not in base and ")" not in base else ""',
       "                return arch")],
     [f"{OWN}::test_map_entries_are_split_exactly", f"{OWN}::test_unsplittable_entries_make_the_map_not_understood"]),
    ("R4-L2 GNU short entries", LC, [('            short = len(ln) > 30 and ln[29] == " " and ln[30] != " "',
                                      "            short = False")],
     [f"{OWN}::test_gnu_short_entries_with_parentheses"]),
    # R4-L3: map integrity
    ("R4-L3 complete maps", LC, [("        incomplete = map_problem(text) if text is not None else None",
                                  "        incomplete = None")],
     [f"{VL}::test_truncated_ld64_map_is_refused", f"{OWN}::test_incomplete_maps_are_refused"]),
    ("R4-L3 one map per link", LC, [("        if key in seen_maps:", "        if False:")],
     [f"{VL}::test_two_links_cannot_share_one_map", f"{OWN}::test_one_map_named_by_two_links_is_refused"]),
    ("R4-L3 random map names", CW,
     [('    map=$(mktemp "$AEROFORGE_ARGLOG.map.XXXXXXXXXX") || { echo "ccwrap: cannot create a map file" >&2; exit 1; }\n',
       '    map="$AEROFORGE_ARGLOG.$$.map"\n    rm -f "$map"\n')],
     [f"{OWN}::test_ccwrap_and_linkcheck_classify_every_call_alike"]),
    ("R4-L3 maps deleted", LC, [("    if delete_maps:\n", "    if False:\n")],
     [f"{OWN}::test_complete_maps_pass_and_are_deleted_when_asked"]),
    # R4-L4: sources on a link line
    ("R4-L4 sources", LC, [("            elif self.lang is not None or is_source(a):", "            elif False:")],
     [f"{VL}::test_gnu_link_line_with_a_source_file_is_accepted",
      f"{OWN}::test_sources_on_a_gnu_link_line_are_compiled_not_scripts"]),
    ("R4-L4 -x none", LC, [('                self.lang = None if nxt == "none" else nxt', "                self.lang = nxt")],
     [f"{OWN}::test_after_x_none_a_text_input_is_a_linker_script_again"]),
    # R4-L5: program_licence
    ("R4-L5 single id", BS, [('        elif prog_tree is None or prog_tree[0] != "leaf":', "        elif prog_tree is None:")],
     [f"{OWN}::test_program_licence_forms_that_are_refused"]),
    ("R4-L5 top-level operand", BS,
     [("        elif prog_tree not in top:", "        elif not spdx_leaves(prog_tree) <= spdx_leaves(tree_):"),
      ('        elif prog_tree is None or prog_tree[0] != "leaf":', "        elif prog_tree is None:"),
      ("            prog_leaves = {prog_tree[1]}", "            prog_leaves = spdx_leaves(prog_tree)")],
     [f"{VLIC}::test_program_licence_cannot_exempt_third_party_licences", f"{OWN}::test_program_licence_forms_that_are_refused"]),
    ("R4-L5 no positional fallback", BS,
     [("""            probs.append(f"{NOTICES_FILE}: program_licence (the program's own licence) is not named")\n""",
       """            probs.append(f"{NOTICES_FILE}: program_licence (the program's own licence) is not named")\n"""
       """            prog_leaves = spdx_leaves(top[0])\n""")],
     [f"{V3L}::test_order_case_without_program_licence_is_refused"]),
    # O1: a source edited after the build (a comment, as in 7923654) makes the fragments stale
    ("O1 stale fragments", BS, [("# Problems about the platform (CPU, file format,", "# Problems about the platform (CPU, file-format,")],
     [f"{BUILD}::test_fragments_match_the_sources_they_record"]),
]

if __name__ == "__main__":
    import subprocess

    files = sorted({rel for _, rel, _, _ in base.MUTATIONS})
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=base.ROOT,
                           capture_output=True, text=True, check=True).stdout
    if dirty.strip():
        raise SystemExit(f"implementation files are modified; refusing:\n{dirty}")
    raise SystemExit(base.main())
