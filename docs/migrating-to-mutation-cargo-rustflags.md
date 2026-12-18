# Migrating to the mutation Cargo Rustflags input

## Who should read this

This unreleased change affects direct Python callers of the mutation runner and
its outcome helpers. Those callers must use the typed interfaces. Callers of
the reusable workflow can optionally set its `rustflags` input to replace flags
for the Cargo child. The subject-based filename is retained until a release
assignment is confirmed.

## Impact at a glance

| Obligation         | Area                          | What to do                                                                                     |
| ------------------ | ----------------------------- | ---------------------------------------------------------------------------------------------- |
| Required if called | Direct Python runner          | Pass a `MutantsInvocation` with tuple-of-string fields and a Boolean `allow_no_mutants` value. |
| Required if called | Direct Python outcome helpers | Pass explicit `MutationResult` facts and report at the execution edge.                         |
| Optional           | Reusable workflow             | Set `rustflags` only when the Cargo child needs a literal flag replacement.                    |

_Table 1: Obligations for callers adopting the unreleased mutation interfaces._

## 1. Migrate direct Python runner callers

Direct Python callers must replace the former flat string arguments with a
`MutantsInvocation`. The collection fields `files`, `exclude_globs`, and
`extra_args` require tuples of strings. `allow_no_mutants` requires a Python
Boolean. The CLI adapter retains its flat options and external encodings.

### Before

```python
main(
    files="src/lib.rs",
    exclude_globs="tests/*",
    extra_args="--all-features",
    allow_no_mutants="false",
)
```

### After

```python
main(
    invocation=MutantsInvocation(
        files=("src/lib.rs",),
        exclude_globs=("tests/*",),
        extra_args=("--all-features",),
    ),
    allow_no_mutants=False,
)
```

Import `MutantsInvocation` with `main` from
`workflow_scripts.mutation_run_cargo`. The domain value and shard exceptions
are defined in `workflow_scripts.mutation_cargo_invocation`, which loads
without Plumbum or Cyclopts. Existing command-adapter re-exports remain valid.
`rustflags` remains an optional string argument. A direct caller may also pass
`provider` when executable lookup needs to be controlled. Its default is
Plumbum's `local` provider; the `CommandProvider` protocol is declared in
`mutation_cargo_context.py` and re-exported by `mutation_cargo_command.py`.

The three collection fields reject the former string encoding, lists, and
tuples containing non-string values with `TypeError`. Shard construction raises
`InvalidShardCountError` when the count is below one and
`InvalidShardIndexError` when the index is outside `0 <= shard < shard_count`.
Both are `ValueError` subclasses. With a nonempty `rustflags` override, the
provider must resolve Cargo to a concrete command, optionally wrapped with
argument, environment, or working-directory bindings. The override preserves
those bindings. Empty `rustflags` keeps direct command binding.

## 2. Migrate direct outcome-helper callers

Construct `MutationResult(code, enumerated, sharded)` from execution facts. Use
the inventory count for `enumerated`, or `None` when it is unknown. The former
`code` and `sharded` keywords to `report_outcome` are fields of `result` now.
The filesystem reader is now named
`read_inventory_count_or_unknown(output_dir)` and emits no events. Replace
imports and calls of `count_enumerated_mutants` with that explicit name. The
old name has been removed. Prefer `read_inventory(path)` when callers need the
count and failure reason together. `classify_empty_run` classifies explicit
values without reporting. Call
`report_outcome(result=…, output_dir=…, allow_no_mutants=…)` at the execution
edge when annotations, events, or `SystemExit` handling are required. Acquire
the inventory only for exit code zero before passing its count to
`report_outcome`.

### Before migrating the outcome helper

```python
report_outcome(
    code=0,
    output_dir="crate",
    sharded=False,
    allow_no_mutants="false",
)
```

### After migrating the outcome helper

```python
report_outcome(
    result=MutationResult(
        code=0,
        enumerated=read_inventory_count_or_unknown("crate"),
        sharded=False,
    ),
    output_dir="crate",
    allow_no_mutants=False,
)
```

Import `MutationResult` and `read_inventory_count_or_unknown` from
`workflow_scripts.mutation_run_cargo` when using this direct helper interface.

## 3. Optionally adopt the workflow Rustflags input

Workflow adoption is optional. Leave the input absent or empty when the
existing inherited flags should remain in effect. Pin a reviewed revision that
contains the input before setting it.

### Before adding workflow Rustflags

```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<pinned-sha>
    with:
      paths: "src/"
```

### After adding workflow Rustflags

```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<reviewed-sha>
    with:
      paths: "src/"
      rustflags: "-D warnings -C link-arg=-fuse-ld=mold"
```

