# CmdMox beta 1 adoption evidence

## Release and reproduction

The baseline was shared-actions at `e4193921e37f79a246609f55f0c8eff17a81c23f`
with CmdMox 0.2.0. The annotated
[release tag](https://github.com/leynos/cmd-mox/releases/tag/v0.3.0-beta1)
peeled to `8eca9687054742ea6f33c22a45b05e8d8ad578cd`. The PyPI wheel and source
archive for 0.3.0b1 matched the GitHub release assets by SHA-256, respectively
`1664ea3d03bf6ea39a6214dd9f3dd8fffedaff408b744c92b22e6de88c9783fc` and
`dd0df8ac02e60fe1f39240be195367b8d60a5b76407a102c64ef32c3f090f535`.

Use leynos/agent-helper-scripts at `fa0996b22352d4632dc4dba6006a08ddef1b78f5`
and the release commit above for the two source trees. Repeating this import
produced byte-identical guides.

```bash
uv run --script ../agent-helper-scripts/scripts/vendor_tagged_guides_cli.py \
    --tag v0.3.0-beta1 --repository leynos/cmd-mox \
    --source ../cmd-mox/docs --output docs \
    --map users-guide.md=cmd-mox-users-guide.md \
    --map v0-3-0-migration-guide.md=cmd-mox-v0-3-0-migration-guide.md
uv tool run ruff format docs/cmd-mox-{users-guide,v0-3-0-migration-guide}.md
```

## Command boundaries and migration

The [migration guide](../cmd-mox-v0-3-0-migration-guide.md) section 12 and the
[fixture examples](../cmd-mox-users-guide.md) identify the public API. Importing
`Invocation` and `Response` from `cmd_mox` replaces the import from
`cmd_mox.ipc`. The pytest plugin owns each controller. No test needs private
phase access. Checking the tagged controller and IPC server clarified three
behaviours that matter for deleting the old guards. Replay is idempotent while
entered, an empty probe ends without decoding JSON and a disconnected reply is
dropped ([upstream fix](https://github.com/leynos/cmd-mox/pull/259)).
Documenting these together would help adopters retire similar patches.

- In generate-coverage and setup-rust, the `shell_stubs` fixtures use
  `test_support/cmd_mox_stub_adapter.py`. The manager enters replay on first
  environment access and retains command arguments, input, output, status and
  environment for assertions. Handler responses model external tools. The child
  Python interpreter and Bash stay real to exercise environment inheritance,
  file descriptors and exit propagation.
- In rust-build-release, the root fixtures stub cross, rustup, Docker and
  Podman. The cross and target installation tests call replay and verify
  explicitly. Packaging smoke tests still need real compilers, linkers and
  container engines to produce runnable archives.
- In validate-linux-packages, the manifest test matches the uv script
  arguments. Metadata tests use handlers for dpkg-deb and rpm. Package
  integration tests retain real archive inspection. Workflow tests retain act
  and its container runtime to exercise actual expression evaluation.
- Section 1 is covered by the Python 3.12 floor. Sections 2–8 require no
  matcher, ordering, spy, inheritance or input changes. The suites use literal
  arguments or handlers and leave the process input contract intact. Sections
  9–11 and 13–15 require no custom wire format, passthrough exception
  conversion, diagnostic snapshots, shim generation or platform override. Each
  fixture owns a local controller with small command payloads. No test requires
  more than 64 simultaneous clients or an 8 MiB request. Sections 16–20 concern
  persisted recordings, which these fixtures do not use.

## Verification and limitations

A serial Linux run on Python 3.15t of
`.github/actions/generate-coverage/tests/test_scripts.py` passed all 161 tests
and five snapshots on both versions. Pytest reported 24.93 seconds before and
15.65 seconds after. Both runs used the same uv extras as the test gate without
xdist. One sample per version on a shared host cannot establish a speed
improvement or a change in flake rate. The beta also passed 57 tests across
cross and target installation, action manifest and package metadata.

A command mock with a single expected `check-gate ok` invocation accepted one
call, rejected zero with `UnfulfilledExpectationError` and rejected two with
`UnexpectedCommandError`. The diagnostics named the command and both counts.
The shim requires the virtual environment on PATH. Running the interpreter by
absolute path alone left even the single invocation unrecorded.

Linux cannot settle
[the macOS disconnect reports](https://github.com/leynos/shared-actions/issues/531).
Repeat the coverage cases on macOS and check the merge tool's exit status
before closing that investigation. Windows tests retain the repository's
existing platform skips. No new upstream defect was established.
