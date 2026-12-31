# Migration guide: `uv_gate` v0.2.4 to v0.2.5

## Who should read this

Every repository that vendors `scripts/uv_gate.py`. The release refuses three
more flags, separates uv's options from the command, runs a tool once and
ignores personal Git configuration while fetching.

## Impact at a glance

| Priority           | Area            | What to do                              |
| ------------------ | --------------- | --------------------------------------- |
| Required           | Vendored helper | Replace it with the 0.2.5 file          |
| Required if called | Refused flags   | Remove them from recipes                |
| Required if called | Private sources | Make them reachable without Git helpers |
| Review if enabled  | Tool retries    | Rerun a tool that fails, if wanted      |
| Review if enabled  | Detached output | Stop children that hold standard error  |

_Table 1: Obligations when moving from v0.2.4 to v0.2.5._

## 1. Replace the vendored helper

Copy the canonical `uv_gate/uv_gate.py` over `scripts/uv_gate.py`, unedited.

## 2. Remove the refused flags

`--cache-dir`, `--no-cache-dir` and `--force-reinstall` now end the gate with
exit status 2. Each overrode a choice the gate makes itself.

### Before

```make
test:
	$(UV_GATE) run --cache-dir .uv-cache -- pytest
```

### After

```make
test:
	$(UV_GATE) run -- pytest
```

## 3. Check private Git sources

`prepare`, the `tool` probe and each online retry read no global or system Git
configuration, apart from `safe.directory`, so that a source resolves the same
way on every machine. A credential helper, proxy, certificate authority or
`url.insteadOf` set there no longer applies, and a private source that needs
one fails as `auth`.

## 4. Review reliance on tool retries

`tool` retries only its no-op probe online, then runs the command once. A
tool's own output can look like a cache miss, and it must not run twice.

## 5. Check for detached processes

The gate waits five seconds after uv exits for standard error to close. A
detached child that holds it longer cuts the output short, which the gate says.

## What does not need to change

- The command that `run` or `tool` executes still reads the caller's global and
  system Git configuration files.
- Tool specifications keep the same pin forms.
- `UV_GATE_ALLOW_ONLINE=0` still forbids the online step.

## Migration checklist

- [ ] Vendor the 0.2.5 helper.
- [ ] Remove `--cache-dir`, `--no-cache-dir` and `--force-reinstall`.
- [ ] Check every private Git source.
- [ ] Rerun explicitly anything that relied on a tool being retried.

## Common errors and fixes

A refused flag (remove it):

```text
--cache-dir is not allowed: the gate controls locking, freshness and network use itself
```

A private source that relied on a Git credential helper (give the job a
credential that does not come from Git configuration):

```text
fetching steps read no global or system Git configuration, so a credential helper set there is not used.
```

A detached process holding standard error open (stop it):

```text
stderr was not fully read after 5 s; it may be incomplete.
```
