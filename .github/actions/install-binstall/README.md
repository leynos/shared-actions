# install-binstall

Install `cargo-binstall` from the pinned upstream installer, verified against a
SHA-256 digest this repository pins. This is the one route by which
shared-actions installs `cargo-binstall`: `setup-rust`, `install-nixie` and
`install-mdtablefix` run the same script
([`.github/scripts/install_binstall.sh`](../../scripts/install_binstall.sh)).

## Usage

```yaml
- uses: leynos/shared-actions/.github/actions/install-binstall@<commit-sha>
```

Reference it by commit SHA rather than by a moving tag. The runner needs `curl`,
`bash` and Cargo's home directory to be writable.

## Inputs

| Name  | Type   | Default | Description                                                            | Required |
| ----- | ------ | ------- | ---------------------------------------------------------------------- | -------- |
| force | string | `false` | Install the pinned version even when `cargo binstall -V` already works | no       |

## Outputs

| Name      | Description                                                     |
| --------- | --------------------------------------------------------------- |
| installed | `true` when this run installed it, `false` when one was present |
| version   | Version reported by `cargo binstall -V`                         |
| path      | Path of the `cargo-binstall` executable                         |

## Behaviour

The action probes with `cargo binstall -V`, which runs the subcommand rather
than looking it up with `command -v`: a Cargo subcommand shim can exist on
`PATH` and still be unusable (issue #420). A working `cargo-binstall` of any
version is left alone unless `force` is `true`.

Otherwise it downloads `install-from-binstall-release.sh` from the pinned
cargo-binstall tag over TLS, refuses to run it unless its SHA-256 equals the
pinned digest, runs it, puts `${CARGO_HOME:-$HOME/.cargo}/bin` on `PATH` and
`GITHUB_PATH`, and fails unless `cargo-binstall -V` reports the pinned version
(currently v1.24.0). The download is retried up to three times on any transfer
error, and the installer runs up to three times, because it downloads the
binary itself and gives up on a reset connection. To move the pin, change
`BINSTALL_VERSION` and `BINSTALL_SHA256` in the script together.
