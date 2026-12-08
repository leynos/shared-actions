# Changelog

## v1.0.0 (Unreleased)

- Install cargo-binstall with shared-actions' one checksum-verified installer
  script (v1.24.0) instead of the upstream `cargo-bins/cargo-binstall` action.
- Prune interpreter-bound script environments restored by the calling workflow
  before installing Nixie through uv.
- Add pinned Nixie and Merman command-line interface (CLI) installation.
- Support the Windows/X64 Merman release and executable shims.
- Support Linux/ARM64 runners through Merman's `aarch64-unknown-linux-gnu`
  release.
- Default `merman-version` to `0.8.0`, the first stable release that publishes
  binaries for every supported target (the `0.7.0` default is replaced).
- Name the runner's glibc when an installed Merman binary does not run or
  report its version: the glibc floor differs by release (2.38 for 0.8.0 and
  0.12.2, 2.35 for 0.7.0, 0.10.0 and 0.11.0), so it is reported, not guessed.
- Install Merman with `cargo-binstall`, using only prebuilt binaries and exact
  version requirements. The default `0.8.0` pin publishes binaries for every
  supported target; unsupported versions and platforms, or a version without a
  compatible prebuilt release, fail closed instead of building from source.
- Verify a Merman install only by running the executable and confirming that it
  reports the requested version; it is no longer matched against pinned Secure
  Hash Algorithm 256-bit (SHA-256) archive digests.
- Keep Nixie and Python overrides, reconciling normally on a warm cache and
  forcing a reinstallation only to repair a missing Nixie executable shim.
- Reuse Merman only from its version-scoped cache path after confirming that
  the cached executable runs and reports the requested version.
- Authenticate `cargo-binstall`'s release lookup with the job token, scoped to
  that one command so no other child process inherits it.
- Expose the Merman and Nixie executable directories to later steps.
- Fail before installing Merman or Nixie when `uv` or Cargo is absent, naming
  the missing prerequisite.
