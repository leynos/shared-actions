# Migrating to `uv_gate` 0.2.5

This guide covers the step from `uv_gate` 0.2.4 to 0.2.5.

## What changed, and why

- `--cache-dir`, `--no-cache-dir` and `--force-reinstall` are refused with exit
  status 2. Each overrode a choice the gate makes itself.
- A literal `--` separates uv's options from the command. Before,
  `run -- --no-offline` reached uv as an option and let it go online.
- `tool` runs the requested command once. Only a no-op probe is retried online,
  because a tool's own output could look like a cache miss and run it twice.
- The steps that may fetch (`prepare`, the `tool` probe and each online retry)
  read no global or system Git configuration, apart from `safe.directory`, so
  that a source resolves the same way on every machine. The command that `run`
  or `tool` executes still reads it.

## How to migrate

1. Replace `scripts/uv_gate.py` with the new canonical file, unedited.
2. Remove `--cache-dir`, `--no-cache-dir` and `--force-reinstall` from every
   recipe that calls the gate.
3. If a tool was relied on to be retried after its own failure, run it again
   explicitly.
4. If a private Git source needs a credential helper from global or system
   configuration, the gate can no longer fetch it: it fails as `auth`. Git
   proxy, certificate authority and `url.insteadOf` settings there do not apply
   to fetches either.
