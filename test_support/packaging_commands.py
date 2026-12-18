"""Provide an isolated child-process boundary for package fixtures.

The packaging facade composes captured controls, while this module starts the
child without Plumbum's ambient environment merge.
"""

from __future__ import annotations

import subprocess
import typing as typ

from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from test_support.packaging_records import PackagingProject


def run_package_child(
    project: PackagingProject,
    environment: cabc.Mapping[str, str],
    find_executable: cabc.Callable[[str], str | None],
) -> str:
    """Run the package script without merging the ambient process environment.

    Parameters
    ----------
    project : PackagingProject
        Cloned project whose package entrypoint runs from ``project_dir``.
    environment : Mapping[str, str]
        Complete captured environment supplied to the package child.
    find_executable : Callable[[str], str | None]
        Injected executable lookup used to resolve the ``uv`` command.

    Returns
    -------
    str
        Standard output from a successful package command.

    Raises
    ------
    FileNotFoundError
        No ``uv`` executable is available from the injected lookup.
    ProcessExecutionError
        The package child exits unsuccessfully; its status and both output
        streams are retained on the exception.
    OSError
        Starting or communicating with the child process fails.

    Examples
    --------
    Given a captured environment containing ``RUSTC_WRAPPER``, this helper
    passes that value to ``uv run`` and returns the package script's output.
    """
    uv_executable = find_executable("uv")
    if uv_executable is None:
        message = "uv executable was not found by the injected lookup"
        raise FileNotFoundError(message)

    command = [uv_executable, "run", project.package_script.as_posix()]
    # Plumbum merges local.env into child overrides; Popen honors this complete
    # mapping so no uncaptured parent-only value reaches the packaging script.
    with subprocess.Popen(  # noqa: S603 - executable comes from injected lookup
        command,
        cwd=project.project_dir,
        env=dict(environment),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as child:
        stdout, stderr = child.communicate()
        returncode = child.wait()

    assert stdout is not None, "Piped package stdout must be captured"
    assert stderr is not None, "Piped package stderr must be captured"
    if returncode != 0:
        raise ProcessExecutionError(
            tuple(command),
            returncode,
            stdout,
            stderr,
        )
    return stdout
