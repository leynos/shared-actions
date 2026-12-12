# Changelog

## v1.0.0 (Unreleased)

- Add `install-binstall`, the single route that installs `cargo-binstall`:
  cargo-binstall v1.24.0 from its upstream installer, verified against a pinned
  SHA-256 digest, skipped when a working `cargo binstall -V` is already present
  unless `force` is `true`.
- Give the pinned upstream installer an `unzip` on hosts that lack one, such as
  the hosted Windows image's Git Bash. The shim unpacks with Windows bsdtar,
  then Python's `zipfile`, and is put on `PATH` for the installer call only.
