"""Judge the scenarios of verify_components_r5_links.sh with linkcheck.check_static_links.

argv: SCRIPTS_COMPONENTS_DIR OUTDIR LINKER(ld64|gnu). Prints one OK/BAD line per scenario and
writes OUTDIR/results.json. OK = expected verdict, built, shell/Python link rules agree on every
logged call, and no linker map left behind."""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import linkcheck

out, linker = Path(sys.argv[2]), sys.argv[3]
declared = [
    {"name": "decl", "archive": r"/libdecl\.a$"},
    {"name": "fdecl", "archive": r"/libfdecl\.a$"},
    {"name": "libgcc", "archive": r"(^|/)lib(gcc|gcc_eh|emutls_w)\.a$"},
]
res = {}
for d in sorted(p for p in out.iterdir() if (p / "expect").is_file()):
    exp = (d / "expect").read_text().strip()
    log = d / "arglog.txt"
    built = "rc=0" in (d / "out.txt").read_text()
    lines = log.read_text().splitlines() if log.is_file() else []
    nmap = sum("\tmap=" in ln for ln in lines)
    # shell rule (map requested) vs python rule, per logged call
    parity = []
    # the logged argument lists (shell-quoted since issue #54 F2; parse_log reads either form)
    for _cwd, argv, fields in linkcheck.parse_log(log, every_call=True) if log.is_file() else []:
        if ("map" in fields) != linkcheck.is_link(argv):
            parity.append(" ".join(argv))
    maps = [f.split("=", 1)[1] for ln in lines for f in ln.split("\t")[2:] if f.startswith("map=")]
    try:
        r = linkcheck.check_static_links(
            log, declared, linker=linker, require_maps=True, delete_maps=True
        )
        got, why = "accept", r
    except SystemExit as e:
        got, why = "refuse", str(e)[-300:]
    left = [m for m in maps if Path(m).exists()]
    ok = got == exp and not parity and not left and built
    res[d.name] = dict(
        expect=exp,
        got=got,
        ok=ok,
        built=built,
        calls=len(lines),
        maps=nmap,
        parity_mismatch=parity,
        maps_left=left,
        detail=str(why)[:300],
    )
    print(
        f"{'OK ' if ok else 'BAD'} {d.name:22} expect={exp:6} got={got:6} built={built} calls={len(lines)} maps={nmap} parity={len(parity)} left={len(left)}"
    )
    if got == "refuse":
        print("     reason:", re.sub(r"/\S*/r5/", "", str(why))[-260:])
    if not ok:
        print("    ", str(why)[:400], parity, (d / "out.txt").read_text()[-400:])
(out / "results.json").write_text(json.dumps(res, indent=1))
