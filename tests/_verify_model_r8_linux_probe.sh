#!/usr/bin/env bash
set -u
for m in transitive soname soname_other_basename elf_nobuildid; do
  rm -rf /w/$m && mkdir -p /w/$m && python3 /ctx/lprobe.py /w/$m $m 2>&1 | tail -2
done
echo "-- bind mount --"; rm -rf /bind/e && mkdir -p /bind/e && python3 /ctx/lprobe.py /bind/e elf_nobuildid 2>&1 | tail -2
echo "-- tmpfs --"; mkdir -p /dev/shm/e && python3 /ctx/lprobe.py /dev/shm/e elf_nobuildid 2>&1 | tail -2
