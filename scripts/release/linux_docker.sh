#!/usr/bin/env bash
# Build one Linux release target inside an EXISTING local Docker image (docs/release.md).
#
#   linux_docker.sh --target aarch64-unknown-linux-gnu --image IMAGE --src-tar FILE \
#                   --out DIR --meta DIR [--dl-cache DIR] [--components-bundle FILE] [--test-key]
#
# The image is desktop/docker/Dockerfile's (Ubuntu 22.04 = the Linux release baseline, D-045):
# `aeroforge-desktop-linux-test:22.04`. It is used as it is: never pulled (`--pull never`), never
# rebuilt here. Its architecture must be the target's; this script does not emulate.
#
# One new container, named aeroforge-release-<target>-<pid>, started with --rm and removed on
# interrupt. No other container is listed, stopped or touched. The source is the tagged commit's
# `git archive` (--src-tar, mounted read-only); the build runs scripts/release/build_target.sh
# FROM THAT ARCHIVE, so the build steps are the tagged commit's own. Outputs come back through
# two bind mounts (--out, --meta). The build needs the network inside the container (npm, crates,
# wheels, the Python runtime), exactly like a fresh checkout on any build machine.
set -euo pipefail

target="" image="" srctar="" out="" meta="" dlcache="" components="" testkey=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) target=$2; shift 2 ;;
    --image) image=$2; shift 2 ;;
    --src-tar) srctar=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --meta) meta=$2; shift 2 ;;
    --dl-cache) dlcache=$2; shift 2 ;;
    --components-bundle) components=$2; shift 2 ;;
    --test-key) testkey=1; shift ;;
    --commit) commit=$2; shift 2 ;;
    *) echo "linux_docker.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
[[ -n "$target" && -n "$image" && -f "$srctar" && -n "$out" && -n "$meta" ]] || {
  echo "usage: linux_docker.sh --target T --image I --src-tar F --out D --meta D [...]" >&2; exit 2; }
case "$target" in
  aarch64-unknown-linux-gnu) want_arch=arm64 ;;
  x86_64-unknown-linux-gnu) want_arch=amd64 ;;
  *) echo "not a Linux target: $target" >&2; exit 2 ;;
esac
command -v docker >/dev/null || { echo "docker is not installed" >&2; exit 3; }
arch=$(docker image inspect --format '{{.Architecture}}' "$image" 2>/dev/null) || {
  echo "image $image is not present locally (it is never pulled here). Build it with:" >&2
  echo "  docker build -t $image -f desktop/docker/Dockerfile desktop/docker" >&2
  exit 3; }
[[ "$arch" == "$want_arch" ]] || {
  echo "image $image is $arch, target $target needs $want_arch (no emulation here)" >&2; exit 3; }

mkdir -p "$out" "$meta"
out=$(cd "$out" && pwd); meta=$(cd "$meta" && pwd)
srctar=$(cd "$(dirname "$srctar")" && pwd)/$(basename "$srctar")
name="aeroforge-release-${target}-$$"
mounts=(-v "$srctar:/in/src.tar:ro" -v "$out:/out" -v "$meta:/meta")
args=(--target "$target" --out /out --meta /meta)
if [[ -n "${commit:-}" ]]; then args+=(--commit "$commit"); fi
if [[ -n "$dlcache" && -d "$dlcache" ]]; then
  mounts+=(-v "$(cd "$dlcache" && pwd):/in/dl:ro"); args+=(--dl-cache /in/dl)
fi
if [[ -n "$components" ]]; then
  [[ -f "$components" ]] || { echo "no components bundle at $components" >&2; exit 2; }
  mounts+=(-v "$(cd "$(dirname "$components")" && pwd)/$(basename "$components"):/in/components.tar:ro")
  args+=(--components-bundle /in/components.tar)
fi
if [[ $testkey == 1 ]]; then args+=(--test-key); fi

# Only the container this script started; --rm removes it on a normal exit.
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap 'cleanup; exit 130' INT TERM
# Runs as the image's own user (its toolchains live in that user's home). Docker Desktop maps the
# bind-mounted outputs to the host user.
docker run --rm --pull never --name "$name" -e APPIMAGE_EXTRACT_AND_RUN=1 \
  "${mounts[@]}" "$image" bash -c '
    set -euo pipefail
    src=$(mktemp -d /tmp/aeroforge-src.XXXXXX)
    tar -xf /in/src.tar -C "$src"
    cd "$src"
    exec bash scripts/release/build_target.sh "$@"
  ' build_target "${args[@]}"
