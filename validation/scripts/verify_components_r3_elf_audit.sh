#!/usr/bin/env bash
# Round-3 verification (R2-B3 sibling): does ld.so (glibc in gcc:14) load DT_AUDIT / DT_DEPAUDIT
# modules named by absolute path, and does binscan report them? Run offline in gcc:14:
#   docker run --rm --network none --platform linux/arm64 -v "$PWD":/src:ro gcc:14 \
#       bash /src/validation/scripts/verify_components_r3_elf_audit.sh
set -u
W=$(mktemp -d); cd "$W"
mkdir -p evil payload/bin payload/lib
cat > audit.c <<'C'
#include <unistd.h>
unsigned int la_version(unsigned int v) { (void)v; _exit(99); }
__attribute__((constructor)) static void ctor(void) { _exit(98); }
C
printf 'int main(void){return 0;}\n' > main.c
printf 'int helper(void){return 0;}\n' > helper.c
printf 'int helper(void);\nint main(void){return helper();}\n' > main2.c
gcc -shared -fPIC audit.c -o evil/libaudit.so
# 1: DT_AUDIT in the main executable
gcc main.c -Wl,--audit=$W/evil/libaudit.so -o payload/bin/app_audit
# 2: DT_DEPAUDIT in a bundled library the executable needs (through $ORIGIN)
gcc -shared -fPIC helper.c -Wl,--depaudit=$W/evil/libaudit.so -o payload/lib/libhelper.so
gcc main2.c -Lpayload/lib -lhelper -Wl,-rpath,'$ORIGIN/../lib' -o payload/bin/app_depaudit
# 3: DT_DEPAUDIT in the main executable
gcc main.c -Wl,--depaudit=$W/evil/libaudit.so -o payload/bin/app_exe_depaudit
for t in app_audit app_depaudit app_exe_depaudit; do
  ./payload/bin/$t; rc=$?
  echo "$t: exit $rc (99 = la_version of the audit module ran, 98 = its constructor ran, 0 = not loaded)"
  readelf -d payload/bin/$t payload/lib/libhelper.so 2>/dev/null | grep -E "AUDIT|NEEDED" | sed 's/^/   /'
done
python3 - "$W/payload" <<'PY'
import sys
sys.path.insert(0, "/src/scripts/components")
import binscan
rep = binscan.scan(__import__("pathlib").Path(sys.argv[1]),
                   {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.38"})
print("binscan problems:", rep.problems)
PY
