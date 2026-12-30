#!/usr/bin/env bash
# Run from any checkout. Keep each compiler failure separate from the controls.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p target
cargo --version --verbose
python3 --version

expect_failure() {
    local diagnostic=$1
    shift
    if "$@" > target/diagnostic.log 2>&1; then
        printf 'Unexpected success: %s\n' "$*" >&2
        return 1
    fi
    cat target/diagnostic.log
    grep -Fq -- "$diagnostic" target/diagnostic.log
}

cargo test --lib --locked --manifest-path sha2/Cargo.toml
cargo test --lib --locked --manifest-path sha2/Cargo.toml --features legacy
expect_failure LowerHex cargo check --locked --manifest-path sha2/Cargo.toml --features old-format
expect_failure 'trait bound' cargo check --locked --manifest-path sha2/Cargo.toml --features wrong-trait
mkdir -p target/obsolete/src
cp sha2/src/lib.rs target/obsolete/src/
cp sha2/Cargo.lock target/obsolete/
sed 's/default-features = false/features = ["std"]/' sha2/Cargo.toml > target/obsolete/Cargo.toml
expect_failure 'does not have that feature' cargo check --locked --manifest-path target/obsolete/Cargo.toml

cargo test --lib --locked --manifest-path pyo3-old/Cargo.toml
expect_failure 'version_str' cargo test --lib --locked --manifest-path pyo3-new/Cargo.toml
cargo test --lib --locked --manifest-path pyo3-new/Cargo.toml --features migrated
