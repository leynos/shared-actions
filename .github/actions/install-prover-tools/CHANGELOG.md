# Changelog

All notable changes to the `install-prover-tools` action will be documented in
this file.

## Unreleased

- Add Kani snapshot support: a consumer holding `tools/kani/snapshot.toml`
  installs Kani through `prover-tools kani snapshot install` and `check` (inputs
  `kani-snapshot` and `github-token`; outputs `kani-snapshot` and
  `kani-snapshot-pin`). Without a pin the action is unchanged.
- Allow Verus releases to use their bundled solver with `verus-bundles-z3`.
- Repin the default `rust-prover-tools` revision to `74b3faf3`, which installs
  the Kani 0.67.0 Linux x86_64 frontend from that repository's immutable
  `kani-frontend-0.67.0-r1` release instead of the quickinstall asset, and
  refuses a host with glibc older than 2.39 before it downloads anything.
- Repin the default `rust-prover-tools` revision to `0576ff63`, which carries
  the republished Kani 0.67.0 frontend digest (quickinstall replaced the asset
  in place on 2026-12-14).
- Add the action: install Kani, Verus and Z3 through a pinned
  `rust-prover-tools` revision (default `592558f7` at first release), cache the
  digest-checked archives, and verify them again on every use.
- Add the `cache` input; `false` skips the archive caches for a job whose cold
  install costs less than moving them.
