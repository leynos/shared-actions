# Migration guide: v1.2.2 to v1.2.3

This guide covers one step: v1.2.2 to v1.2.3, the release in which the
`install-nixie` action's default `merman-version` moves from `0.7.0` to
`0.8.0`. The release number is a working name; the user decides the number when
the release is cut, and this file is renamed to match.

## Who should read this

Read this if a workflow uses
`leynos/shared-actions/.github/actions/install-nixie` and leaves
`merman-version` unset, or if it runs the action on a Linux runner older than
Ubuntu 24.04. A caller that sets `merman-version` explicitly sees no change.

## Impact at a glance

| Priority           | Area                   | What to do                                                                           |
| ------------------ | ---------------------- | ------------------------------------------------------------------------------------ |
| Required if called | Default Merman release | Check the repository's `make nixie` target against Merman 0.8.0, or pin `0.7.0`      |
| Required if called | Linux glibc floor      | Run on Ubuntu 24.04 (glibc 2.38) or pin a release that needs glibc 2.35              |
| Review if called   | Linux/ARM64 runners    | Do not pin `0.7.0` on ARM64: it publishes no `aarch64-unknown-linux-gnu` archive     |
| Recommended        | Failed version probe   | Read the glibc the error names when the installed binary does not report its version |

_Table 1: Obligations when moving from v1.2.2 to v1.2.3 for install-nixie._

## 1. The default moves to Merman 0.8.0

Before, a caller that does not pass `merman-version` installs `0.7.0`. After,
it installs `0.8.0`, the first stable release that publishes binaries for every
supported target. The Merman command-line interface differs between the two:
the markdown export of `0.7.0` is refused by `0.8.0` when the artefacts
directory lies outside the input's directory, so a Makefile that exports
Mermaid diagrams should call `merman-cli batch` with an output directory per
file.

To keep the old behaviour, pin it:

```yaml
- uses: leynos/shared-actions/.github/actions/install-nixie@<pinned-sha>
  with:
    merman-version: "0.7.0"
```

## 2. The glibc floor of the Linux binaries

The Linux Merman binaries link against the glibc of the machine that built them:

| Release               | glibc floor | Runner that satisfies it |
| --------------------- | ----------- | ------------------------ |
| 0.7.0, 0.10.0, 0.11.0 | 2.35        | Ubuntu 22.04 or newer    |
| 0.8.0, 0.9.4, 0.12.2  | 2.38        | Ubuntu 24.04 or newer    |

_Table 2: glibc floors read from the published `x86_64` Linux archives; 0.8.0
was checked for `aarch64` as well._

The floor follows no version order, so the action does not gate on it. When the
installed binary fails its version probe, the error names the runner's glibc,
and adds advice when that glibc is below 2.38. On an Ubuntu 22.04 runner, move
the job to Ubuntu 24.04 or pin a release that needs glibc 2.35.

## 3. Linux/ARM64 runners

`0.7.0` publishes only an `x86_64` Linux archive. An ARM64 job that pinned
`0.7.0` to avoid the glibc floor would fail to find a binary, and the action
never compiles from source. Use an Ubuntu 24.04 ARM64 runner with the default.

## What does not need to change

- A caller that sets `merman-version` explicitly.
- A job on an Ubuntu 24.04 runner whose Makefile already works with `0.8.0`.
- `nixie-version` and `python-version`, whose defaults are unchanged.

## Migration checklist

- [ ] List the workflows that call `install-nixie` without `merman-version`.
- [ ] Confirm each runs on Ubuntu 24.04 or newer, or pin a glibc 2.35 release.
- [ ] Run the repository's Mermaid check against Merman 0.8.0.
- [ ] Re-pin `install-nixie` to the release commit.

## Common errors and fixes

| Symptom                                                                         | Cause                                  | Fix                                                  |
| ------------------------------------------------------------------------------- | -------------------------------------- | ---------------------------------------------------- |
| `installed merman-cli did not report requested version` plus a glibc below 2.38 | The 0.8.0 binary needs glibc 2.38      | Use an Ubuntu 24.04 runner, or pin `0.7.0` on x86_64 |
| `Merman binary installation failed` on Linux/ARM64 with `0.7.0`                 | No `aarch64-unknown-linux-gnu` archive | Use the default `0.8.0` on an Ubuntu 24.04 runner    |
