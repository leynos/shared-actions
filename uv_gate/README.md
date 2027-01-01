# uv-gate

Run `uv` reliably across repositories: a cleaned environment, the global cache,
offline gates, and at most one bounded online step.

`uv_gate.py` is a single standard-library file (Python 3.9 or later). It is not
a GitHub Action: repositories **vendor it byte-for-byte** as
`scripts/uv_gate.py`, so no gate depends on the network that may be failing. It
implements the user's procedure in `uv-robust-execution.md`.

## Usage

```make
UV_GATE ?= python3 scripts/uv_gate.py

prepare: ## Sync the locked environment, offline first
	$(UV_GATE) prepare --group dev

lint: prepare
	$(UV_GATE) tool --from 'ruff==0.16.4' -- ruff check .

test: prepare
	$(UV_GATE) run --group dev -- pytest -q
```

| Command                                         | Runs                                                 | Network                                                                                                                   |
| ----------------------------------------------- | ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `prepare [UV_SYNC_ARGS...]`                     | `uv sync --locked --offline`                         | One `uv sync --locked`, only after a `cache-miss`, `offline-resolution`, `missing-python` or `missing-git-source` failure |
| `run [UV_RUN_ARGS...] -- COMMAND...`            | `uv run --frozen --offline COMMAND...`               | Never                                                                                                                     |
| `tool [--from SPEC] [ARGS...] -- EXECUTABLE...` | `uv tool run --offline ...`                          | One warming run, only after one of those four failures                                                                    |
| `script [--python V] -- SCRIPT.py [ARGS...]`    | `uv sync --script`, then `uv run --offline --script` | One `uv sync --script`, only after one of those four failures                                                             |

Pass the same groups, extras and Python version to `prepare` and to every `run`.
`tool` refuses `--with-requirements -`, because its probe would consume
standard input, and prints no `uv-gate: <class>:` line when the command it runs
fails: that failure is the tool's own, reported by its output and status.
`tool` refuses a spec that is not pinned: use `name==VERSION`, `name@VERSION` or
`git+URL@<full 40-character commit SHA>`; the same Git URL as a PEP 508 direct
reference, `name[extra] @ git+URL@<full commit SHA>`, is also a pin.

The tool helper first requests the pinned environment with a no-op
`python -I -c pass` probe. Only the probe can be repeated online. Once it
succeeds, the requested command runs once through offline uv. A failure in the
command itself is final, even if its diagnostics resemble a cache miss. Both
`--no-cache` and `--no-cache-dir` are refused before resolution. The offline
switch governs uv resolution. Tools keep their network behaviour.

Set `UV_GATE_ALLOW_ONLINE=0` to forbid the online step entirely.

## Scripts with inline metadata

`script` runs a PEP 723 script: `$(UV_GATE) script -- scripts/job.py --flag`.
When `scripts/job.py.lock` exists (`uv lock --script scripts/job.py`), the
preparation adds `--locked` and the run adds `--frozen`. Without a lock, every
dependency in the inline block must be an exact pin, and any `[tool.uv]`
setting other than `exclude-newer` is refused. Checking pins needs Python 3.11
or later; a locked script does not. Only `--python` may precede `--`. A project
that holds nothing but such scripts needs no `prepare` step.

## What every command does first

1. Validates the request without touching the environment or filesystem:
   forbidden flags, a missing command and an unpinned tool or script are
   refused with status 2 before anything else runs.
