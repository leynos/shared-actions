# Changelog

All notable changes to this action will be documented in this file.

The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- Install actionlint 1.7.12 on Linux, macOS and Windows for x64 and ARM64.

### Added

- Pin sccache 0.12.0 beside 0.17.0 for Linux and Windows on x86_64 and ARM64,
  and both macOS targets, each digest computed from an independent download and
  cross-checked against Mozilla's sidecar. Resolve Windows ARM64
  (`aarch64-pc-windows-msvc`); 0.17.0 has no such row and fails before any
  download. Document caller-owned installation, the pin update procedure and
  the cache trust boundary, and run real cold and warm installs of 0.12.0 on
  GitHub-hosted Linux and Windows runners of both architectures.

- Install a pinned, digest-verified tool from `.github/tool-manifest.toml`.
  The manifest carries one entry per tool, version and target triple, with the
  archive URL, its SHA-256, the path of the binary inside it, and
  `sidecar-verified`, recording whether an upstream sidecar corroborated the
  digest: `true` when it agreed, `absent` when upstream publishes none, `false`
  when one exists and could not be read. The pinned digest, computed from an
  independent download, is the trust anchor either way.

  Seeded with cargo-audit 0.22.2, cargo-nextest 0.9.143, cargo-llvm-cov 0.9.0,
  cargo-dylint and dylint-link 6.0.4, and sccache 0.17.0, across five targets.

  `version` is required and must name a manifest entry. There is no floating
  version and no lookup of a latest release: that is a network call in the
  critical path and a dependency that changes underneath you, which failed a
  job on PR #440 with `Unable to locate executable file: undefined`.

  The URL is recorded rather than derived from the triple, because asset naming
  does not follow it; sccache ships musl archives for every Linux target and
  cargo-nextest ships one universal archive for both Apple targets. The member
  path is recorded because upstreams disagree about whether the binary sits at
  the archive root or under one directory, and `--strip-components=1` is right
  for one shape and destroys the other.

  Verification is the pinned digest, then the member, then the installed
  binary's own version, which is asked on the cached path as well as the fresh
  one. `dylint-link` cannot be asked, because it refuses every argument without
  `RUSTUP_TOOLCHAIN`, so its entry says so and the run reports
  `install-tool.verify=unsupported` rather than claiming a check it did not
  make.

  Two limits are recorded in the manifest rather than left to be discovered.
  cargo-audit and cargo-llvm-cov publish no digest sidecars at all, so those
  pins carry `sidecar-verified = "absent"` and have no upstream cross-check.
  Dylint 6.0.4 ships Linux archives only, so macOS and Windows fail closed with
  the targets it does offer, asked for upstream in trailofbits/dylint#2068.
  Both are tracked in issue #450, and each has a test asserting it is still the
  case, so the day upstream changes, someone is told.

  The archive is hashed from stdin rather than by file name, because GNU
  `sha256sum` escapes its output line for a name containing a backslash and a
  Windows path therefore rejected a correct archive (#432). The extractor is
  chosen by asset extension and never by probing what `tar` resolves to, since
  Git Bash puts MSYS GNU tar ahead of the system bsdtar that can read a zip
  (#446). Every fragment is Bash 3.2 safe and none relies on an `ERR` trap, so
  each terminal path emits its own bounded metric.

  The action installs into `bin-dir` and archives nothing; a lane that wants an
  installed tool to survive between jobs owns that cache step and its key.

- Extract `.tar.xz` archives, joining the existing `.tar.gz` extraction arm
  rather than gaining a separate one. Both GNU tar and bsdtar detect xz
  compression from the archive itself, the same property the `.tar.gz` arm
  already relied on for gzip, so no new extraction code was needed.

### Changed

- Where the manifest supplies `version-args`, ask the extracted binary for its
  version in staging, and install it through a temporary file and a rename, so
  a failed install no longer replaces a binary that was already in place. A new
  `install-tool.install=probe-failed` value reports it.

### Fixed

- Verify tools whose version output is not `<binary> <version>`. The expected
  string was always composed that way, so act — which prints
  `act version 0.2.89` — could never match, and the act-workflows job failed at
  the install step before the lane ran (#583, #516). A manifest entry may now
  record `version-lead`, the words the tool puts in front of the version, and
  the expected string becomes `<lead> <version>`; act's entry does. The default
  composition is unchanged for every other tool, which matters because
  generate-coverage and ratchet-coverage compare the string with `==` rather
  than as a substring.
