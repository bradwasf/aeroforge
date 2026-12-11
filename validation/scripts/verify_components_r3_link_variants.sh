#!/usr/bin/env bash
# Round-3 verification (R2-L2 variants): link a program through ccwrap in several ways that pull
# a static archive into the binary, and record for each variant: link exit, whether the archive's
# symbol is defined in the result (nm), and the ccwrap argument log. Runs on macOS (ld64) and in
# gcc:14 (GNU ld). Usage: verify_components_r3_link_variants.sh CCWRAP OUTDIR
set -u
WRAP=$1; OUT=$2; CC=${CC:-cc}
mkdir -p "$OUT"
uname_s=$(uname -s)
prep() {  # $1 = dir; builds foo.o (defines the probe symbol) and main.o
  rm -rf "$1"; mkdir -p "$1"; cd "$1"
  printf 'int aeroforge_r3_probe(void){return 42;}\n' > foo.c
  printf 'int aeroforge_r3_probe(void);\nint main(void){return aeroforge_r3_probe()==42?0:1;}\n' > main.c
  $CC -c foo.c -o foo.o && $CC -c main.c -o main.o
  ar rcs libfoo.a foo.o
}
run() {  # $1 = variant name; rest = link args (cwd = variant dir); env from caller
  name=$1; shift
  AEROFORGE_ARGLOG="$PWD/arglog.txt" sh "$WRAP" $CC -o main main.o "$@" > link.out 2>&1
  rc=$?
  sym=no; [ $rc -eq 0 ] && nm main 2>/dev/null | grep -q ' T _*aeroforge_r3_probe' && sym=yes
  ran=no; [ $rc -eq 0 ] && ./main && ran=yes
  printf '%s\t%s\t%s\t%s\n' "$name" "$rc" "$sym" "$ran" >> "$OUT/results.tsv"
  cp arglog.txt "$OUT/$name.arglog" 2>/dev/null || : > "$OUT/$name.arglog"
  cp link.out "$OUT/$name.link"
}
: > "$OUT/results.tsv"
B="$OUT/work"
prep "$B/control"; run control -L. -lfoo
prep "$B/rsp_l"; printf -- '-L.\n-lfoo\n' > args.rsp; run rsp_l @args.rsp
prep "$B/rsp_a"; printf -- 'libfoo.a\n' > args.rsp; run rsp_a @args.rsp
prep "$B/archive_dot_o"; cp libfoo.a vendor.o; run archive_dot_o vendor.o
prep "$B/lm_after"; cp libfoo.a libm.a; run lm_after -lm -L.
prep "$B/library_path"; mkdir d; cp libfoo.a d/libm.a; LIBRARY_PATH="$PWD/d" run library_path -lm
prep "$B/xlinker_l"; run xlinker_l -L. -Xlinker -lfoo
if [ "$uname_s" = Linux ]; then
  prep "$B/so_is_archive"; cp libfoo.a libfoo.so; run so_is_archive -L. -lfoo
  prep "$B/gnu_library"; run gnu_library -L. -Wl,--library,foo
  prep "$B/xlinker_library"; run xlinker_library -L. -Xlinker --library -Xlinker foo
  prep "$B/ldscript"; mkdir sub; mv libfoo.a sub/libbar_impl.a; printf 'GROUP ( %s/sub/libbar_impl.a )\n' "$PWD" > libbar.so; run ldscript -L. -lbar
  prep "$B/wl_rsp"; printf -- '-L.\n-lfoo\n' > ld.rsp; run wl_rsp -Wl,@ld.rsp
else
  prep "$B/dylib_is_archive"; cp libfoo.a libfoo.dylib; run dylib_is_archive -L. -lfoo
  prep "$B/filelist"; printf '%s/libfoo.a\n' "$PWD" > list.txt; run filelist -Wl,-filelist,list.txt
  prep "$B/force_load"; run force_load -Wl,-force_load,libfoo.a
  prep "$B/wl_rsp"; printf -- '-L.\n-lfoo\n' > ld.rsp; run wl_rsp -Wl,@ld.rsp
fi
cat "$OUT/results.tsv"
