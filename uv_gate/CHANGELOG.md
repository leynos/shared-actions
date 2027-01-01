# Changelog

All notable changes to `uv_gate` will be documented in this file.

## Unreleased

## 0.2.7

- A missing managed Python is recognized whatever list of search locations uv
  prints, so `script` retries online instead of failing as `unknown`.

## 0.2.6

- Add `script [--python VERSION] -- SCRIPT.py [ARGS...]` for PEP 723 scripts:
  `uv sync --script` prepares the environment, online once on a proven miss, and
  `uv run --offline --script` runs it once. A `<script>.lock` is enforced;
  without one every inline dependency must be an exact pin.
- The `safe.directory` query ignores an inherited `GIT_DIR` or `GIT_CONFIG`,
  which could pass a repository's own values back with command-scope trust.
- `tool` refuses `--with-requirements -`: the probe consumed standard input and
  left the command an empty requirements list.

## 0.2.5

- `tool` resolves the pinned environment with a no-op probe and then runs the
  command once, so a failing command can no longer run twice.
- Keep a literal `--` between uv's options and the command in `run` and `tool`.
  Before, `run -- --no-offline` switched uv online.
- Refuse `--cache-dir`, `--no-cache-dir` and `--force-reinstall`.
- Stop forwarding standard error five seconds after uv exits, so a detached
  child that keeps the pipe cannot hang the gate.
- Compare normalized paths when dropping `~/.lody` from `PATH`.
- Ignore system and global Git configuration, except `safe.directory`, in every
  step that may fetch. A private Git source that needs a credential helper
  there is not supported through the gate, and proxy or certificate authority
  settings in Git configuration are ignored. The command that `run` or `tool`
  executes reads the caller's global and system configuration files;
  `GIT_CONFIG_*` variables are removed from every step.
- Keep an abandoned standard-error reader's pipe open, so a later child cannot
  be given its descriptor, and report a `safe.directory` value that cannot be
  decoded instead of failing.
- Say when standard error is abandoned because a detached child holds it open.
- Separate cache selection from creation and spell the short option set as
  individual flags.

## 0.2.4

- Read the cache location without colour: `uv --no-config cache dir` runs with
  `NO_COLOR=1`, escape sequences are stripped from its answer, and an answer
  that is not an absolute path is refused with a named error. With
  `FORCE_COLOR=1` set, 0.2.3 created a directory named after the escape codes
  in the repository root.
- Treat uv's resolver failure for a tool whose registry packages are not cached
  (`need to be downloaded from a registry` with the offline hint) as
  `offline-resolution`, so `tool` makes its one online attempt. 0.2.3 matched
  only the singular `needs`.
- Use the cache that CI saves: on GitHub Actions an absolute inherited
  `UV_CACHE_DIR` is honoured instead of the `uv cache dir` answer. Elsewhere it
  is still ignored.
- Read a Git pin's revision from the URL path only, so `git+URL?x=@<40 hex>`
  is no longer a pin (shared-actions issue 715).

## 0.2.3

- Keep draining the child's standard error when forwarding it fails. A closed
  caller pipe (`make test 2>&1 | head`) used to end the forwarding thread, so
  the pipe filled after about 64 KiB, uv blocked and `process.wait()` hung
  until the job timeout. A failed write now stops the forwarding only; the tail
  kept for failure classification is still updated to the end of the output.
- Never let a closed standard error change uv's status. `say` dropped its line
  by raising `BrokenPipeError`, and the interpreter then replaced the status
  with 120 when it failed to flush the buffered bytes at exit. A failed write
  now points descriptor 2 at the null device, so later lines are dropped
  quietly and the exit flush succeeds.
- Strip the URL fragment before reading the Git ref in `is_pinned`. A fragment
  such as `#subdirectory=a@<40 hex digits>` on a URL with no `@ref` passed as a
  pin, and a pinned URL whose fragment held an `@` was refused. A `git+` spec
  with no `@` now fails closed.

## 0.2.2

- Recognize the `offline-resolution` variant in which uv says a package "needs
  to be downloaded from a registry" and hints that "registry packages may only
  be read from the cache". A cold cache that lacked a transitive dependency of
  a Git-sourced tool, such as pylint under `df12-python-lints`, previously
  failed as `unknown`; `prepare` and `tool` now make their one online attempt.
  Found while moving cmd-mox onto the df12-duplication command.

## 0.2.1

- Add the `missing-git-source` failure class: uv says "Remote Git fetches are
  not allowed because network connectivity is disabled (i.e., with
  `--offline`)" when a tool or project depends on a Git source that is not
  cached yet. `prepare` and `tool` make their one online attempt for it; `run`
  never goes online. Only that sentence matches: the bare "Git operation
  failed" from an older uv stays `unknown`, because a failed fetch is not fixed
  by a retry. Recorded from the uv that setup-uv installed (0.13.0).
- Accept a PEP 508 direct reference at a full commit,
  `name[extra] @ git+URL@<40 hex digits>`, as a pin; a branch, a tag, a short
  SHA or a non-Git URL in that form is still refused.

## 0.2.0

- Add the `missing-python` failure class: uv reports "No interpreter found for
  … in managed installations" with the hint "A managed Python download is
  available for …, but uv is set to offline mode" when an interpreter such as
  PyPy has not been downloaded yet. Both lines are required, so the header
  alone stays `unknown`. `prepare` and `tool` make their one online attempt for
  it, which downloads the interpreter; `run` still never goes online. Add
  `--version` and `VERSION`. Found in the cmd-mox pilot, whose CI runner had no
  managed PyPy.

## 0.1.0

- Add `uv_gate.py`: a stdlib-only helper with `prepare`, `run` and `tool`
  commands implementing the uv robust-execution procedure (cleaned environment,
  global cache, copy mode across filesystems, offline gates, one bounded online
  step after a `cache-miss` or `offline-resolution` failure, no other retries).
- Refuse the whole `--refresh*`, `--upgrade*` and `--reinstall*` families and
  the `-U`, `-P` and `-n` aliases, alone or inside a short-flag cluster such as
  `-qU`; strip inherited `UV_OFFLINE`, `UV_NO_CACHE`, `UV_FROZEN`, `UV_LOCKED`
  and `UV_REFRESH*` and `UV_UPGRADE*`; turn a failed path resolution, device
  comparison, Git-shim setup or stalled cache query into a refusal, with
  `needs_copy_mode` a pure comparison; keep tool specifications out of logs;
  end each command with a `uv-gate: metric` line.
