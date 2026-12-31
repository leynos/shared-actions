# install-tool

Install a pinned, digest-verified tool from this repository's tool manifest.

## Usage

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
- uses: ./.github/actions/install-tool
  with:
    tool: cargo-nextest
    version: 0.9.143
```

From another repository, reference it by commit SHA rather than by a moving
tag, so the action code cannot change without the reference changing:

```yaml
- uses: leynos/shared-actions/.github/actions/install-tool@<commit-sha>
  with:
    tool: cargo-nextest
    version: 0.9.143
```

Use `tool: actionlint` and `version: 1.7.12` on Linux, macOS or Windows (x64
and ARM64). An empty `version-lead` in the manifest means that the entire first
line of the version banner must equal the requested version.

## Inputs

| Name    | Type   | Default        | Description                                  | Required |
| ------- | ------ | -------------- | -------------------------------------------- | -------- |
| tool    | string |                | Manifest tool name, for example `sccache`    | yes      |
| version | string |                | Exact manifest version; there is no `latest` | yes      |
| bin-dir | string | `~/.cargo/bin` | Directory installed into and added to `PATH` | no       |

## Outputs

| Name       | Description                                                        |
| ---------- | ------------------------------------------------------------------ |
| path       | Absolute path of the installed binary, in the runner's native form |
| posix-path | The same path in POSIX form, for `bash` steps on Windows           |
| version    | Version installed, as named in the manifest                        |
| cache-hit  | `true` when the requested version was already installed            |

## What it installs, and what it will not

Only what [`.github/tool-manifest.toml`](../../tool-manifest.toml) lists, at a
version the caller names. There is no floating version and no lookup of a
latest release, because that is a network call in the critical path and a
dependency that changes underneath you: an unpinned lookup timed out on
shared-actions #440 and failed a job with
`Unable to locate executable file: undefined`, a red check with no step log
behind it.

A version that is not in the manifest fails closed, and says so, rather than
reaching for whatever is newest. Adding the version to the manifest is the fix;
making it float is not.

A target the tool publishes no archive for also fails closed, naming the
targets it does offer. Dylint is the live example: version 6.0.4 ships Linux
archives only, so a macOS or Windows lane gets a refusal here rather than a
confusing failure several steps later. Asked for upstream in
[trailofbits/dylint#2068](https://github.com/trailofbits/dylint/issues/2068).

## How a tool is verified

Three checks, in this order, each catching something the others cannot.

The **pinned digest** is the trust anchor. It was computed from an independent
download of the archive when the entry was written, not copied from an upstream
sidecar. Where a sidecar exists it was fetched and compared, and the entry
records the result in `sidecar-verified`: `true` when it agreed, `absent` when
upstream publishes none, `false` when one exists and could not be read. The
sidecar corroborates the pin's provenance and is never its source.

The archive is hashed by feeding it to `sha256sum` on **stdin**, never by file
name, because GNU `sha256sum` escapes its output line when the name contains a
backslash and a Windows path therefore produced a leading backslash that
rejected a correct archive.

The **member path** from the manifest says where the binary sits inside the
archive. Upstreams disagree: cargo-nextest and cargo-llvm-cov put it at the
root, while cargo-audit, dylint and sccache put it under one directory.
`--strip-components=1` is right for one shape and destroys the other.

The **installed binary** is asked its own version, on the cached path as well
as the fresh one. A digest proves the bytes arrived intact; only running it
proves the right thing is where the caller will look. The expectation is
`<binary> <version>`, except for a tool whose output has another shape: act
prints `act version 0.2.89`, so its entry records
`version-lead = "act version"` and the expected string is composed from the
lead and the version. One tool cannot be asked: `dylint-link` refuses every
argument unless `RUSTUP_TOOLCHAIN` is set, so its entry records that and the
action reports `install-tool.verify=unsupported` rather than passing a check it
never made.

The archive extractor is chosen by the asset's **extension**, never by probing
what `tar` resolves to. Git Bash puts MSYS GNU tar ahead of the system bsdtar
on Windows, and GNU tar cannot read a zip; choosing by capability is what broke
`install-whitaker` in #446. Supported extensions are `.tar.gz`, `.tgz`,
`.tar.xz` and `.zip`. A `.tar.xz` archive is extracted by the same code path as
`.tar.gz`, because both GNU tar and bsdtar detect xz compression from the
archive itself.

## Cache ownership

This action installs into `bin-dir` and **archives nothing**. A lane that wants
an installed tool to survive between jobs owns that cache step and its key, the
same division as `setup-rust` and its compiler output, and for the same reason:
one key with one writer, restored on pull requests and saved by one job on a
push to `main`.

The action does probe for what is already there. A second call in the same job,
or a call after a cache the caller restored, finds the exact version and skips
the download; that is what `cache-hit` reports. A binary of the right name and
the wrong version counts as a miss, not a hit.

## Managed and caller-owned sccache

Two patterns exist, and this action serves only the second.

- **Managed.** `setup-rust` installs sccache and also owns the backend, the
  `RUSTC_WRAPPER` export and the server (ADRs 0003 and 0005). A consumer that
  delegates to it, such as netsuke, needs nothing from `install-tool`.
- **Caller-owned.** A consumer that opts out (`use-sccache: 'false'`) and runs
  its own cache routing, wrapper and server still needs the executable. It
  installs just that with this action and keeps everything else:

  ```yaml
  - id: sccache
    uses: leynos/shared-actions/.github/actions/install-tool@<commit-sha>
    with:
      tool: sccache
      version: ${{ env.SCCACHE_VERSION }}
      bin-dir: ${{ github.workspace }}/.ci-tools
  - shell: bash
    env:
      SCCACHE_BIN: ${{ steps.sccache.outputs.path }}
    run: |
      printf 'RUSTC_WRAPPER=%s\n' "$SCCACHE_BIN" >> "$GITHUB_ENV"
  ```

  `RUSTC_WRAPPER` is read by Cargo, so it takes `outputs.path`, the native
  form: on Windows `outputs.posix-path` is `/d/...`, which Cargo and a later
  `pwsh` step cannot execute. Reserve `outputs.posix-path` for direct Bash use.
  Installation owns the executable only: `SCCACHE_*`, `RUSTC_WRAPPER`,
  credentials, server start-up and statistics stay with the caller.

The manifest pins sccache at 0.12.0 and 0.17.0, each resolved by exact version
and independently of the other. 0.12.0 covers Linux (musl) and Windows on both
architectures, and both macOS targets; the manifest has no Windows ARM64 entry
for 0.17.0, so asking for it fails before any download.

## Cache trust boundary

A warm call runs the installed binary's `--version` and nothing more, and only
when the manifest supplies `version-args`; for a tool that cannot be asked,
such as `dylint-link`, an existing executable is accepted without being run.
**That probe does not authenticate restored bytes**: a binary restored from a
cache that someone could write to answers `--version` however it was produced.
The digest check applies only to what this action downloads.

So a consumer that caches `bin-dir` must keep the cache in a trusted scope (the
restore on pull requests, the save on `main`), and must change the cache key
once when it first adopts this action, so that entries written by an earlier
installer are not restored and trusted. A key's schema generation (`v1` to
`v2`) is the lever. Unrelated caches, such as the compiler cache, keep their
own keys and are untouched.

## Replacing an installed binary

Where the manifest supplies `version-args`, the extracted binary is asked for
its version in staging, before it goes near `bin-dir`; a tool that cannot be
asked skips that probe and keeps the digest and member checks. It is then
installed through a temporary file beside the target and renamed into place. A
wrong digest, a missing member or a binary that fails its own version check
therefore leaves whatever was installed before exactly as it was. A failed
probe reports `install-tool.install=probe-failed`.

## Metrics

Each run emits bounded `metric` lines, to the log for a scraper and to the job
summary for a reader:

| Metric                          | Values                                                                                                                                           |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `install-tool.resolve`          | `ok`, `no-python`, `manifest-unreadable`, `unknown-tool`, `unknown-version`, `unsupported-runner`, `unsupported-target`, `unsupported-extension` |
| `install-tool.sidecar-verified` | `true`, `false`, `absent`                                                                                                                        |
| `install-tool.cache`            | `hit`, `hit-unverified`, `miss`, `stale`                                                                                                         |
| `install-tool.download`         | `ok`, `failed`                                                                                                                                   |
| `install-tool.digest`           | `verified`, `mismatch`                                                                                                                           |
| `install-tool.install`          | `ok`, `failed`, `missing-member`, `probe-failed`, `unsupported-extension`                                                                        |
| `install-tool.verify`           | `ok`, `mismatch`, `missing`, `unsupported`                                                                                                       |
| `install-tool.result`           | `installed`, `cached`                                                                                                                            |

Keep the names fixed and the values inside those sets. A value that varies with
the run gives the series unbounded cardinality and makes it useless to
aggregate.

## Adding or bumping a tool

Edit [`.github/tool-manifest.toml`](../../tool-manifest.toml). Download every
archive, compute its SHA-256, compare against the upstream sidecar where one
exists, and record the result in `sidecar-verified`. Never copy a digest out of
a sidecar without downloading the archive, because that records only that the
sidecar agrees with itself.

A new version is a new `[[tool]]` entry beside the old one, not an edit: the
resolver selects by exact version, and consumers pinned to the earlier one keep
working. Check every platform's asset rather than inferring it from the last
version (sccache 0.12.0 ships Windows ARM64 as a tarball only), and stop if a
sidecar disagrees with your own digest. Extend the real-install matrix in
`test-install-tool.yml` for the new version.

Run the installed binary once and read what `--version` actually prints. If it
is not `<binary> <version>` — act prints `act version 0.2.89` — record
`version-lead` with the words in front of the version, or verification will
fail on the runner and nowhere earlier.

## bin-dir

`bin-dir` must be absolute. A relative directory would make the `path` output
relative despite its name, and would resolve differently in a later step with
another working directory, so it is refused rather than resolved against a base
this action would have to choose.

On Windows the directory is added to `PATH` and published as `path` in native
form, because the runner and `pwsh` and `cmd` callers do not understand
`/c/...`. `posix-path` carries the POSIX form that a `bash` step wants.

## Release history

See [CHANGELOG.md](CHANGELOG.md).
