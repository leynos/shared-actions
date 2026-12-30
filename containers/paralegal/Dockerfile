# Candidate only. Both stages require the approved isolated builder.
FROM docker.io/library/buildpack-deps@sha256:d58d31e7fb9803d0479ba69caa3e077e2653152ab179caa7f8dce7405d60a1d6 AS base
ENV PATH=/opt/bin:/opt/toolchain/bin:${PATH} \
    PARALEGAL_SYSROOT=/opt/toolchain \
    LD_LIBRARY_PATH=/opt/toolchain/lib \
    RUSTC=/opt/toolchain/bin/rustc \
    CARGO=/opt/toolchain/bin/cargo

FROM base AS builder
WORKDIR /build
COPY nightly.sha256 /opt/nightly.sha256
RUN set -eu; test "$(uname -m)" = x86_64; \
    while read -r hash archive; do \
        curl -fsSLo "$archive" "https://static.rust-lang.org/dist/2026-04-20/$archive"; \
        echo "$hash  $archive" | sha256sum -c -; \
        tar -xJf "$archive"; \
        "./${archive%.tar.xz}/install.sh" --prefix=/opt/toolchain --disable-ldconfig; \
        rm -rf "$archive" "${archive%.tar.xz}"; \
    done < /opt/nightly.sha256
RUN git init . && \
    git fetch --depth=1 https://github.com/leynos/paralegal.git 4f8e7587eef0a22e20fc669bc5a182d10c7e38fc && \
    git checkout --detach FETCH_HEAD && \
    git rev-parse HEAD > /opt/revision && \
    grep -Fx 4f8e7587eef0a22e20fc669bc5a182d10c7e38fc /opt/revision && \
    echo 'd141c1b03dc759342e399392f203d84d63a59d7a24267ed4eeb617189193a69b  Cargo.lock' > /opt/lock.sha256 && \
    sha256sum -c /opt/lock.sha256 && cargo fetch --locked
# The fork's Linux linker helper constructs this Rustup path unconditionally.
ENV RUSTUP_HOME=/rustup
ENV RUSTUP_TOOLCHAIN=nightly-2026-04-20-x86_64-unknown-linux-gnu
RUN mkdir -p "$RUSTUP_HOME/toolchains" && \
    ln -s "$PARALEGAL_SYSROOT" "$RUSTUP_HOME/toolchains/$RUSTUP_TOOLCHAIN" && \
    test "$(realpath -e "$RUSTUP_HOME/toolchains/$RUSTUP_TOOLCHAIN/lib")" = /opt/toolchain/lib
RUN --network=none cargo build --release --locked --offline -j 4 \
        -p cargo-paralegal-flow -p paralegal-flow && \
    mkdir /opt/bin && \
    install target/release/cargo-paralegal-flow target/release/paralegal-flow-impl /opt/bin/ && \
    ln -s cargo-paralegal-flow /opt/bin/paralegal-flow

FROM base
COPY --from=builder /opt /opt
COPY probe.sh /opt/probe.sh
ENV HOME=/work CARGO_HOME=/work/cargo CARGO_NET_OFFLINE=true
WORKDIR /work
USER 65532:65532
RUN --network=none /bin/sh /opt/probe.sh
CMD ["/bin/sh", "/opt/probe.sh"]
