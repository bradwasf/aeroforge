#!/usr/bin/env bash
# TEST-ONLY (round-9 re-check, R8-3): run inside docker gcc:14, files mounted at /ctx (ro).
set -u
run() { rm -rf "/w/$1" && mkdir -p "/w/$1" && env "${@:2}" python3 /ctx/lprobe.py "/w/$1" "${1%%@*}" 2>&1 | tail -1; }
for m in symlink_std symlink_preloaded hardlink_soname hardlink_nosoname two_files \
         relink_libs_other relink_libs_libs relink_other_other relink_other_libs; do
  run "$m" BID=0
  run "$m@bid" BID=1
done
echo "-- bind mounts (same host dir at /b1 and /b2) --"
for b in 0 1; do
  rm -rf /b1/x$b && mkdir -p /b1/x$b
  BID=$b B1=/b1/x$b B2=/b2/x$b python3 /ctx/lprobe.py /b1/x$b bind_twice 2>&1 | tail -1
done
echo "-- bind mount, wrap and lib on /b1 only (O-R8-b) --"
for b in 0 1; do
  rm -rf /b1/y$b && mkdir -p /b1/y$b && BID=$b python3 /ctx/lprobe.py /b1/y$b symlink_std 2>&1 | tail -1
done
