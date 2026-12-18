"""Exercise repo-declared toolchains and cross builds.

Use ``_smoke_toolchain_scope`` to serialize explicit rustup installs and action
execution against packaging's shared per-user lock.
"""

from __future__ import annotations

import os
import platform
import sys
import typing as typ
from pathlib import Path

import pytest
from _smoke_toolchain_scope import (
    serialized_toolchain_use as serialized_toolchain_use,
)
from _smoke_toolchain_scope import (
    toolchain_lock as toolchain_lock,
)
from plumbum import local
from plumbum.commands.processes import ProcessExecutionError, ProcessTimedOut

from cmd_utils_importer import import_cmd_utils
from test_support.plumbum_helpers import run_plumbum_command

if typ.TYPE_CHECKING:
    from ._packaging_utils import PackagingProject as _PackagingProject

_cmd_utils = import_cmd_utils()
RunResult = _cmd_utils.RunResult
run_cmd = _cmd_utils.run_cmd


RUST_TOOLCHAIN = os.getenv("RUST_TOOLCHAIN", "1.89.0")

if sys.platform == "win32":
    pytest.skip("cross build not supported on Windows runners", allow_module_level=True)


def run_script(
    script: Path, *args: str, target_root: Path | None, cwd: Path | None = None
) -> RunResult:
    """Execute a build script with its frozen root in the child environment.

    Parameters
    ----------
    script : Path
        Build script to execute.
    *args : str
        Positional arguments forwarded to the script.
    target_root : Path or None
        Required Cargo target directory selected before the build. ``None``
        raises ``ValueError`` because artifact discovery must share Cargo's root.
    cwd : Path or None, optional
        Project directory used as the child's working directory.

    Returns
    -------
    RunResult
        Captured child exit status, standard output and error text.

    Raises
    ------
    ValueError
        If ``target_root`` is ``None``.

    Examples
    --------
    The ``CARGO_TARGET_DIR`` override reaches only the child process, while
    ``run_script`` preserves the parent environment:

    ``run_script(script, target, target_root=Path("/build/shared"), cwd=project)``
    """
    if target_root is None:
        message = "integration project target root was not frozen"
        raise ValueError(message)
    command = local[str(script)]
    if args:
        command = command[list(args)]
    try:
        return run_plumbum_command(
            command,
            method="run",
            cwd=cwd,
            env={
                "CROSS_CONTAINER_ENGINE": "docker",
                **{key: str(value) for key, value in local.env.items()},
                **{key: str(value) for key, value in os.environ.items()},
                "CARGO_TARGET_DIR": str(target_root),
            },
        )
    except (  # pragma: no cover - defensive path
        OSError,
        ProcessExecutionError,
        ProcessTimedOut,
        ValueError,
    ) as exc:
        fallback_cmd = (str(script), *args)
        return RunResult(1, "", f"{fallback_cmd}: {exc}")


def _host_linux_triple() -> str:
    """Return the host's GNU/Linux target triple."""
    if not sys.platform.startswith("linux"):  # pragma: no cover - defensive skip
        pytest.skip(f"unsupported platform: {sys.platform!r}")

    machine = platform.machine().lower()
    triple_map = {
        "x86_64": "x86_64-unknown-linux-gnu",
        "amd64": "x86_64-unknown-linux-gnu",
        "aarch64": "aarch64-unknown-linux-gnu",
        "arm64": "aarch64-unknown-linux-gnu",
        "i686": "i686-unknown-linux-gnu",
        "i586": "i686-unknown-linux-gnu",
        "i386": "i686-unknown-linux-gnu",
        "riscv64": "riscv64-unknown-linux-gnu",
        "ppc64le": "powerpc64le-unknown-linux-gnu",
        "ppc64": "powerpc64-unknown-linux-gnu",
        "ppc64be": "powerpc64-unknown-linux-gnu",
        "s390x": "s390x-unknown-linux-gnu",
        "armv8l": "armv7-unknown-linux-gnueabihf",
        "armv7l": "armv7-unknown-linux-gnueabihf",
        "armv7": "armv7-unknown-linux-gnueabihf",
        "armv7a": "armv7-unknown-linux-gnueabihf",
        "armv7hl": "armv7-unknown-linux-gnueabihf",
        "armv7hnl": "armv7-unknown-linux-gnueabihf",
        "armhf": "armv7-unknown-linux-gnueabihf",
        "armv6l": "arm-unknown-linux-gnueabihf",
        "armv6": "arm-unknown-linux-gnueabihf",
        "armel": "arm-unknown-linux-gnueabi",
    }
    triple = triple_map.get(machine)
    if triple is None:  # pragma: no cover - defensive skip
        pytest.skip(f"unsupported architecture: {machine!r}")
    return triple


@pytest.mark.usefixtures("uncapture_if_verbose")
def test_accepts_toolchain_with_triple(
    packaging_project_paths: _PackagingProject,
) -> None:
    """Running with a full toolchain triple succeeds."""
    target_triple = _host_linux_triple()
    toolchain_spec = f"{RUST_TOOLCHAIN}-{target_triple}"
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    run_cmd(
        local["rustup"][
            "toolchain",
            "install",
            RUST_TOOLCHAIN,
            "--profile",
            "minimal",
            "--no-self-update",
        ]
    )
    # Ensure the host-qualified toolchain name exists as well
    # (no-op if already present).
    run_cmd(
        local["rustup"][
            "toolchain",
            "install",
            toolchain_spec,
            "--profile",
            "minimal",
            "--no-self-update",
        ]
    )
    res = run_script(
        script,
        target_triple,
        "--toolchain",
        toolchain_spec,
        target_root=packaging_project_paths.target_root,
        cwd=project_dir,
    )
    assert res.returncode == 0, res.stderr
    target_root = packaging_project_paths.target_root
    assert target_root is not None
    binary = target_root / f"{target_triple}/release/rust-toy-app"
    assert binary.exists()
    manpage = target_root / f"generated-man/{target_triple}/release/rust-toy-app.1"
    assert manpage.exists()
