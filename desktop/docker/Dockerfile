# Linux test environment for the desktop shell (docs/design/desktop-updater.md §6.3).
# Ubuntu 22.04 (glibc 2.35) = the Linux release baseline (the local Linux release build). The stated
# minimum is glibc 2.38 (desktop/platform-minimums.json, the highest floor measured on what we
# ship); the build host is the newest maintained Ubuntu LTS that is not newer than that floor
# (24.04 has 2.39; no maintained image has exactly 2.38). The run-tests.sh "OS floor" stage
# measures the deb against the minimum (the rpm carries the same files; no AppImage is built). Test use only; nothing is published.
#   docker build -t aeroforge-desktop-linux-test -f desktop/docker/Dockerfile desktop/docker
#   git archive HEAD | docker run --rm -i aeroforge-desktop-linux-test /usr/local/bin/run-tests.sh
FROM ubuntu:22.04

ARG RUST_TOOLCHAIN=1.100.1
ARG UV_VERSION=0.13.12
ARG NODE_VERSION=24.22.2
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 DO_NOT_TRACK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl file git pkg-config xz-utils \
      libwebkit2gtk-4.1-dev libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev \
      gfortran make patch \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m tester
USER tester
WORKDIR /home/tester
ENV PATH=/home/tester/.cargo/bin:/home/tester/.local/bin:/home/tester/node/bin:$PATH

# Rust (rustup verifies the toolchain's checksums), the pinned toolchain only
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o rustup-init.sh \
    && sh rustup-init.sh -y --profile minimal --default-toolchain ${RUST_TOOLCHAIN} -c rustfmt,clippy \
    && rm rustup-init.sh
# uv (standalone installer for the pinned version)
RUN curl -LsSf https://astral.sh/uv/${UV_VERSION}/install.sh -o uv-install.sh \
    && UV_NO_MODIFY_PATH=1 sh uv-install.sh && rm uv-install.sh
# Node from nodejs.org, checked against its SHASUMS256
RUN arch=$(uname -m | sed 's/x86_64/x64/;s/aarch64/arm64/') \
    && f=node-v${NODE_VERSION}-linux-${arch}.tar.xz \
    && curl -fsSLO https://nodejs.org/dist/v${NODE_VERSION}/$f \
    && curl -fsSL https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt | grep " $f\$" | sha256sum -c - \
    && mkdir node && tar -xJf $f -C node --strip-components=1 && rm $f

COPY --chown=tester run-tests.sh /usr/local/bin/run-tests.sh
