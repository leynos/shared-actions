#!/usr/bin/env bash

# Install cargo-binstall from the one pinned, checksum-verified upstream
# installer. This is the only place in shared-actions that knows how, so
# setup-rust, install-binstall, install-nixie and install-mdtablefix all run
# this script and cannot drift apart.
#
# Environment:
#   BINSTALL_PROBE  `true` skips the install when `cargo binstall -V` already
#                   works (the probe runs the subcommand rather than looking it
#                   up with `command -v`, because a shim can exist on PATH and
#                   still be unusable; see issue #420). Anything else, or
#                   unset, always installs the pinned version.
#
# Outputs, written to GITHUB_OUTPUT when it is set: `installed` (`true` when
# this run installed it), `version` and `path`.

set -euo pipefail

# Keep BINSTALL_VERSION and BINSTALL_SHA256 in sync; update both together.
# To refresh the checksum:
#   curl -fsSL "$INSTALLER_URL" | shasum -a 256 | awk '{print $1}'
export BINSTALL_VERSION="v1.24.0"
BINSTALL_SHA256="d3a93702160e0ec03e2a4e996855db1f01adee801fb84a43add24e0877ef8eae"
INSTALLER_URL="https://raw.githubusercontent.com/cargo-bins/cargo-binstall/${BINSTALL_VERSION}/install-from-binstall-release.sh"

write_outputs() {
  local installed="$1" version="$2" path="$3"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then
    {
      printf 'installed=%s\n' "$installed"
      printf 'version=%s\n' "$version"
      printf 'path=%s\n' "$path"
    } >> "$GITHUB_OUTPUT"
  fi
}

if [ "${BINSTALL_PROBE:-}" = "true" ] && cargo binstall -V >/dev/null 2>&1; then
  present_version="$(cargo binstall -V)"
  # Cargo searches ${CARGO_HOME:-$HOME/.cargo}/bin first when that directory is
  # not on PATH, and follows PATH order when it is, so report the executable
  # Cargo would run.
  # Repeated and trailing slashes name the same directory, so squeeze them
  # before comparing.
  cargo_home_bin="$(printf '%s' "${CARGO_HOME:-$HOME/.cargo}/bin" | tr -s '/')"
  squeezed_path="$(printf '%s' ":$PATH:" | tr -s '/')"
  case "$squeezed_path" in
    *":$cargo_home_bin:"* | *":$cargo_home_bin/:"*) on_path=true ;;
    *) on_path=false ;;
  esac
  if [ "$on_path" = false ] && [ -x "$cargo_home_bin/cargo-binstall" ]; then
    present_path="$cargo_home_bin/cargo-binstall"
  else
    present_path="$(command -v cargo-binstall || true)"
    if [ -z "$present_path" ]; then
      present_path="$cargo_home_bin/cargo-binstall"
    fi
  fi
  echo "cargo-binstall ${present_version} already present; skipping install"
  write_outputs false "$present_version" "$present_path"
  exit 0
fi

# The upstream installer retries its own download with a plain `curl --retry`,
# which gives up at once when a connection is reset part-way. Rerun the
# installer instead, a bounded number of times: it is checksum-pinned, so a
# rerun can only repeat the same work.
run_installer() {
  local attempt=1 attempts=3
  until bash "$INSTALLER_PATH"; do
    if [ "$attempt" -ge "$attempts" ]; then
      echo "cargo-binstall installer failed after ${attempts} attempts" >&2
      return 1
    fi
    echo "cargo-binstall installer attempt ${attempt} of ${attempts} failed; retrying" >&2
    sleep "$((attempt * 2))"
    attempt=$((attempt + 1))
  done
}

INSTALLER_PATH="$(mktemp)"
trap 'rm -f "$INSTALLER_PATH"' EXIT
curl -fsSL --proto '=https' --tlsv1.2 \
  --retry 3 --retry-delay 2 --retry-all-errors \
  "$INSTALLER_URL" -o "$INSTALLER_PATH"
if [ ! -s "$INSTALLER_PATH" ]; then
  echo "cargo-binstall installer download failed or empty" >&2
  exit 1
fi
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL_SHA256="$(sha256sum "$INSTALLER_PATH" | awk '{print $1}')"
else
  ACTUAL_SHA256="$(shasum -a 256 "$INSTALLER_PATH" | awk '{print $1}')"
fi
if [ "$ACTUAL_SHA256" != "$BINSTALL_SHA256" ]; then
  echo "cargo-binstall install script checksum mismatch: $ACTUAL_SHA256" >&2
  exit 1
fi
# The upstream installer unpacks its Windows archive with a bare `unzip`, which
# the hosted Windows image's Git Bash lacks, and the checksum above pins that
# script, so it cannot be edited. Where the host has no `unzip`, give the
# installer one for this call only.
if command -v unzip >/dev/null 2>&1; then
  run_installer
else
  UNZIP_SHIM_DIR="$(mktemp -d)"
  trap 'rm -f "$INSTALLER_PATH"; rm -rf "$UNZIP_SHIM_DIR"' EXIT
  cp "$(dirname "${BASH_SOURCE[0]}")/unzip_shim.sh" "$UNZIP_SHIM_DIR/unzip"
  chmod +x "$UNZIP_SHIM_DIR/unzip"
  PATH="$UNZIP_SHIM_DIR:$PATH" run_installer
fi
# The cargo-binstall installer respects CARGO_HOME and writes cargo-binstall
# into ${CARGO_HOME:-$HOME/.cargo}/bin, so the same resolution gives us the
# absolute path to the freshly installed binary.
cargo_home_bin="${CARGO_HOME:-$HOME/.cargo}/bin"
echo "cargo-binstall: resolved cargo_home_bin=${cargo_home_bin}"
if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$cargo_home_bin" >> "$GITHUB_PATH"
  echo "cargo-binstall: appended ${cargo_home_bin} to GITHUB_PATH"
else
  echo "cargo-binstall: GITHUB_PATH not set; skipping GITHUB_PATH append"
fi
case ":$PATH:" in
  *":$cargo_home_bin:"*)
    echo "cargo-binstall: ${cargo_home_bin} already on PATH; skipping prepend"
    ;;
  *)
    export PATH="$cargo_home_bin:$PATH"
    echo "cargo-binstall: prepended ${cargo_home_bin} to PATH"
    ;;
esac
cargo_binstall="$cargo_home_bin/cargo-binstall"
binstall_ver="${BINSTALL_VERSION#v}"
if ! "$cargo_binstall" -V | grep -qF "$binstall_ver"; then
  echo "cargo-binstall version verification failed: expected $binstall_ver" >&2
  "$cargo_binstall" -V >&2
  exit 1
fi
echo "cargo-binstall $("$cargo_binstall" -V) verified"
write_outputs true "$("$cargo_binstall" -V)" "$cargo_binstall"
