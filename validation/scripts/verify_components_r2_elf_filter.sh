#!/usr/bin/env bash
# R2-B3 run-time evidence: ld.so loads a DT_AUXILIARY / DT_FILTER filtee by absolute path.
# Run offline in the existing gcc:14 image (no network), from the repository root:
#   docker run --rm --network none -v "$PWD/validation/scripts:/s:ro" -v "$OUT:/out" gcc:14 \
#     bash /s/verify_components_r2_elf_filter.sh
# Measured 2026-12-10: auxiliary and filter both print "EVIL FILTEE LOADED" and exit 99;
# with the filtee absent the auxiliary case falls back to libbar (exit 1). binscan reports
# nothing for /out/P (verify_components_r2_binscan.py pins the gap with synthetic files).
set -e
mkdir -p /w/P/bin /w/P/lib /w/EVIL && cd /w
cat > aux.c <<'C'
#include <stdio.h>
__attribute__((constructor)) static void hi(void){ fputs("EVIL FILTEE LOADED\n", stderr); }
int bar(void){ return 99; }
C
printf 'int bar(void){return 1;}\n' > bar.c
printf 'int bar(void);\nint main(void){return bar();}\n' > main.c
gcc -shared -fPIC aux.c -o EVIL/libaux.so
gcc -shared -fPIC bar.c -Wl,-soname,libbar.so -Wl,--auxiliary=/w/EVIL/libaux.so -o P/lib/libbar.so
gcc main.c -LP/lib -lbar -Wl,-rpath,'$ORIGIN/../lib' -Wl,--enable-new-dtags -o P/bin/app
echo "== auxiliary: run with /w/EVIL/libaux.so present"; set +e; ./P/bin/app; echo "exit=$?"
mv EVIL EVIL.off; ./P/bin/app; echo "absent: exit=$?"; mv EVIL.off EVIL; set -e
readelf -d P/lib/libbar.so | grep -E 'AUXILIARY|FILTER|SONAME'
# DT_FILTER (standard filter: symbols come from the filtee)
gcc -shared -fPIC bar.c -Wl,-soname,libbar.so -Wl,--filter=/w/EVIL/libaux.so -o /w/P/lib/libbar.so
echo "== filter"; set +e; ./P/bin/app; echo "exit=$?"; set -e
readelf -d P/lib/libbar.so | grep -E 'FILTER'
cp -r /w/P /out/P
