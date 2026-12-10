# Migrating to `macos-package`'s `additional-files`

This guide covers the `additional-files` input added to the `macos-package`
action. It lets a caller install files such as generated shell completions
alongside the binary, licence and manual page, using one
`source|relative/destination` mapping per line relative to `install-prefix`.
Adopting it is optional: a caller that does not set the input is unchanged.

## Who should read this

Read this if a release job currently adds a completion, configuration or data
file to a macOS `.pkg` by hand after `macos-package` runs, or by
post-processing the generated archive. The action can now install those files
itself, from a single mapping list.

## Impact at a glance

| Priority           | Area          | What to do                                                                                                                              |
| ------------------ | ------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Optional           | Extra payload | Add one `source\|relative/destination` line per file to `additional-files`.                                                             |
| Required if called | Sources       | Build each source before the step and keep it outside the `.macos-package` staging paths (`pkgroot`, `build`, `Resources`, `dist.xml`). |
| Required if called | Destinations  | Use a relative destination that names a file, stays beneath the prefix, and avoids the built-in payload.                                |

_Table 1: Obligations when adopting `additional-files` in `macos-package`._

## 1. Add mappings to `additional-files`

No existing input changes. To install extra files, set `additional-files` on
the action step, with one `source|relative/destination` mapping per line. A
source with no destination, or an empty destination, installs beneath the
prefix under the supplied filename.

Every source must be an existing regular file outside the action's
`.macos-package` staging paths (`pkgroot`, `build`, `Resources`, and
`dist.xml`). Every destination must be relative, name a file rather than a
directory, stay beneath the prefix, and avoid the binary, manual page, licence,
and other additional files. Collision checks follow the payload volume's
filename rules, so a case-only alias is rejected on a case-insensitive volume
and a canonically equivalent Unicode name is rejected on a
normalization-insensitive volume. Source permissions are preserved.

Before, the packaging step carries only the built-in payload:

<!-- tested-example: macos-package-additional-files-before -->

```yaml
- uses: leynos/shared-actions/.github/actions/macos-package@<sha>
  with:
    name: mytool
    identifier: com.example.mytool
    binary: dist/mytool
```

After, add the completion mappings:

<!-- tested-example: macos-package-additional-files-after -->

```yaml
- uses: leynos/shared-actions/.github/actions/macos-package@<sha>
  with:
    name: mytool
    identifier: com.example.mytool
    binary: dist/mytool
    additional-files: |
      dist/completions/mytool.bash|share/bash-completion/completions/mytool
      dist/completions/_mytool|share/zsh/site-functions/_mytool
      dist/completions/mytool.fish|share/fish/vendor_completions.d/mytool.fish
```

Pin `macos-package` to a commit that includes `additional-files`. The action
README carries the same example, and the
[`macos-package` section of the users' guide](./users-guide.md#macos-package-action)
summarizes the input.

## What does not need to change

The `binary`, `manpage`, and `license-file` inputs keep their existing
behaviour and defaults. A caller that leaves `additional-files` at its empty
default receives the same package as before. No other input or output of
`macos-package` changes, and the action's invocation and pinning need no other
change.

## Migration checklist

- [ ] Identify the files a release job currently adds to the macOS package
      outside `macos-package`.
- [ ] Add one `source|relative/destination` mapping per file to
      `additional-files`.
- [ ] Confirm each source is a regular file outside `.macos-package`.
- [ ] Confirm each destination is relative, names a file, stays beneath the
      prefix, and does not nest with a built-in payload path.
- [ ] Build the package and inspect its payload for the new files.
- [ ] Remove the step that added those files by hand.

## Common errors and fixes

- **Error:** `Additional file source not found: <path>`
  - **Fix:** Build or generate the source before the packaging step runs, and
    check the path relative to the workspace.
- **Error:** `Additional file source is a directory: <path>`
  - **Fix:** Point the mapping at a regular file. Directories are not packaged
    recursively; list each file separately.
- **Error:** `Additional file source must be outside the action staging
  paths: <path>`
  - **Fix:** Move the source out of `.macos-package`, whose `pkgroot`,
    `build` and `Resources` directories and `dist.xml` file are cleared
    before staging.
- **Error:** `Additional file destination must be relative to the install
  prefix: '<destination>'`
  - **Fix:** Drop the leading slash. Destinations are relative to
    `install-prefix`.
- **Error:** `Additional file destination must include a filename, not just a
  directory: '<destination>'`
  - **Fix:** Name the installed file after the final slash. A trailing slash,
    or a final `.` or `..`, names no file.
- **Error:** `Additional file destination escapes the install prefix:
  '<destination>'`
  - **Fix:** Remove `..` segments that climb out of the prefix.
- **Error:** `Duplicate additional file destination <first> and <second>`
  - **Fix:** Give each mapping a distinct destination. Destinations are
    normalized before the check, so compare the folded paths as well.
- **Error:** `Additional file destination <destination> collides with the
  binary|manpage|licence at <path>`
  - **Fix:** Choose a destination that neither equals nor nests with a
    built-in payload path.
- **Error:** `Additional file destination conflicts with another additional
  file: <first> and <second>`
  - **Fix:** Choose destinations that do not contain one another.
- **Error:** `Could not probe volume semantics in <directory>: <reason>`
  - **Fix:** Ensure the workspace's `.macos-package` directory can be written
    and removed by the runner.

## Release scope

The `macos-package` action has no published release that contains
`additional-files`; its changelog records the input under `[Unreleased]`. The
repository style guide names a migration guide for one release transition,
`docs/v<major>-<minor>-<patch>-migration-guide.md`, and titles it with both
endpoints.

No previous release carries this input, and inventing a target version would
fabricate one. This guide therefore keeps the subject-based filename that the
repository's other unreleased migration guides use, and it describes the
behaviour that the next tagged release will ship. Rename and retitle it to the
version pair once that release is cut.
