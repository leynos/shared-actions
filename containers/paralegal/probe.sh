#!/bin/sh
# Probe the actual driver, independently of the wrapper's version fast path.
set -eu
phase=identity
report_failure() {
    if [ "$1" -ne 0 ]; then
        printf 'Paralegal probe failed at %s (exit %s)\n' "$phase" "$1" >&2
    fi
}
trap 'report_failure "$?"' 0
test "$(id -u)" = 65532
test "$PARALEGAL_SYSROOT" = /opt/toolchain
test "$CARGO" = /opt/toolchain/bin/cargo
test "$RUSTC" = /opt/toolchain/bin/rustc
test "$(command -v cargo)" = "$CARGO"
test "$(command -v rustc)" = "$RUSTC"
phase=environment
test -z "${RUSTC_WRAPPER-}${RUSTC_WORKSPACE_WRAPPER-}${RUSTFLAGS-}${CARGO_ENCODED_RUSTFLAGS-}"
phase=revision
grep -Fx 4f8e7587eef0a22e20fc669bc5a182d10c7e38fc /opt/revision
phase=lockfile
grep -Fx 'd141c1b03dc759342e399392f203d84d63a59d7a24267ed4eeb617189193a69b  Cargo.lock' /opt/lock.sha256
cat /opt/nightly.sha256
phase=sysroot
sysroot=$(rustc --print sysroot)
printf 'sysroot=%s\n' "$sysroot"
test "$sysroot" = "$PARALEGAL_SYSROOT"
phase=cargo
cargo_version=$(cargo -vV)
printf '%s\n' "$cargo_version"
printf '%s\n' "$cargo_version" | grep -Fx 'cargo 0.98.0-nightly (7ecf0285e 2026-04-18)'
phase=rustc
compiler=$(rustc -vV)
printf '%s\n' "$compiler"
printf '%s\n' "$compiler" | grep -Fx 'commit-hash: e22c616e4e87914135c1db261a03e0437255335e'
printf '%s\n' "$compiler" | grep -Fx 'host: x86_64-unknown-linux-gnu'
phase=driver
driver=$(PARALEGAL_USE_REAL_RUSTC_VERSION=1 /opt/bin/paralegal-flow-impl -vV)
printf '%s\n' "$driver"
test "$driver" = "$compiler"
phase=libraries
libraries=$(ldd /opt/bin/paralegal-flow-impl)
printf '%s\n' "$libraries"
for library in librustc_driver libLLVM; do
    phase="$library"
    printf '%s\n' "$libraries" | awk -v prefix="$library" '
        index($1, prefix) == 1 {
            if (index($3, "/opt/toolchain/lib/") != 1) exit 1
            found = 1
        }
        END { if (!found) exit 1 }'
done
phase=shim
test "$(readlink -f /opt/bin/paralegal-flow)" = /opt/bin/cargo-paralegal-flow
/opt/bin/cargo-paralegal-flow --help >/dev/null
