# Linux Packages GitHub Action

Package Rust release artefacts into Linux distribution formats using nFPM.

The action installs `uv` (for inline Python dependencies) and the `nfpm`
command-line interface before invoking the reusable packaging helper shipped in
this repository. It supports Debian, RPM, Alpine, Arch, IPK and SRPM outputs
via nFPM.

## Inputs

| Name             | Type   | Default                    | Description                                                                                                                                                                                                                               | Required |
| ---------------- | ------ | -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| project-dir      | string | `.`                        | Directory containing the compiled binary, man pages and optional licence file.                                                                                                                                                            | no       |
| package-name     | string | _empty_                    | Package identifier written to the nFPM manifest. Defaults to `bin-name` when omitted.                                                                                                                                                     | no       |
| bin-name         | string | —                          | Name of the release binary to package.                                                                                                                                                                                                    | yes      |
| target           | string | `x86_64-unknown-linux-gnu` | Rust target triple used for the build.                                                                                                                                                                                                    | no       |
| version          | string | —                          | Version number recorded in the package metadata (for example `1.2.3`).                                                                                                                                                                    | yes      |
| formats          | string | `deb`                      | Comma-, space-, or newline-separated list of package formats (for example `deb,rpm` or a multi-line value).                                                                                                                               | no       |
| release          | string | _empty_                    | Package release or revision override. Uses the packaging helper default when omitted.                                                                                                                                                     | no       |
| arch             | string | _empty_                    | Override the nFPM/GOARCH architecture. Auto-detected from `target` when not set.                                                                                                                                                          | no       |
| maintainer       | string | _empty_                    | Maintainer entry for the generated package metadata.                                                                                                                                                                                      | no       |
| homepage         | string | _empty_                    | Homepage URL recorded in package metadata.                                                                                                                                                                                                | no       |
| license          | string | _empty_                    | Software licence declared in the package metadata.                                                                                                                                                                                        | no       |
| section          | string | _empty_                    | Package section/category used by Debian-based distributions.                                                                                                                                                                              | no       |
| description      | string | _empty_                    | Long description stored in the package metadata.                                                                                                                                                                                          | no       |
| man-paths        | string | _empty_                    | Comma-, space-, or newline-separated list of man page paths relative to `project-dir`.                                                                                                                                                    | no       |
| man-section      | string | _empty_                    | Default man section applied when a path lacks a suffix (for example `1`).                                                                                                                                                                 | no       |
| man-stage        | string | _empty_                    | Directory used to stage gzipped man pages before invoking nFPM.                                                                                                                                                                           | no       |
| additional-files | string | _empty_                    | Additional `source\|destination` mappings (one per line) installed in both package formats with the source's permission bits. Destinations must be absolute and must not collide with, contain, or be contained by another packaged path. | no       |
| binary-dir       | string | _empty_                    | Cargo `target` directory containing build artefacts.                                                                                                                                                                                      | no       |
| outdir           | string | _empty_                    | Directory where packages will be written.                                                                                                                                                                                                 | no       |
| config-path      | string | _empty_                    | Location to write the generated `nfpm.yaml` configuration.                                                                                                                                                                                | no       |
| deb-depends      | string | _empty_                    | Comma-, space-, or newline-separated Debian runtime dependencies (each entry becomes a separate dependency in the generated manifest).                                                                                                    | no       |
| rpm-depends      | string | _empty_                    | Comma-, space-, or newline-separated RPM runtime dependencies. Falls back to Debian deps when omitted.                                                                                                                                    | no       |

Before invoking sibling actions the composite mirrors the repository snapshot
that GitHub already downloaded for the action into a local `_self/` directory.
This guarantees that nested `./_self/.github/actions/*` references resolve to
the same commit without performing an additional network checkout. For private
repositories GitHub performs the initial download using the workflow’s
configured credentials; once the runner has the action payload this mirroring
step works without additional tokens. Local workflows that reference the action
via a relative path reuse the same mirroring logic, copying the repository
contents from the workspace instead of the runner cache.

## Outputs

None.

## Usage

```yaml
# Local usage (same repository)
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v4
- uses: ./.github/actions/linux-packages
  with:
    project-dir: rust-toy-app
    bin-name: rust-toy-app
    package-name: rust-toy-app
    target: x86_64-unknown-linux-gnu
    version: 1.2.3
    formats: deb,rpm
    man-paths: |
      dist/rust-toy-app_linux_amd64/rust-toy-app.1
    additional-files: |
      dist/rust-toy-app.bash|/usr/share/bash-completion/completions/rust-toy-app
      dist/_rust-toy-app|/usr/share/zsh/site-functions/_rust-toy-app

# Remote usage (after tagging this repo with v1)
- uses: leynos/shared-actions/.github/actions/linux-packages@v1
  with:
    project-dir: rust-toy-app
    bin-name: rust-toy-app
    package-name: rust-toy-app
    target: x86_64-unknown-linux-gnu
    version: 1.2.3
    formats: deb
```

The action assumes a release binary is already present at:

`<project-dir>/target/<target>/release/<bin-name>`

With the default `project-dir` of `.`, this resolves to
`./target/<target>/release/<bin-name>`. Any man pages referenced via
`man-paths` must exist relative to `project-dir`. List inputs such as `formats`,
`man-paths`, `deb-depends` and `rpm-depends` accept comma-, space- or
newline-separated values; when provided as a multi-line YAML string each line
is treated as a distinct entry.

The `additional-files` input accepts one `source|destination` mapping per line.
Sources may be relative to `project-dir` or absolute; sources and symlink
targets outside `project-dir` are allowed. A symlink to a regular file is
followed, while broken links and directories are rejected. Destinations must be
absolute, must name a file (a trailing slash or a final `.` or `..` component
is rejected), and must not collide with, contain, or be contained by another
packaged path. Destinations are lexically normalized before collision checks,
so internal `..` segments are folded. Additional files keep the source file's
permission bits. The generated manifest disables nFPM globbing, so every source
path is treated literally. A source that is itself a package output under
`outdir` is rejected before nFPM runs, so packaging cannot truncate or delete
the caller's file. The config path and man-page staging outputs are likewise
refused when they alias a packaged source.

## Release History

See [CHANGELOG](CHANGELOG.md).
