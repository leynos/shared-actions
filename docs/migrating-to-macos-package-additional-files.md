# Migrating to `macos-package`'s `additional-files`

This guide covers the `additional-files` input that `macos-package` gains in
its next release. The change is additive: nothing changes for a caller that
does not pass the input. Read this to ship generated shell completions, or any
other extra payload file, inside the installer package.

## What changed

`macos-package` can now install files other than the binary, the optional
manual page, and the licence. Pass one `source|relative/destination` mapping
per line, relative to `install-prefix`:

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

A source with no destination, or an empty destination, installs beneath the
prefix under the supplied filename. Every source must be an existing regular
file. Every destination must be relative, name a file rather than a directory,
stay beneath the prefix, and avoid the binary, manual page, licence, and other
additional files. Collision checks follow the payload volume's filename rules,
so a case-only alias is rejected on a case-insensitive volume and a canonically
equivalent Unicode name is rejected on a normalization-insensitive volume.
Source permissions are preserved.

## What did not change

The `binary`, `manpage`, and `license-file` inputs keep their existing
behaviour and defaults. Callers that do not pass `additional-files` receive the
same package as before.

## How to migrate

Keep the existing packaging step and add the input. Delete nothing:

```yaml
- name: Package CLI for macOS
  uses: leynos/shared-actions/.github/actions/macos-package@<sha>
  with:
    name: mytool
    identifier: com.example.mytool
    binary: dist/mytool
    manpage: docs/mytool.1
    license-file: LICENSE
    additional-files: |
      dist/completions/mytool.bash|share/bash-completion/completions/mytool
```

Pin `macos-package` to a commit that includes `additional-files`. See the
[`macos-package` section of the users' guide](./users-guide.md#macos-package-action)
for the input's rules.
