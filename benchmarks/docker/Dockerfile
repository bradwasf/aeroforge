# syntax=docker/dockerfile:1
# Tier-emulation image for the AeroForge benchmark harness (benchmarks/aeroforge_bench/tiers.py).
# Linux arm64 on Apple Silicon Docker Desktop. No secrets; everything is public toolchains.
# Build context: repository root (see Dockerfile.dockerignore next to this file).
FROM python:3.13-slim

ARG RUST_TOOLCHAIN=1.100.1
ARG UV_VERSION=0.13.12

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

ENV RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo PATH=/opt/cargo/bin:$PATH \
    RUSTUP_TOOLCHAIN=${RUST_TOOLCHAIN}
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
    | sh -s -- -y --profile minimal --default-toolchain ${RUST_TOOLCHAIN} --no-modify-path
RUN pip install --no-cache-dir "uv==${UV_VERSION}"

WORKDIR /src
COPY . /src
ENV CARGO_BUILD_JOBS=4 UV_PROJECT_ENVIRONMENT=/src/.venv UV_PYTHON=/usr/local/bin/python3.13 \
    UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
# Image build is set-up, not measurement: fetch crates, create the venv (builds the extension),
# build the kernel probe and precompile the Rust tests. Tier runs re-build from clean where timed.
RUN cargo fetch --locked \
 && uv sync --locked \
 && cargo build --release --locked -p aeroforge-bench -j 4 \
 && cargo test --workspace --locked --no-run -j 4

ENV PYTHONPATH=/src/benchmarks AEROFORGE_BENCH_CONTAINER=docker \
    AEROFORGE_BENCH_BIN=/src/target/release/aeroforge-bench
ENTRYPOINT ["/src/.venv/bin/python", "-m", "aeroforge_bench"]
