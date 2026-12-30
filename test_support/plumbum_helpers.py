"""Normalise Plumbum command results for test assertions.

Purpose
-------
Provide one result type for successful and failed commands.

Utility
-------
Tests can check exit status and diagnostics without handling process exceptions.

Usage
-----
>>> import sys
>>> from plumbum import local
>>> import contextlib, io
>>> with contextlib.redirect_stdout(io.StringIO()):
...     result = run_plumbum_command(local[sys.executable]["-c", "pass"])
>>> result.returncode
0
"""

from __future__ import annotations

from plumbum.commands.processes import ProcessExecutionError

from cmd_utils_importer import import_cmd_utils

cmd_utils = import_cmd_utils()


def run_plumbum_command(
    command: cmd_utils.SupportsFormulate,
    *,
    method: cmd_utils.RunMethod = "run",
    **run_kwargs: object,
) -> cmd_utils.RunResult:
    """Execute a command and capture its result.

    Parameters
    ----------
    command : cmd_utils.SupportsFormulate
        Bound command to execute.
    method : cmd_utils.RunMethod, optional
        Execution method, defaulting to ``run``.
    **run_kwargs : object
        Options passed to the command runner.

    Returns
    -------
    cmd_utils.RunResult
        Exit code, standard output and standard error, including when
        Plumbum raises ``ProcessExecutionError``.

    Examples
    --------
    >>> import sys
    >>> from plumbum import local
    >>> cmd = local[sys.executable]["-c", "raise SystemExit(2)"]
    >>> import contextlib, io
    >>> with contextlib.redirect_stdout(io.StringIO()):
    ...     result = run_plumbum_command(cmd)
    >>> result.returncode
    2
    """
    try:
        outcome = cmd_utils.run_cmd(command, method=method, **run_kwargs)
    except ProcessExecutionError as exc:
        return cmd_utils.process_error_to_run_result(exc)
    return cmd_utils.coerce_run_result(outcome)


__all__ = ["run_plumbum_command"]
