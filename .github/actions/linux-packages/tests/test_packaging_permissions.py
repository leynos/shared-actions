"""Check packaging with disposable copies and qualify harness ownership.

This module owns each copied binary's lifetime. Its cleanup assertions qualify
the test harness; product permission normalization is observed separately at
the nFPM invocation boundary in ``test_package_binary_permissions``.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import functools
import os
import shutil
import stat
import sys
import tempfile
import typing as typ
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest
from plumbum import local
from plumbum.commands.processes import ProcessExecutionError

from cmd_utils_importer import import_cmd_utils

if typ.TYPE_CHECKING:
    import collections.abc as cabc

run_cmd = import_cmd_utils().run_cmd
REPOSITORY = Path(__file__).resolve().parents[4]


@dc.dataclass(frozen=True, slots=True)
class _OwnedBinary:
    """Describe a test-owned binary copy and its borrowed source."""

    project: pkg_utils.PackagingProject
    binary: Path
    borrowed_binary: Path
    borrowed_mode: int
    borrowed_bytes: bytes


@contextlib.contextmanager
def _owned_binary_project(
    project: pkg_utils.PackagingProject,
    build: pkg_utils.BuildArtefacts,
    config: pkg_utils.PackagingConfig,
) -> cabc.Iterator[_OwnedBinary]:
    """Copy the borrowed build output into an owned target root under sources."""
    borrowed = pkg_utils._built_binary_path(project, build, config)
    borrowed_mode = stat.S_IMODE(borrowed.stat().st_mode)
    borrowed_bytes = borrowed.read_bytes()
    with tempfile.TemporaryDirectory(
        prefix="permission-test-", dir=project.project_dir
    ) as root:
        owned_project = dc.replace(project, target_root=Path(root))
        binary = pkg_utils._built_binary_path(owned_project, build, config)
        binary.parent.mkdir(parents=True)
        shutil.copy2(borrowed, binary)
        yield _OwnedBinary(
            project=owned_project,
            binary=binary,
            borrowed_binary=borrowed,
            borrowed_mode=borrowed_mode,
            borrowed_bytes=borrowed_bytes,
        )


def _package_without_execute_permission(
    owned: _OwnedBinary,
    build: pkg_utils.BuildArtefacts,
    config: pkg_utils.PackagingConfig,
) -> dict[str, Path]:
    """Package an owned copy after removing its execute bits."""
    owned.binary.chmod(0o644)
    assert stat.S_IMODE(owned.binary.stat().st_mode) == 0o644, (
        "The test-owned binary must start without execute bits"
    )
    environment = dict(os.environ)
    return pkg_utils.package_project(
        owned.project,
        build,
        environment=pkg_utils.PackagingEnvironment(
            environment,
            functools.partial(shutil.which, path=environment.get("PATH", "")),
        ),
        request=pkg_utils.PackagingRequest(config, ("deb",)),
    )


@pytest.mark.skipif(
    sys.platform == "win32"
    or shutil.which("dpkg-deb") is None
    or not pkg_utils.HAS_PODMAN_RUNTIME
    or shutil.which("uv") is None,
    reason=(
        f"Linux package tools required. {pkg_utils.PODMAN_RUNTIME_RESULT.diagnostic}"
    ),
)
@pytest.mark.usefixtures("uncapture_if_verbose")
def test_package_cli_stages_binary_with_executable_permissions(
    packaging_project_paths: pkg_utils.PackagingProject,
    build_artefacts: pkg_utils.BuildArtefacts,
    packaging_config: pkg_utils.PackagingConfig,
) -> None:
    """The package action makes a test-owned binary executable.

    Parameters
    ----------
    packaging_project_paths : PackagingProject
        Owned source clone and its borrowed frozen output root.
    build_artefacts : BuildArtefacts
        Built binary and generated man page consumed by the package operation.
    packaging_config : PackagingConfig
        Package metadata used to identify and inspect the resulting executable.
    """
    with _owned_binary_project(
        packaging_project_paths, build_artefacts, packaging_config
    ) as owned:
        assert owned.borrowed_binary.read_bytes() == owned.borrowed_bytes, (
            "Preparing the test copy must retain the borrowed binary bytes"
        )
        assert (
            stat.S_IMODE(owned.borrowed_binary.stat().st_mode) == owned.borrowed_mode
        ), "Preparing the test copy must retain the borrowed binary mode"

        packages = _package_without_execute_permission(
            owned, build_artefacts, packaging_config
        )

        assert stat.S_IMODE(owned.binary.stat().st_mode) == 0o755, (
            "The package action must make the test-owned binary executable"
        )
        assert owned.borrowed_binary.read_bytes() == owned.borrowed_bytes, (
            "Packaging must not change the borrowed binary bytes"
        )
        assert (
            stat.S_IMODE(owned.borrowed_binary.stat().st_mode) == owned.borrowed_mode
        ), "Packaging must not change the borrowed binary mode"
        deb_path = packages.get("deb")
        assert deb_path is not None, "expected deb package to be produced"
        with tempfile.TemporaryDirectory() as td:
            run_cmd(local["dpkg-deb"]["-x", str(deb_path), td])
            extracted = Path(td, "usr/bin", packaging_config.bin_name)
            assert extracted.is_file(), "The deb must contain the packaged binary"
            mode = extracted.stat().st_mode & 0o777
            assert mode == 0o755, f"expected 0o755 permissions but found {oct(mode)}"

    assert not owned.binary.exists(), (
        "The test-owned target must be removed after packaging"
    )
    assert owned.borrowed_binary.read_bytes() == owned.borrowed_bytes, (
        "The borrowed binary must remain unchanged after owned-target cleanup"
    )
    assert stat.S_IMODE(owned.borrowed_binary.stat().st_mode) == owned.borrowed_mode, (
        "Owned-target cleanup must retain the borrowed binary mode"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Unix permissions require POSIX")
def test_package_failure_cleans_owned_binary_without_changing_borrowed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed child removes its owned copy while retaining borrowed source.

    Parameters
    ----------
    tmp_path : Path
        Pytest-owned name used to isolate the repository-target fixture directory.
    monkeypatch : pytest.MonkeyPatch
        Replaces provisioning and the package child with controlled boundaries.
    """
    parent = REPOSITORY / "target" / "pytest-integration" / "permission-failure"
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f"{tmp_path.name}-", dir=parent
    ) as project_root:
        _assert_failed_package_is_scoped(Path(project_root), monkeypatch)


