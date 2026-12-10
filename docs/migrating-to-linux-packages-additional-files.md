# Migrating to `additional-files` in `linux-packages`

This guide covers the `additional-files` input added to the `linux-packages`
action. It lets a caller install files such as generated shell completions
alongside the binary, licence and man pages, using one `source|destination`
mapping per line. Adopting it is optional: a caller that does not set the input
is unchanged.

## Who should read this

Read this if a release job currently packages a completion, configuration or
data file by hand after `linux-packages` runs, or by post-processing the
generated `.deb` and `.rpm` artefacts. The action can now install those files
itself, in every requested format, from a single mapping list.

## Impact at a glance

| Priority           | Area          | What to do                                                                                              |
| ------------------ | ------------- | ------------------------------------------------------------------------------------------------------- |
| Optional           | Extra payload | Add one `source\|destination` line per file to `additional-files`.                                      |
| Required if called | Destinations  | Give each mapped file an absolute path that neither contains nor is contained by another packaged path. |

_Table 1: Obligations when adopting `additional-files` in `linux-packages`._

## 1. Add mappings to `additional-files`

No existing input changes. To install extra files, set `additional-files` on
the action step, with one `source|destination` mapping per line. For example,
the value `dist/toy.bash|/usr/share/bash-completion/completions/toy` installs
the completion at that absolute path in every package format the step builds.

Sources may be relative to `project-dir` or absolute, and sources outside
`project-dir` are allowed. A symlink to a regular file is followed, while a
broken link or a directory is rejected. Destinations must be absolute, must
name a file, and must not collide with, contain, or be contained by another
packaged path. Destinations are lexically normalized before the collision
check, so `..` segments are folded rather than rejected. Each installed file
keeps the permission bits of its source, including setuid, setgid and sticky
bits. The action disables nFPM globbing, so every source path is taken
literally.

The [action README](../.github/actions/linux-packages/README.md) carries a
runnable multiline example that installs bash and zsh completions. The
[user's guide](users-guide.md#installing-additional-files) summarizes the input
alongside the action's other options.

## What does not need to change

A caller that leaves `additional-files` at its empty default produces the same
packages as before. The binary, licence and man-page entries are unchanged, and
their destinations remain reserved, so an additional file cannot overwrite
them. No other input or output of `linux-packages` changes. No migration step
is required, and nothing about the action's invocation or pinning needs to move.

Man-page staging and additional files are checked against one another. When a
man page would be gzipped to the same path as an additional source, the run
fails before nFPM is invoked rather than overwriting the source. That guard
applies only when both features are in use.

An additional source that is itself a package output under `outdir` (a direct
child with the extension of a requested format) is rejected before nFPM runs,
so packaging cannot truncate or delete the caller's file. The config path is
refused when it aliases a packaged source.

## Migration checklist

- [ ] Identify files that a release job currently adds outside
      `linux-packages`.
- [ ] Add one `source|destination` mapping per file to `additional-files`.
- [ ] Confirm each destination is absolute, names a file, and does not nest
      with another packaged path.
- [ ] Build each requested format and inspect the payload for the new files.
- [ ] Remove the step that added those files by hand.

## Common errors and fixes

- **Error:** `invalid additional file '<spec>': expected 'source|destination'`
  - **Fix:** Add the missing `|` separator. Each line must name one source and
    one destination.
- **Error:** `invalid additional file '<spec>': destination must be absolute`
  - **Fix:** Start the destination with `/`. A relative destination would land
    wherever nFPM resolves it, so it is rejected.
- **Error:** `invalid additional file '<spec>': destination must name a file`
  - **Fix:** Name the installed file after the final slash. A bare `/` or a
    final `.` or `..` component names no file.
- **Error:** `invalid additional file '<spec>': destination must not end with
  '/'`
  - **Fix:** Drop the trailing slash and name the installed file.
- **Error:** `invalid additional file '<spec>': destination must not start with
  '//'`
  - **Fix:** Use a single leading slash. Choose one absolute path.
- **Error:** `additional file source not found for '<spec>': <path>`
  - **Fix:** Build or generate the source before the packaging step runs, and
    check the path relative to `project-dir`.
- **Error:** `additional file source is not a regular file for '<spec>': <path>`
  - **Fix:** Point the mapping at a regular file. A directory is not packaged
    recursively; list each file separately.
- **Error:** `additional file destination collides with existing package
  content for '<spec>': <destination>`
  - **Fix:** Choose a path that is neither equal to, nor a parent or child of,
    another packaged path. Destinations are normalized before the check, so
    compare the folded path as well.
- **Error:** `man-page staging output is also an additional source: <path>`
  - **Fix:** Move the additional source out of the man staging directory, or
    rename it so it does not match a man page's staged `.gz` path.
- **Error:** `package output collides with a packaged source: <path>`
  - **Fix:** Move the source out of `outdir`, or rename it so it does not use
    a requested package format's extension.

## Release scope

The `linux-packages` action has no published release: no `linux-packages-v*`
tag exists yet, and its changelog still records the action's initial release as
unreleased. The repository style guide names a migration guide for one release
transition, `docs/v<major>-<minor>-<patch>-migration-guide.md`, and titles it
with both endpoints.

No previous release exists to name, and inventing a target version would
fabricate one. This guide therefore keeps the subject-based filename that the
repository's other migration guides use, and it describes the behaviour that
the first tagged release will ship. Rename and retitle it to the version pair
once that release is cut.