2. Builds a cleaned environment: drops `GIT_CONFIG_*`, `GH_TOKEN`,
   `GITHUB_TOKEN`, `BASH_ENV`, `UV_CACHE_DIR`, `UV_TOOL_DIR`, `UV_OFFLINE`,
   `UV_NO_CACHE`, `UV_FROZEN`, `UV_LOCKED` and `UV_REFRESH*` and `UV_UPGRADE*`
   (inherited uv switches that would override the gate's own policy), removes
   `~/.lody` and its children from `PATH`, sets `GIT_TERMINAL_PROMPT=0`, and
   isolates the fetching steps from system and global Git configuration (see
   below), and puts a one-file shim directory first on `PATH` so `git` is
   `/usr/bin/git`.
3. Finds `uv` on that cleaned `PATH`.
4. Selects the global cache, creates it, and sets `UV_CACHE_DIR` to it. On
   GitHub Actions (`GITHUB_ACTIONS=true`) an absolute `UV_CACHE_DIR` provided by
   `setup-uv` or `setup-rust` is honoured, so the cache that CI restores and
   saves is the one the helper uses. Everywhere else the inherited value is
   ignored and the helper asks `uv --no-config cache dir` (run with
   `NO_COLOR=1`, escapes stripped), refusing an answer that is not an absolute
   path. There is no per-repository `.uv-cache`.
5. Compares the cache's device with the project's virtual environment
   (`UV_PROJECT_ENVIRONMENT` or `.venv`, symlinks resolved; the repository when
   it does not exist yet) and sets `UV_LINK_MODE=copy` when they differ.

### Git configuration and fetching

The steps that may fetch (`prepare`, the `tool` probe and each online retry)
read no global or system Git configuration, apart from `safe.directory`. The
command that `run` or `tool` executes reads the caller's global and system
configuration files; `GIT_CONFIG_*` variables are removed from every step. The
[users' guide](../docs/users-guide.md) says what this means for private
sources, proxies and certificate authorities.

### What gets reported

A detached child can keep standard error open. The gate waits five seconds
after uv exits and then says `stderr was not fully read`; the output may be
incomplete. When the command that `tool` executes fails, the gate adds no
failure class: uv's output and the `uv-gate.tool=failed` metric report it.

## Failure classes

uv's own output is passed through unchanged. After a failure, the helper prints
one line, `uv-gate: <class>: ...`; a success prints no class line. Every
command then ends with the metric line described below. The exit status is uv's
own; the helper's own refusals exit with status 2.

| Class                | Meaning                                                                                                                                    | Retried?                                                              |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| `cache-miss`         | A required file is not in the cache (offline)                                                                                              | `prepare` and `tool`: one online run                                  |
| `offline-resolution` | Offline resolution needs uncached data; a stale lock looks the same offline                                                                | `prepare` and `tool`: one online run, which then names the real cause |
| `missing-python`     | A managed Python download is available, but uv is offline (uv names both)                                                                  | `prepare` and `tool`: one online run, which downloads it              |
| `missing-git-source` | A Git source is not in the cache and uv is offline (uv says "Remote Git fetches are not allowed because network connectivity is disabled") | `prepare` and `tool`: one online run, which fetches it                |
| `stale-lock`         | `uv.lock` is out of date                                                                                                                   | No. Run `uv lock` yourself and commit it                              |
| `missing-lock`       | No `uv.lock`                                                                                                                               | No                                                                    |
| `missing-package`    | A package or version is not in the registry                                                                                                | No                                                                    |
| `missing-revision`   | A pinned Git revision does not exist                                                                                                       | No                                                                    |
| `auth`               | Authentication failed, or the repository is not accessible with the current credentials                                                    | No                                                                    |
| (unrecognized)       | Anything else                                                                                                                              | No                                                                    |

Helper refusals (status 2): `uv` absent from the cleaned `PATH`, a cache
directory that cannot be created, an unpinned tool, a forbidden flag
(`--refresh*`, `--upgrade*` and `--reinstall*` as whole families, so
`--refresh-package` is refused too; the short aliases `-U`, `-P` and `-n`,
alone or inside a cluster such as `-qU` (a value glued to a short option, such
as `-pPyPy`, is refused too; write `-p PyPy`); `--no-cache`, `--cache-dir`,
`--force-reinstall`, `--no-offline`, `--locked`, `--frozen`, `--offline`), a
failed comparison of the cache and project filesystems, a missing command, and
usage errors.

Logs never carry a tool specification: a refusal or a warming notice names the
package only (or "a git+ URL"), because a Git URL can hold credentials. Each
command ends with one bounded line,
`uv-gate: metric uv-gate.<command>=<outcome>`, where the outcome is `ok`,
`failed` (uv's own failure) or `refused`.

The helper never runs `uv lock`, never purges or refreshes a cache, and never
retries a failed test.

## Vendoring

Copy `uv_gate.py` to `scripts/uv_gate.py` without editing it, then record the
digest the concordat rule will compare:

```bash
sha256sum uv_gate/uv_gate.py
```

The classification patterns were recorded from uv 0.9.21; the fixtures under
`tests/fixtures/` hold the real output they match.

## Tests

```bash
make test
```

`tests/test_uv_gate_unit.py` covers classification, pin checking, environment
cleaning and the device check. `tests/test_blackbox_gate.py` runs the helper
against a scripted fake `uv` (POSIX only) and asserts the exact call list for
each failure class, including that no retry happens outside the one bounded
online step.

## Release history

See [CHANGELOG](CHANGELOG.md).
