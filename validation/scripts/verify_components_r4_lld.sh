#!/usr/bin/env bash
# lld (from the ziglang wheel, unpacked read-only at /z) driven by gcc -fuse-ld=lld through ccwrap.
set -u
mkdir -p /tmp/bin /tmp/w && cd /tmp/w
printf '#!/bin/sh\nexec /z/ziglang/zig ld.lld "$@"\n' > /tmp/bin/ld.lld; chmod +x /tmp/bin/ld.lld
/tmp/bin/ld.lld --version
echo 'int foo(void){return 42;}' > foo.c; printf 'int foo(void);\nint main(void){return foo()==42?7:1;}\n' > main.c
gcc -c foo.c main.c && ar rcs libfoo.a foo.o
export AEROFORGE_ARGLOG=/tmp/w/arglog.txt
PATH=/tmp/bin:$PATH /src/scripts/components/ccwrap gcc -fuse-ld=lld main.o libfoo.a -o app; echo "link rc=$?"
./app; echo "run rc=$?"
m=$(grep -o 'map=[^	]*' arglog.txt | cut -d= -f2); echo "--- lld map head:"; head -8 "$m"
python3 - <<'PY'
import sys; sys.path.insert(0, "/src/scripts/components")
from pathlib import Path; from linkcheck import check_static_links
log = Path("/tmp/w/arglog.txt")
try: print("ACCEPTED", check_static_links(log, [], linker="gnu", require_maps=True))
except SystemExit as e: print("refused:", e)
# the map alone (argument layer blind): a log line naming no archive
line = log.read_text().strip().split("\t")
log.write_text("\t".join([line[0], "gcc -fuse-ld=lld main.o -o app", line[-1]]) + "\n")
try: print("map-only ACCEPTED", check_static_links(log, [], linker="gnu", require_maps=True))
except SystemExit as e: print("map-only refused:", e)
PY