A nonempty value literally replaces the Cargo child's `RUSTFLAGS` and removes
that child's inherited `CARGO_ENCODED_RUSTFLAGS`. Include every flag needed by
the child. Whitespace alone is nonempty. Carriage return, line feed, and NUL
are rejected before tool lookup. The override is not shell-parsed and does not
merge Cargo configuration. It does not change `setup-rust` or install a linker.
Use the workflow's linker-installation input when the selected linker must be
installed.

## What does not need to change

Workflow inputs and their external string encodings remain unchanged.
`INPUT_FILES` remains whitespace-separated, `INPUT_EXCLUDE_GLOBS` remains
comma-separated, and `INPUT_EXTRA_ARGS` remains shell-quoted text. The CLI
adapter converts these values to tuples and parses extra arguments before
calling the Python runner. The reusable workflow's `allow-no-mutants` input
remains a YAML Boolean. An absent or empty `rustflags` input preserves both
inherited flag variables and existing workflow behaviour.

`read_inventory_count_or_unknown(output_dir)` reads from disk and returns
`int | None`, collapsing failed observations to unknown. Use
`mutation_cargo_inventory.read_inventory(path)` when missing, unreadable,
malformed and non-list failures must be distinguished. Direct `main` callers
may pass `provider=CargoContext(provider, path)` to pair their provider with an
absolute fallback directory for an unbound Cargo child. Plain providers remain
valid and capture the default directory at execution. Callers of the new
`prepare_cargo_command` helper must provide its absolute `base_directory`; the
returned command is bound to the same directory as its inventory context.

## Migration checklist

### Required when calling Python directly

- [ ] Pass `MutantsInvocation` to `main` instead of the former flat string
  arguments.
- [ ] Use tuples of strings for `files`, `exclude_globs`, and `extra_args`.
- [ ] Use `True` or `False` for `allow_no_mutants`.
- [ ] Handle `InvalidShardCountError` and `InvalidShardIndexError` as
  `ValueError` subclasses when invalid shard values can reach construction.
- [ ] Update helper callers to pass `MutationResult` to `report_outcome` and
  keep inventory reading at the execution edge.
- [ ] Rename direct `count_enumerated_mutants` imports and calls to
  `read_inventory_count_or_unknown`, or adopt typed `read_inventory` results.

### Optional for workflow callers

- [ ] Pin a reviewed reusable-workflow revision that includes `rustflags`.
- [ ] Set `rustflags` only when a complete literal replacement is intended;
  otherwise leave it absent or empty.
- [ ] Install the selected linker separately when the build requires it.

## Common errors and fixes

| Diagnostic                                                                                                                                                             | Fix                                                                                                                         |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `files must be a tuple of strings`                                                                                                                                     | Pass a tuple such as `("src/lib.rs",)` instead of an encoded string or list.                                                |
| `exclude_globs must be a tuple of strings`                                                                                                                             | Pass each glob as a string item in a tuple.                                                                                 |
| `extra_args must be a tuple of strings`                                                                                                                                | Pass already separated arguments as tuple items; do not pass shell-quoted text to Python.                                   |
| `allow_no_mutants must be a bool`                                                                                                                                      | Pass `True` or `False`, not a string such as `"false"`.                                                                     |
| `No closing quotation`                                                                                                                                                 | Close the unmatched quote in the external `INPUT_EXTRA_ARGS` value.                                                         |
| `shard count must be at least 1, got 0`                                                                                                                                | Set `shard_count` to at least one.                                                                                          |
| `shard index must be in [0, 2), got 2`                                                                                                                                 | Set `shard` to an index from zero through `shard_count - 1`.                                                                |
| `shard-count must be at least 1, got 0`                                                                                                                                | Correct the workflow's `shard-count` input to one or more.                                                                  |
| `shard must be in [0, 2), got 2`                                                                                                                                       | Correct `INPUT_SHARD` or `--shard` to be below `INPUT_SHARD_COUNT`, or correct the matrix value.                            |
| `rustflags must be a single line without CR, LF or NUL`                                                                                                                | Remove carriage returns, line feeds, and NUL characters from the replacement.                                               |
| `rustflags override requires a concrete Cargo command with argument, environment or working-directory bindings`                                                        | Return a concrete Cargo command, optionally wrapped only by supported argument, environment, or working-directory bindings. |
| `::error title=Mutation testing::no mutants were found, so this run proved nothing; widen the filters, or set allow-no-mutants: true if an empty run is expected here` | Widen the filters, or explicitly allow an empty run when it is expected.                                                    |

_Table 2: Diagnostics and fixes for the mutation Rustflags migration._
