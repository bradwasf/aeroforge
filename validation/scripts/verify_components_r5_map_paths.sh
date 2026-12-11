#!/usr/bin/env bash
# Real links where the undeclared/declared archive lives in a directory with ( ) and spaces.
set -u
OUT=$1; W=$2; CC=$3; PY=$4; SC=$5; LK=$6
rm -rf "$OUT"; mkdir -p "$OUT"; cd "$OUT"
printf 'int und(void){return 1;}\n' > und.c; printf 'int und(void); int main(void){return und();}\n' > m.c
$CC -c -o und.o und.c
for d in "build (1)" "a(b)c" "sp ace" "x)(y" "deep/dir (copy)/lib"; do
  for name in libundecl.a libdecl.a; do
    s="$OUT/case-$(echo "$d-$name" | tr -c 'A-Za-z0-9.-' _)"; mkdir -p "$s/$d"
    ar rcs "$s/$d/$name" und.o
    ( cd "$s" && AEROFORGE_ARGLOG="$s/arglog.txt" $W $CC -O2 -o p "$OUT/m.c" "$d/$name" >/dev/null 2>&1; echo "rc=$?" > rc )
    # also -L "dir" -l form
    l=${name#lib}; l=${l%.a}
    ( cd "$s" && AEROFORGE_ARGLOG="$s/arglog2.txt" $W $CC -O2 -o p2 "$OUT/m.c" "-L$d" -l$l >/dev/null 2>&1; echo "rc=$?" >> rc )
    $PY - "$SC" "$s" "$LK" "$d" "$name" <<'PY'
import sys; sys.path.insert(0, sys.argv[1]); import linkcheck
from pathlib import Path
s, lk, d, name = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
decl=[{"name":"decl","archive":r"/libdecl\.a$"}]
for log in ("arglog.txt", "arglog2.txt"):
    maps=[f.split("=",1)[1] for l in (s/log).read_text().splitlines() for f in l.split("\t")[2:] if f.startswith("map=")]
    mapped = None
    if maps and Path(maps[0]).exists():
        mapped = linkcheck.map_archives(Path(maps[0]).read_text(errors="replace"))
    try:
        linkcheck.check_static_links(s/log, decl, linker=lk, require_maps=True, delete_maps=True); got="accept"
    except SystemExit as e: got="refuse:"+str(e).split(":",1)[1][-140:]
    exp = "accept" if name=="libdecl.a" else "refuse"
    left=[m for m in maps if Path(m).exists()]
    ok = got.startswith(exp) and not left
    # a refusal of a declared archive is fail-closed (not a leak); an accept of undeclared is a leak
    tag = "OK " if ok else ("LEAK" if exp=="refuse" else "FAILCLOSED")
    print(f"{tag} dir={d!r:24} {name:12} {log:11} rc={(s/'rc').read_text().split()} mapsplit={mapped} -> {got[:200]} left={len(left)} mapname={Path(maps[0]).name if maps else None}")
PY
  done
done
