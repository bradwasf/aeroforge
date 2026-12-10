# Linux build environment for scripts/build_su2.sh and scripts/build_construct2d.sh (T22-05).
# Toolchain only: the solver sources are fetched and verified by the build scripts themselves,
# and the repository is mounted read-only. Base image pinned by digest (ubuntu:24.04, arm64
# manifest used 2026-12-10; for x86_64 hosts use the matching amd64 digest of the same tag).
#
#   docker build -t aeroforge-cfd-build:t22-05 -f scripts/docker/cfd-build.Dockerfile scripts/docker
#   docker run --rm --user "$(id -u):$(id -g)" -e HOME=/out/home -e AEROFORGE_TOOLS_DIR=/out \
#     -v "$PWD":/src:ro -v "$PWD/.tools/linux":/out aeroforge-cfd-build:t22-05 \
#     bash /src/scripts/build_su2.sh
FROM ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential gfortran make patch curl ca-certificates unzip bzip2 \
      python3 python3-venv zlib1g-dev pkg-config binutils time \
 && rm -rf /var/lib/apt/lists/*
