# Changelog

All notable changes to the `install-whitaker` action will be documented in this
file.

## v1.0.0 (Unreleased)

- The `ci-mode` asset check now reads the manifest the installer reads. From
  0.4.0 that is `manifest-<toolchain>-<target>.json`, named for the toolchain
  of the installer's Clippy snapshot; older installers still read
  `manifest-<target>.json`.
- Default to `whitaker-installer` 0.4.1. The 0.4.1 archive digests are pinned
  from the release assets, and `clippy-snapshots.tsv` maps 0.4.1 to the Clippy
  commit, Dylint release and toolchain in that tag's
  `installer/clippy-snapshot.toml` (unchanged from 0.2.12).
  `snapshot-digests.sha256` pins the bundle the 0.4.1 release published. The
  0.2.9 to 0.2.12 digests stay pinned. From 0.4.0 the installer takes its
  default toolchain from the snapshot manifest compiled into it, not from the
  cloned default branch, and reuses a Dylint driver restored from the cache
  instead of rebuilding it.
- Default to `whitaker-installer` 0.2.12 (whitaker issue #565). 0.2.12 prunes
  every staged lint library it was not asked for, by staged file name rather
  than by a compiled-in crate list, so a library for a crate it does not know
  can no longer sit beside the suite and make rustc reject the duplicate lint
  registration. It also checks that the prebuilt archive delivered each
  requested library. The 0.2.12 archive digests are pinned from the release
  assets, and `clippy-snapshots.tsv` maps 0.2.12 to the same Clippy snapshot as
  0.2.11. The 0.2.9, 0.2.10 and 0.2.11 digests stay pinned. The 0.2.12 release
  rebuilt the Clippy snapshot bundle for the same commit with different bytes,
  so `snapshot-digests.sha256` now keys each digest by installer version and
  asset name: 0.2.11 and 0.2.12 each pin the bundle their own release
  published, and a version with no line fails closed as unpinned.
- Consume Whitaker's reproducible Dylint bootstrap (installer 0.2.11, issue
  #650). Dylint 6.0.1 pinned Clippy to the mutable branch `master`, which Rust
  renamed, so every cold driver build failed. `installer-version` now defaults
  to 0.2.11 and the action provisions the Clippy snapshot bundle the release
  publishes: it downloads `whitaker-clippy-snapshot-<commit>.bundle` and its
  sidecar from the same release, verifies the bundle against the digest pinned
  in `snapshot-digests.sha256` (or the new `clippy-snapshot-sha256` input for
  an unpinned bundle) and against the sidecar, and hands it to the installer
  with `--clippy-snapshot-bundle`. A missing, unpinned, conflicting or
  mismatched snapshot fails the step; nothing falls back to public Clippy.
  `clippy-snapshots.tsv` records each release's Clippy commit, Dylint release
  and toolchain. A second cache holds the platform data root's
  `whitaker-bootstrap/` (snapshot, `bootstrap.json` and the driver built on
  first use), keyed by installer version, Dylint release, Clippy commit and
  toolchain. A restored bootstrap is never trusted: if its metadata or snapshot
  disagree with the pins, only that directory is wiped, with the reason logged,
  and re-provisioned. The installed `whitaker` wrapper (not bare
  `cargo dylint`) carries the bootstrap configuration to the driver build, and
  the action writes nothing to `GITHUB_ENV`. New outputs: `clippy-snapshot`,
  `driver-directory` and `bootstrap-cache-state`. `bootstrap-cache-salt` mixes
  caller text into the cache key, for a test that pairs a cold run with a warm
  one. The 0.2.9 and 0.2.10 digests stay pinned; those installers have no
  bootstrap and run as before.

- Default `installer-version` to 0.2.10 and pin its five release archive
  digests, computed from an independent download and cross-checked against the
  release sidecars. 0.2.10 updates the installer's managed checkout with a
  fetch and hard reset rather than `git pull`, which aborted on stale cached
  checkouts. 0.2.9 stays pinned and remains the floor.

- Enforce the estate's Whitaker install rule. The installer always receives
  `--no-source-fallback`, whatever `ci-mode` says, so a missing published lint
  library or Dylint tool archive fails before Cargo starts. The default
  `installer-version` is 0.2.9, the first release with that flag, and any
  version below it is refused. A non-empty `suite-version` is refused, because
  the lint suite is a rolling release and is never pinned. `allow-suite-pin` is
  removed. `ci-mode` now chooses only whether the published assets are checked
  before the installer runs. The output check that fails a reported source
  build stays as a backstop, and now runs in every mode. This supersedes the
  earlier `WHITAKER_NO_SOURCE_FALLBACK` environment control.

- Put the installer's tool directory (`~/.local/bin`, or `XDG_BIN_HOME`) on
  `PATH` for the installer and, through `GITHUB_PATH`, for later steps. The
  installer proves cargo-dylint by running `cargo dylint`, which finds its
  subcommand only on `PATH`; on Windows the directory was not there, so every
  run failed that proof and compiled cargo-dylint from source. The fallback
  went unseen because the installer reports it on stderr and the action read
  stdout alone. It now reads both streams, and `--no-source-fallback` turns the
  same gap into a failure.

- Add a `cranelift` input, off by default, that passes `--cranelift` so the
  installer adds `rustc-codegen-cranelift` to the lint suite's toolchain. A
  repository whose builds select Cranelift ran `whitaker-installer --cranelift`
  directly; the action is now the only permitted route, so it carries the flag.

- Refuse a silent source build. Whitaker republishes its rolling release on
  every merge, and the publish briefly left the tag without a complete asset
  set. A consumer landed in it: chutoro's install began in the same second a
  republish deleted the release, could not fetch
  `cargo-dylint-x86_64-unknown-linux-gnu-v6.0.1.tgz`, and built the Dylint
  tools from source instead. That build succeeded, so the run looked healthy
  while testing something else, more slowly.

  A new `ci-mode` input, on by default, checks the rolling assets this target
  needs before the installer runs, retrying five times over about thirty
  seconds because a republish takes six or seven, and failing with the URL if
  they are still absent. Afterwards it reads the installer's own output and
  records `whitaker-installer.suite-source=<prebuilt|source>`, failing the step
  on `source`. The resolved nightly is recorded as
  `whitaker-installer.suite-toolchain=<toolchain>`.

  `ci-mode` also rejects a non-empty `suite-version`, because a pin forces the
  source build the mode exists to prevent, unless `allow-suite-pin: true` makes
  that deliberate. Set `ci-mode: false` for local reproduction, where a source
  build is a legitimate choice.

- Expose `suite-version` and pass it to the installer, so a caller can pin the
  lint suite instead of taking whatever is at the Whitaker default branch tip.
  This action pinned the installer thoroughly and the lints not at all, and a
  caller reading its inputs would reasonably have believed otherwise:
  `pg-embed-setup-unpriv`'s lint gate was red from 2026-08-19 to 2026-09-04
  through exactly that, with the same installer version, the same toolchain and
  a different suite commit.

  A pin costs a source build, since prebuilt lint libraries are published only
  for the tip, and requires installer 0.2.8 or later. The default is unchanged,
  so nothing gets slower without asking. Each run reports
  `whitaker-installer.suite=<pinned-commit|pinned-mutable-ref|default-branch-tip>`,
  which makes an unpinned lane's exposure visible rather than silent. The
  pinned arm is split by mutability: a branch or a tag can advance without the
  caller changing a line, so reporting either as simply pinned would claim a
  protection the lane does not have.

  The default `installer-version` moves to 0.2.8, whose digests are pinned for
  all five targets, each computed from an independent download and
  cross-checked against the release sidecar.

- Run the action's Bash fragments from a file in the test harness, as a
  runner does, instead of passing them to `bash -c`. The two are not the same
  shell invocation: Bash 3.2, which macOS runners ship, replaces itself with
  the last command of a `bash -c` string when that command is external,
  discarding any `ERR` trap along with the shell. No fragment here ends in a
  bare external command today, so no assertion was wrong, but nothing kept it
  that way. The action's own behaviour is unchanged.
- Drop this action's private copy of the fragment harness in favour of the
  shared `composite_fragments` module, which carries that fix and two tests for
  it.

- Fix extraction of the Windows release asset on GitHub-hosted runners
  (#446). The extract step chose its extractor by probing what `tar` is, and on
  `windows-latest` the answer is GNU tar, which cannot read the `.zip` asset:
  the step's `shell: bash` is Git Bash, whose PATH puts MSYS2's tar ahead of
  the Windows system directory. The probe held only on runner images where
  `tar` happened to resolve to bsdtar. The extractor is now chosen by the
  resolved asset extension instead. A tarball still goes through `tar`, with the
  `--force-local` probe unchanged; a zip goes through the Windows system
  `tar.exe`, which is bsdtar and honours `--strip-components`, falling back to
  a Python extractor the action ships for a runner that has neither. An
  unrecognized extension now fails closed rather than falling through to `tar`.
  The action still never requires `unzip`, which some Windows images lack.

  The unit tests' `tar` shim previously unpacked zip archives itself, which
  made the harness's tar zip-capable and hid this for as long as it existed. It
  now refuses a zip exactly as GNU tar does, so the zip arm has to work for the
  Windows scenario to pass, and the `Test install-whitaker` workflow gained a
  `windows-latest` leg, which is the only place the real PATH ordering can be
  observed.

- Fix extraction on Windows runners. `RUNNER_TEMP` is a native path, so under
  Git Bash the staging directory arrives as `D:\a\_temp/...`, and GNU tar reads
  the colon as rmt's `host:path` syntax and tries to resolve the drive letter
  as a hostname. The staging path is now normalized to POSIX form with
  `cygpath -u` where it is first produced, so every later step receives it, and
  GNU tar is additionally passed `--force-local`. bsdtar, the bundled tar on
  Windows and macOS runners, rejects that flag, so it is only passed after a
  version probe identifies GNU tar.

- Fix digest verification on Windows runners. `sha256sum` escapes its output
  line when the file name contains a backslash or a newline, prefixing the line
  with a backslash, and Windows paths contain backslashes, so the verify step
  read `\<digest>` and rejected a correct archive. Digests are now computed
  from standard input, which keeps the file name out of the output entirely,
  and a digest read from a release sidecar has any leading backslash stripped.

- Add cached installation of the Whitaker Dylint suite
- Download and verify official prebuilt installer releases without a source
  build fallback
- Support caller-owned caches through `cache-provider: external`
- Cache the installed suite as well as the installer, keyed by `dylint.toml`
- Verify the installer archive against digests pinned in the action rather than
  the release's own `.sha256` sidecar, which a compromised release could forge
- Add the optional `installer-sha256` input for an asset the pinned manifest
  does not cover, and fail closed when neither anchor is available
- Give the pinned manifest precedence over `installer-sha256`, rejecting a
  supplied digest that disagrees with a pinned one
- Split the release lifecycle into explicit resolve, download, verify, extract,
  and install steps
- Extract both archive formats with `tar` rather than `unzip`, which is not
  present on every runner image
- Retry each release download with bounded connect and transfer timeouts, and
  record each transfer's outcome, HTTP status, size, duration, and attempt count
- Separate release resolution, which is now a pure query in
  `scripts/resolve-release.sh`, from the adapter step that captures its record
  and the publication step that writes outputs, metrics, and annotations
- Lower-case a supplied `installer-sha256` with `tr`, since macOS runners ship
  Bash 3.2, which has no `${var,,}` expansion
- Report an unsupported runner as a resolution record rather than a non-zero
  return, which `errtrace` turned into a spurious internal failure
- Reject an unsupported runner before considering a cached installer, so a
  cached installer cannot report success for a platform this action cannot
  install
- Propagate a failed read of the digest manifest or the version marker instead
  of treating it as an absent file, which would have fallen back to the
  caller's digest or reused an installer of unknown version
- Record the installed version beside the installer and reinstall when a cached
  installer was built for another version, which a caller-owned Cargo home
  would otherwise reuse indefinitely
- Report the digest outcome and trust-anchor source in the job summary
- Default `installer-version` to `0.2.7`
