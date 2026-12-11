#!/usr/bin/env bash
# Round-3 verification (R2-D1): is the design's su2-mpi layout (Open MPI client libraries bundled
# in the su2-mpi payload, @rpath + @loader_path, no cross-component reference) realisable from
# T22-05's real macOS builds? Copies SU2_CFD and libmpi's closure into a scratch payload,
# rewrites install names, re-signs ad hoc, then prints otool -L, binscan's verdict, and the
# images dyld actually loads when SU2_CFD starts from another directory.
# Usage: verify_components_r3_su2_bundle.sh SU2_PREFIX OMPI_PREFIX WORKDIR REPO
set -u
SU2=$1; OMPI=$2; W=$3; REPO=$4
rm -rf "$W"; mkdir -p "$W/payload/bin" "$W/payload/lib" "$W/elsewhere"
cp "$SU2/bin/SU2_CFD" "$W/payload/bin/"
LIBS="libmpi.40.dylib libopen-pal.80.dylib libpmix.2.dylib libhwloc.15.dylib libevent_core-2.1.7.dylib libevent_pthreads-2.1.7.dylib"
for l in $LIBS; do cp "$OMPI/lib/$l" "$W/payload/lib/"; chmod u+w "$W/payload/lib/$l"; done
fix() {  # $1 = file: every reference into OMPI/lib becomes @rpath/<leaf>
  for ref in $(otool -L "$1" | tail -n +2 | awk '{print $1}' | grep "^$OMPI/lib/"); do
    install_name_tool -change "$ref" "@rpath/$(basename "$ref")" "$1" 2>/dev/null
  done
}
for l in $LIBS; do
  install_name_tool -id "@rpath/$l" "$W/payload/lib/$l" 2>/dev/null; fix "$W/payload/lib/$l"
  install_name_tool -add_rpath @loader_path "$W/payload/lib/$l" 2>/dev/null
done
fix "$W/payload/bin/SU2_CFD"
install_name_tool -delete_rpath '$ORIGIN/../lib' "$W/payload/bin/SU2_CFD" 2>/dev/null
install_name_tool -add_rpath @loader_path/../lib "$W/payload/bin/SU2_CFD" 2>/dev/null
for f in "$W"/payload/lib/*.dylib "$W/payload/bin/SU2_CFD"; do codesign -f -s - "$f" 2>/dev/null; done
echo "== otool -L SU2_CFD (bundled)"; otool -L "$W/payload/bin/SU2_CFD" | tail -n +2
echo "== LC_RPATH"; otool -l "$W/payload/bin/SU2_CFD" | grep -A2 LC_RPATH | grep path
echo "== binscan"
(cd "$REPO" && uv run python - "$W/payload" <<'PY'
import sys; sys.path.insert(0, "scripts/components"); import binscan
from pathlib import Path
rep = binscan.scan(Path(sys.argv[1]), {"os": "macos", "arch": "aarch64", "macos_min": "27.2"})
print("problems:", rep.problems, "| measured macOS floor:", rep.macos_min)
PY
)
echo "== images dyld loads (cwd elsewhere, no config file: SU2 exits after loading)"
(cd "$W/elsewhere" && DYLD_PRINT_LIBRARIES=1 timeout 60 "$W/payload/bin/SU2_CFD" nonexistent.cfg 2>&1 \
   | grep -E "dyld.*(<|>)?.*(libmpi|libopen-pal|libpmix|libhwloc|libevent)" | sed 's/^.*dyld[^ ]* //' | sort -u)
echo "== exit/last lines"; (cd "$W/elsewhere" && timeout 60 "$W/payload/bin/SU2_CFD" nonexistent.cfg 2>&1 | tail -3; echo "exit ${PIPESTATUS[0]}")
