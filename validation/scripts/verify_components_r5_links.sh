#!/usr/bin/env bash
# Realistic build-system link lines through ccwrap. Usage: links.sh OUTDIR CCWRAP MODE(ld64|gnu)
# Each scenario S gets OUTDIR/S/{arglog.txt,expect}; expect = refuse|accept.
set -u
OUT=$1; W=$2; MODE=$3
CC="$W cc"; FC="$W gfortran"
[ "$MODE" = gnu ] && CC="$W gcc"
rm -rf "$OUT"; mkdir -p "$OUT"
cd "$OUT"
# shared inputs
mkdir -p src lib/dec lib/und
cat > src/main.c <<'C'
int und(void); int dec(void); int main(void){return und()+dec();}
C
cat > src/maind.c <<'C'
int dec(void); int main(void){return dec();}
C
printf 'int und(void){return 1;}\n' > src/und.c
printf 'int dec(void){return 2;}\n' > src/dec.c
cat > src/main.f <<'F'
      PROGRAM P
      INTEGER IUND, IDEC
      EXTERNAL IUND, IDEC
      PRINT *, IUND()+IDEC()
      END
F
printf '      PROGRAM P\n      INTEGER IDEC\n      EXTERNAL IDEC\n      PRINT *, IDEC()\n      END\n' > src/maind.f
printf '      INTEGER FUNCTION IUND()\n      IUND=1\n      END\n' > src/und.f
printf '      INTEGER FUNCTION IDEC()\n      IDEC=2\n      END\n' > src/dec.f
cc_=${CC#* }; fc_=${FC#* }
$cc_ -c -o lib/und.o src/und.c && $cc_ -c -o lib/dec.o src/dec.c
ar rcs lib/und/libundecl.a lib/und.o && ar rcs lib/dec/libdecl.a lib/dec.o
$fc_ -c -o lib/fund.o src/und.f && $fc_ -c -o lib/fdec.o src/dec.f
ar rcs lib/und/libfundecl.a lib/fund.o && ar rcs lib/dec/libfdecl.a lib/fdec.o
ROOT=$PWD
run() { # scenario expect cmd...
  local s=$1 e=$2; shift 2
  mkdir -p "$ROOT/$s/b"; echo "$e" > "$ROOT/$s/expect"
  ( cd "$ROOT/$s/b" && AEROFORGE_ARGLOG="$ROOT/$s/arglog.txt" bash -c "$*" ) > "$ROOT/$s/out.txt" 2>&1
  echo "rc=$?" >> "$ROOT/$s/out.txt"
}
if [ "$MODE" = ld64 ]; then
  MESON_LD="-Wl,-dead_strip_dylibs -Wl,-headerpad_max_install_names -Wl,-undefined,error"
  CMAKE_LD="-Wl,-search_paths_first -Wl,-headerpad_max_install_names"
  GROUP_S=""; GROUP_E=""
else
  MESON_LD="-Wl,--as-needed -Wl,--no-undefined"
  CMAKE_LD="-rdynamic"
  GROUP_S="-Wl,--start-group"; GROUP_E="-Wl,--end-group"
fi
for kind in und dec; do
  if [ $kind = und ]; then E=refuse; A="$ROOT/lib/und/libundecl.a"; L=und; LN=undecl; M=main; FA="$ROOT/lib/und/libfundecl.a"; FLN=fundecl
  else E=accept; A="$ROOT/lib/dec/libdecl.a"; L=dec; LN=decl; M=maind; FA="$ROOT/lib/dec/libfdecl.a"; FLN=fdecl; fi
  D="$ROOT/lib/dec/libdecl.a"
  [ $kind = und ] && EXTRA="$D" || EXTRA=""
  # CMake (Makefile/Ninja generator) C: compile then link
  run cmake_c_$kind $E "mkdir -p CMakeFiles/p.dir && $CC -DNDEBUG -O3 -std=gnu11 -MD -MT CMakeFiles/p.dir/$M.c.o -MF CMakeFiles/p.dir/$M.c.o.d -o CMakeFiles/p.dir/$M.c.o -c $ROOT/src/$M.c && $CC -O3 -DNDEBUG $CMAKE_LD CMakeFiles/p.dir/$M.c.o -o p -Wl,-rpath,$ROOT/lib $A $EXTRA"
  # CMake with object/library response files (CMAKE_*_USE_RESPONSE_FILE_FOR_*)
  run cmake_rsp_$kind $E "mkdir -p CMakeFiles/p.dir && $CC -O2 -o CMakeFiles/p.dir/$M.c.o -c $ROOT/src/$M.c && echo CMakeFiles/p.dir/$M.c.o > CMakeFiles/p.dir/objects1.rsp && echo '-L$ROOT/lib/und -L$ROOT/lib/dec -l$LN $( [ $kind = und ] && echo -ldecl)' > CMakeFiles/p.dir/linkLibs.rsp && $CC -O2 @CMakeFiles/p.dir/objects1.rsp -o p @CMakeFiles/p.dir/linkLibs.rsp"
  # meson/ninja
  run meson_$kind $E "mkdir -p p.p && $CC -Ip.p -I. -fdiagnostics-color=always -D_FILE_OFFSET_BITS=64 -Wall -Winvalid-pch -O2 -g -MD -MQ p.p/$M.c.o -MF p.p/$M.c.o.d -o p.p/$M.c.o -c $ROOT/src/$M.c && $CC -o p p.p/$M.c.o $MESON_LD $GROUP_S $A $EXTRA $GROUP_E"
  # autotools/libtool: DEFS with spaces on compile, libtool relink into .libs
  run autotools_$kind $E "mkdir -p .libs && $CC -DPACKAGE_NAME=\\\"p\\\" -DPACKAGE_STRING=\\\"p\\ 1.0\\\" -DHAVE_CONFIG_H -I. -g -O2 -MT $M.o -MD -MP -MF .deps/$M.Tpo -c -o $M.o $ROOT/src/$M.c ; mkdir -p .deps && $CC -DPACKAGE_STRING=\\\"p\\ 1.0\\\" -g -O2 -MT $M.o -MD -MP -MF .deps/$M.Tpo -c -o $M.o $ROOT/src/$M.c && cp $A .libs/ && $CC -g -O2 -o .libs/p $M.o ./.libs/$(basename $A) $EXTRA -lm"
  # autotools with -L/-l found via LDFLAGS and LIBS
  run autotools_l_$kind $E "$CC -g -O2 -c -o $M.o $ROOT/src/$M.c && $CC -g -O2 -L$ROOT/lib/und -L$ROOT/lib/dec -o p $M.o -l$LN $( [ $kind = und ] && echo -ldecl) -lm"
  # one-call compile-and-link (simple Makefiles, configure tests)
  run cclink_$kind $E "$CC -O2 -o p $ROOT/src/$M.c $A $EXTRA"
  # -x c on an odd suffix, then -x none
  run xlang_$kind $E "cp $ROOT/src/$M.c m.inc && $CC -O2 -x c m.inc -x none $A $EXTRA -o p"
  # solver-recipe style Fortran (Xplot11/XFOIL/AVL Makefiles: \$FC \$FFLAGS -o prog objs libs)
  run fortran_$kind $E "mkdir -p mod && $FC -c -O -fdefault-real-8 -std=legacy -J mod -o $M.o $ROOT/src/$M.f && $FC -O -fdefault-real-8 -std=legacy -o p $M.o $FA $( [ $kind = und ] && echo $ROOT/lib/dec/libfdecl.a) \$LDFLAGS_EXTRA"
  # LIBRARY_PATH (driver-searched, invisible on the command line)
  run libpath_$kind $E "$CC -O2 -c -o $M.o $ROOT/src/$M.c && LIBRARY_PATH=$ROOT/lib/und:$ROOT/lib/dec $CC -o p $M.o -l$LN $( [ $kind = und ] && echo -ldecl)"
done
# undeclared static runtime flag on a realistic gfortran link
run fortran_static_flag refuse "$FC -O -c -o x.o $ROOT/src/dec.f && printf '      PROGRAM Q\n      PRINT *, 1\n      END\n' > q.f && $FC -O -o q q.f -static-libgfortran"
echo LINKS-DONE
