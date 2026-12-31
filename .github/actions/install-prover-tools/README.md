# Install prover tools

Install Kani, Verus and Z3 through `leynos/rust-prover-tools`, pinned by full
commit SHA, so a consumer keeps no installer script, no copied install step and
no cache plumbing of its own.

```yaml
- uses: leynos/shared-actions/.github/actions/install-prover-tools@<sha>
  with:
    tools: kani verus
    runner-image: ubuntu2404
```

The action installs and caches. It does not run proofs: a consumer's Makefile
keeps thin targets that call `prover-tools kani exec` or
`prover-tools verus run`, so the proof invocation stays beside the code it
proves.

## Inputs

| Input               | Default           | Meaning                                                     |
| ------------------- | ----------------- | ----------------------------------------------------------- |
| `tools`             | required          | Any of `kani`, `verus`, `z3`; `verus` adds `z3` by default. |
| `verus-bundles-z3`  | `false`           | Skip implicit Z3 installation for Verus.                    |
| `prover-tools-sha`  | `74b3faf3…`       | Full 40-character SHA; a tag or branch is refused.          |
| `repo-root`         | `.`               | Where `tools/*/VERSION` are read and `.verus` lives.        |
| `runner-image`      | required          | Image label, carried in the cache key.                      |
| `cache`             | `true`            | `false` restores and saves no cache.                        |
| `kani-install-dir`  | `$CARGO_HOME/bin` | Where `cargo-kani` and `kani` land; put on `PATH`.          |
| `verus-install-dir` | `.verus`          | Parent of the version-named Verus directory.                |
| `z3-install-dir`    | `.verus/z3`       | Z3 binary directory.                                        |
| `kani-snapshot`     | `auto`            | `auto`, `true` or `false`; see Kani snapshots.              |
| `github-token`      | `github.token`    | For `gh`, in the snapshot install step only.                |

A relative install directory is read from `repo-root`, as the tool reads it,
not from the job's working directory.

## glibc floor for the default Kani install

The legacy Kani install, used when no snapshot pin applies, installs the 0.67.0
Linux x86_64 frontend from `rust-prover-tools`' own release. It needs glibc
2.39 or newer. Before it downloads anything, the installer refuses a glibc
below 2.39, musl, and a host whose C library cannot be identified, with an
error that names the required and detected versions and `--compile`. Select a
runner with glibc 2.39 or newer, such as `ubuntu-24.04` or `ubuntu-latest`, for
this path.

Outputs: `verus-bin`, `z3-path` (for `VERUS_Z3_PATH`), `cache-hit`,
`kani-snapshot` and `kani-snapshot-pin`.

For a Verus release with its own solver, set `verus-bundles-z3: 'true'` and
`tools: verus`. The action skips the separate Z3 cache and install and leaves
`z3-path` empty. Leave `VERUS_Z3_PATH` unset so Verus uses its bundled solver.
An explicit `z3` in `tools` still requests the separate solver.

## Kani snapshots

A consumer that holds `tools/kani/snapshot.toml` gets Kani from the pinned
snapshot instead of the legacy release. With `kani-snapshot: auto` the action
detects the file; with no file nothing changes. `true` fails unless a valid pin
exists, and `false` keeps the legacy install. With a pin, `tools/kani/VERSION`
is not read and the legacy Kani archive cache is skipped.

The action runs `prover-tools kani snapshot install` and `snapshot check`, so
the tool downloads the release the pin names and verifies its attestation with
`gh`; the action passes `github-token` to that one step. The snapshot lands in
the tool's default cache, `.kani-snapshots` under `repo-root`, and is not put on
`PATH`: run it with
`prover-tools kani run --snapshot-pin tools/kani/snapshot.toml`. It is not
saved to the Actions cache, because a snapshot is a compiled toolchain of
several gigabytes and the tool re-verifies it on every install.

Add `.kani-snapshots/` to the consumer's `.gitignore`: the directory holds
gigabytes of toolchain, and an untracked copy would be picked up by a later
`git add -A` or a working-tree cleanliness check in the same job.

`prover-tools-sha` must name a revision that has `kani snapshot`, which is
`f3ac307ef81b3af63f56c7e4a4191e566314e242` or later (the estate default,
`74b3faf3…`, is later and has it). Before installing, the action probes
`prover-tools kani snapshot --help` and, if the command is missing, fails
saying to raise `prover-tools-sha`. With a pin, the runner's `python3` must be
3.11 or newer (the no-pin path has no such need). A pin that is unreadable, not
TOML, or missing or adding keys fails with the file named.

Workflow permissions: the release is public, and the token only authenticates
`gh` for the download and `gh attestation verify`. `contents: read` is enough
for a job that already checks out the repository; add `attestations: read` if a
restrictive `permissions:` block makes the attestation lookup fail. The token
is passed to the snapshot step alone, as `GH_TOKEN`, and is never echoed. The
tool's own child processes (snapshot setup and compiler probes) inherit it, so
keep it least-privilege and leave `github-token` at its default.

## Digest checks

The action restates no digest. `rust-prover-tools` pins each asset's SHA-256 at
the named revision and checks every download against it, with a byte ceiling
and a transfer deadline. A cached archive is hashed against that digest each
time it is used and replaced when it does not match, and binaries are always
extracted from an archive that passed. The workflow
`test-install-prover-tools.yml` poisons a cached archive and checks that the
next install repairs it.

Two limits come from the tool, not this action. Verus has no archive cache in
the tool, so its release downloads on every run (digest-checked). And
`prover-tools z3 install` reuses an installed solver on a marker alone, without
re-hashing the binary ([rust-prover-tools#245]); the action clears nothing
there, so a consumer that wants that guarantee should install into a fresh
directory.

## Cache

One entry per tool holds its verified archives:

```text
prover-tools-v1-<os>-<arch>-<environment>-<runner-image>-<tool>-<version>-<sha12>
```

`<version>` is the consumer's `tools/<tool>/VERSION`; Z3 has none, so the
revision prefix stands in. Every run restores; only a push to the default
branch saves, and only after an exact miss.

[rust-prover-tools#245]: https://github.com/leynos/rust-prover-tools/issues/245
