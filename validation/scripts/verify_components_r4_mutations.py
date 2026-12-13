"""Round-4 verification: independent mutation check of the round-3 fixes.

Each mutation reverts one round-3 fix in the working tree (one exact text replacement), runs the
guard tests (they must now fail), restores the file byte for byte and re-runs the guards (they
must pass again). Writes ``--out`` JSON. Run from the repository root:

    uv run python validation/scripts/verify_components_r4_mutations.py \
        --out validation/reports/components-verification-r4-mutations.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD_W1 = (
    r'"pattern": "^site-packages/casadi/lib(casadi_(conic|nlpsol|linsol)_[a-z0-9]+|matlab_ipc)'
    r'(\\.3\\.7)?\\.dylib: @rpath/lib[A-Za-z0-9_]+(\\.[0-9]+)?\\.dylib does not resolve inside the payload$",'
)

# (id, file, old text, new text, guard test node ids)
MUTATIONS: list[tuple[str, str, str, str, list[str]]] = [
    (
        "R3-L1 map layer",
        "scripts/components/linkcheck.py",
        "archives = map_archives(text) if text is not None else None",
        "archives = [] if text is not None else None",
        [
            "tests/verify_components_r4_link.py::test_archive_only_a_config_file_names_is_refused_by_the_map",
            "tests/test_components_r3_fixes.py::test_an_archive_only_the_map_shows_is_refused",
        ],
    ),
    (
        "R3-L1 map required",
        "scripts/components/linkcheck.py",
        '            if require_maps:\n                undeclared.append(f"link with no linker map',
        '            if False:\n                undeclared.append(f"link with no linker map',
        ["tests/test_components_r3_fixes.py::test_builds_require_a_readable_map_for_every_link"],
    ),
    (
        "R3-L1 content not name",
        "scripts/components/linkcheck.py",
        "            if head[:8] in _ARCHIVE_MAGIC:",
        "            if head[:8] in _ARCHIVE_MAGIC and str(p).endswith('.a'):",
        # the argument layer alone (no map): an archive named vendor.o is judged by content. With a
        # map present the map layer refuses it anyway, so the real-link tests cannot see this layer;
        # test_content_not_name_decides covers the opposite case (an ELF named .a) and fat files
        [
            "tests/test_components_r3_fixes.py::test_argument_forms_without_a_map[named_dot_o-ld64]",
            "tests/test_components_r3_fixes.py::test_argument_forms_without_a_map[named_dot_o-gnu]",
        ],
    ),
    (
        "R3-B1 audit tags",
        "scripts/components/binscan.py",
        "if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER, DT_AUDIT, DT_DEPAUDIT):",
        "if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER):",
        [
            "tests/verify_components_r3_binscan.py::test_elf_audit_module_is_checked_like_a_needed_entry"
        ],
    ),
    (
        "R3-S1 global headers read here",
        "python/aeroforge/components/archive.py",
        "            if self.type == tarfile.XGLTYPE:",
        "            if False:",
        ["tests/test_components_r3_fixes.py::test_a_global_header_that_changes_members_is_refused"],
    ),
    (
        "R3-S1 global headers and pruning",
        "python/aeroforge/components/archive.py",
        "            if self.type == tarfile.XGLTYPE:",
        "            if False:",
        ["tests/verify_components_r3_store.py::test_global_pax_headers_do_not_accumulate"],
    ),
    (
        "R3-S2 install_id",
        "python/aeroforge/components/manager.py",
        '                "install_id": secrets.token_hex(16),\n',
        "",
        [
            "tests/verify_components_r3_store.py::test_verify_does_not_report_failed_after_a_concurrent_remove_and_reinstall"
        ],
    ),
    (
        "R3-L2 exact ids",
        "scripts/components/binscan.py",
        "return [] if t[1] in have else [t[1]]",
        "return [] if any(t[1] in h for h in have) else [t[1]]",
        ["tests/verify_components_r3_licence.py::test_coverage_rule_matches_licence_ids_exactly"],
    ),
    (
        "R3-L2 program_licence part of expression",
        "scripts/components/binscan.py",
        "elif prog_tree is None or not spdx_leaves(prog_tree) <= spdx_leaves(tree_):",
        "elif prog_tree is None:",
        [
            "tests/test_components_licence_r2.py::test_spdx_field_carries_the_ids_and_program_licence_is_required"
        ],
    ),
    (
        "R3-W1 pairing",
        "packaging/components/neuralfoil.json",
        None,
        None,  # replaced below: the round-2 pattern restored
        [
            "tests/verify_components_r3_licence.py::test_casadi_plugin_exception_does_not_cover_bundled_solvers",
            "tests/verify_components_r4_licence.py::test_cross_pairs_and_near_misses_are_not_excepted",
        ],
    ),
    (
        "update plan binding (manager)",
        "python/aeroforge/components/manager.py",
        "if expect_plan is not None and plan_digest(s for _, steps in plans for s in steps) != expect_plan:",
        "if False:",
        ["tests/test_components_r3_fixes.py::test_update_with_an_expected_plan"],
    ),
    (
        "update plan binding (service)",
        "python/aeroforge/components/service_api.py",
        'if action in ("install", "update"):',
        'if action == "install":',
        ["tests/test_components_r3_fixes.py::test_update_is_bound_to_the_confirmed_plan"],
    ),
    (
        "GitHub Releases asset URL",
        "scripts/components/check_release.py",
        "    if a.url != want:  # type: ignore[attr-defined]",
        "    if False:  # type: ignore[attr-defined]",
        ["tests/test_components_r3_fixes.py::test_check_release_refuses_other_hosting"],
    ),
]


def pytest(nodes: list[str]) -> int:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x", *nodes],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    results = []
    for mid, rel, old, new, nodes in MUTATIONS:
        f = ROOT / rel
        orig = f.read_bytes()
        text = orig.decode()
        if old is None:  # R3-W1: put back the round-2 exception-3 pattern
            start = text.index('"pattern": "^site-packages/casadi/libcasadi_(')
            end = text.index("\n", start)
            old, new = text[start:end], OLD_W1
        assert text.count(old) == 1, (mid, text.count(old))
        if mid == "R3-S1 global headers and pruning":
            new_text = text.replace(old, new).replace(
                "        _prune_pax(tarfile_.pax_headers)\n", ""
            )
        else:
            new_text = text.replace(old, new)
        try:
            f.write_text(new_text)
            mutated = pytest(nodes)
        finally:
            f.write_bytes(orig)
        restored = pytest(nodes)
        clean = subprocess.run(["git", "diff", "--quiet", "--", rel], cwd=ROOT).returncode == 0
        real = mutated != 0 and restored == 0 and clean
        results.append(
            {
                "mutation": mid,
                "file": rel,
                "guards": nodes,
                "guards_fail_when_mutated": mutated != 0,
                "guards_pass_when_restored": restored == 0,
                "file_restored": clean,
                "real_guard": real,
            }
        )
        print(f"{'REAL' if real else 'WEAK'}  {mid}")
    args.out.write_text(
        json.dumps(
            {
                "mutations": results,
                "real": sum(r["real_guard"] for r in results),
                "total": len(results),
            },
            indent=1,
        )
        + "\n"
    )
    return 0 if all(r["real_guard"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
