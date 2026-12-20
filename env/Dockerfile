# x86-64 Linux build environment for Rattle. On Apple silicon it runs under Rosetta.
FROM --platform=linux/amd64 debian:bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential git curl ca-certificates \
        python3 python3-pil \
        xz-utils zstd unzip zip file less procps time patch \
    && rm -rf /var/lib/apt/lists/*

# The Rattle README asks for Bazelisk installed as `bazel`.
RUN curl -fsSL -o /usr/local/bin/bazel \
        https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64 \
    && chmod +x /usr/local/bin/bazel

# Everything that must survive (checkout, compiler, caches, rustup) lives in the /work volume.
RUN useradd --create-home --uid 1000 --shell /bin/bash dev \
    && mkdir -p /work /proj && chown dev:dev /work /proj
USER dev
ENV HOME=/work/home \
    RUSTUP_HOME=/work/home/.rustup \
    CARGO_HOME=/work/home/.cargo \
    PATH=/work/home/.cargo/bin:/usr/local/bin:/usr/bin:/bin
WORKDIR /work
CMD ["sleep", "infinity"]
