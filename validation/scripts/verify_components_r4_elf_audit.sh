#!/usr/bin/env bash
# DT_AUDIT with $ORIGIN, colon lists and empty entries: what glibc's ld.so loads vs binscan.
set -u
mk_audit() {  # $1 = output, $2 = exit code of its constructor
  cat > /tmp/a.c <<C
#define _GNU_SOURCE
#include <link.h>
#include <stdlib.h>
unsigned int la_version(unsigned int v){ return LAV_CURRENT; }
__attribute__((constructor)) static void c(void){ exit($2); }
C
  gcc -shared -fPIC /tmp/a.c -o "$1"
}
mkdir -p /tmp/pay/bin /tmp/cwd '/tmp/cwd/$ORIGIN' /tmp/cwd/bin
mk_audit /tmp/pay/bin/libaud.so 98            # bundled, next to the executable
mk_audit '/tmp/cwd/$ORIGIN/libaud.so' 99      # planted under a literal "$ORIGIN" directory in the cwd
mk_audit /tmp/cwd/bin/libaud.so 97            # planted cwd-relative bin/
echo 'int main(void){return 0;}' > /tmp/m.c
run() {  # $1 label, $2 audit value
  gcc /tmp/m.c -o /tmp/pay/bin/app "-Wl,--audit=$2" 2>/tmp/err || { echo "$1: link failed $(cat /tmp/err)"; return; }
  (cd /tmp/cwd && /tmp/pay/bin/app; echo "$1 [$2]: exit $?")
  readelf -d /tmp/pay/bin/app | grep -i audit | sed 's/^/      /'
  python3 - "$1" <<'PY'
import sys; sys.path.insert(0, "/src/scripts/components")
import binscan
rep = binscan.scan(__import__("pathlib").Path("/tmp/pay"), {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.41"})
print("      binscan:", [p for p in rep.problems if "aud" in p or "ORIGIN" in p] or "no audit problem")
PY
}
run origin       '$ORIGIN/libaud.so'
run origin_brace '${ORIGIN}/libaud.so'
run colon_list   '::$ORIGIN/libaud.so:'
run relative     'bin/libaud.so'
run empty_only   ':'
ldd --version | head -1
# bare name with a $ORIGIN run path: does ld.so search the executable's RUNPATH for audit modules?
gcc /tmp/m.c -o /tmp/pay/bin/app -Wl,--audit=libaud.so '-Wl,-rpath,$ORIGIN' -Wl,--enable-new-dtags
(cd /tmp/cwd && /tmp/pay/bin/app; echo "bare+runpath: exit $?")
python3 -c '
import sys; sys.path.insert(0, "/src/scripts/components"); import binscan, pathlib
rep = binscan.scan(pathlib.Path("/tmp/pay"), {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.41"})
print("      binscan:", rep.problems or "clean")'
gcc /tmp/m.c -o /tmp/pay/bin/app -Wl,--needed -L/tmp/pay/bin -l:libaud.so '-Wl,-rpath,$ORIGIN' -Wl,--enable-new-dtags -Wl,--no-as-needed
(cd /tmp/cwd && /tmp/pay/bin/app; echo "control DT_NEEDED libaud.so + runpath: exit $?")