def _assert_failed_package_is_scoped(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check harness cleanup is confined to its test-owned target root."""
    source = project_root / "source"
    source.mkdir()
    borrowed_root = project_root / "borrowed-output"
    project = pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
        target_root=borrowed_root,
    )
    config = pkg_utils.DEFAULT_CONFIG
    build = pkg_utils.BuildArtefacts(
        target=pkg_utils.DEFAULT_TARGET, man_page=source / "manual.1"
    )
    borrowed = pkg_utils._built_binary_path(project, build, config)
    borrowed.parent.mkdir(parents=True)
    borrowed.write_bytes(b"synthetic executable")
    borrowed.chmod(0o750)
    original_bytes = borrowed.read_bytes()
    original_mode = stat.S_IMODE(borrowed.stat().st_mode)

    @contextlib.contextmanager
    def available_nfpm(
        _project_dir: Path,
        _version: object,
        *,
        process_environment: cabc.MutableMapping[str, str],
        find_executable: cabc.Callable[[str], str | None],
    ) -> cabc.Iterator[Path]:
        """Satisfy the provisioning boundary without external commands."""
        assert process_environment is not os.environ, "Provisioning needs a private map"
        assert callable(find_executable), "Provisioning needs an executable lookup"
        yield Path("nfpm")

    def fail_package(*_args: object, **_kwargs: object) -> str:
        """Raise at the real package child boundary after input composition."""
        raise ProcessExecutionError(
            ["uv", "run", project.package_script.as_posix()],
            1,
            "",
            "simulated package failure",
        )

    monkeypatch.setattr(pkg_utils, "ensure_nfpm", available_nfpm)
    monkeypatch.setattr(pkg_utils, "run_cmd", fail_package)
    with (
        pytest.raises(ProcessExecutionError, match="simulated package failure"),
        _owned_binary_project(project, build, config) as owned,
    ):
        _package_without_execute_permission(owned, build, config)
    assert not owned.binary.exists(), "Failure unwind must remove the test-owned binary"
    assert owned.borrowed_binary.read_bytes() == owned.borrowed_bytes, (
        "A failed package child must leave the borrowed source bytes unchanged"
    )
    assert stat.S_IMODE(owned.borrowed_binary.stat().st_mode) == owned.borrowed_mode, (
        "A failed package child must leave the borrowed source mode unchanged"
    )
    assert borrowed.read_bytes() == original_bytes, (
        "Failure unwind must preserve the borrowed binary bytes"
    )
    assert stat.S_IMODE(borrowed.stat().st_mode) == original_mode, (
        "Failure unwind must preserve the borrowed binary mode"
    )
