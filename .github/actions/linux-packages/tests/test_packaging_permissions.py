"""Check borrowed-file cleanup and package executable permission integration.

The failure oracle invokes the real permission-check body with packaging replaced
by a controlled failure, so it checks cleanup without requiring package tools.
"""

from __future__ import annotations

import shutil
import stat
import sys
import tempfile
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest
from plumbum import local

from cmd_utils_importer import import_cmd_utils

run_cmd = import_cmd_utils().run_cmd


@pytest.mark.skipif(
    sys.platform == "win32"
    or shutil.which("dpkg-deb") is None
    or not pkg_utils.HAS_PODMAN_RUNTIME
    or shutil.which("uv") is None,
    reason="dpkg-deb, podman runtime or uv not available",
)
@pytest.mark.usefixtures("uncapture_if_verbose")
def test_package_cli_stages_binary_with_executable_permissions(
    packaging_project_paths: pkg_utils.PackagingProject,
    build_artefacts: pkg_utils.BuildArtefacts,
    packaging_config: pkg_utils.PackagingConfig,
) -> None:
    """The chmod regression restores the borrowed binary after packaging exits.

    Parameters
    ----------
    packaging_project_paths : PackagingProject
        Owned source clone and its borrowed frozen output root.
    build_artefacts : BuildArtefacts
        Built binary and generated man page consumed by the package operation.
    packaging_config : PackagingConfig
        Package metadata used to identify and inspect the resulting executable.
    """
    binary = pkg_utils._built_binary_path(
        packaging_project_paths, build_artefacts, packaging_config
    )
    original_mode = stat.S_IMODE(binary.stat().st_mode)
    packages: dict[str, Path] = {}
    try:
        binary.chmod(0o644)
        assert stat.S_IMODE(binary.stat().st_mode) == 0o644, (
            "The test must exercise a borrowed binary without execute bits"
        )
        packages = pkg_utils.package_project(
            packaging_project_paths,
            build_artefacts,
            config=packaging_config,
            formats=("deb",),
        )
    finally:
        binary.chmod(original_mode)

    assert stat.S_IMODE(binary.stat().st_mode) == original_mode, (
        "The borrowed binary mode must be restored after successful packaging"
    )
    deb_path = packages.get("deb")
    assert deb_path is not None, "expected deb package to be produced"
    with tempfile.TemporaryDirectory() as td:
        run_cmd(local["dpkg-deb"]["-x", str(deb_path), td])
        extracted = Path(td, "usr/bin", packaging_config.bin_name)
        assert extracted.is_file(), "The deb must contain the packaged binary"
        mode = extracted.stat().st_mode & 0o777
        assert mode == 0o755, f"expected 0o755 permissions but found {oct(mode)}"


@pytest.mark.skipif(sys.platform == "win32", reason="Unix permissions require POSIX")
def test_permission_check_restores_borrowed_mode_on_package_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The actual permission check restores its borrowed file after failure.

    Parameters
    ----------
    tmp_path : Path
        Temporary source and synthetic borrowed-binary locations.
    monkeypatch : pytest.MonkeyPatch
        Replaces packaging with a failure before any external tool is invoked.
    """
    config = pkg_utils.DEFAULT_CONFIG
    source = tmp_path / "source"
    project = pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
        target_root=tmp_path / "borrowed-output",
    )
    build = pkg_utils.BuildArtefacts(
        target=pkg_utils.DEFAULT_TARGET, man_page=source / "manual.1"
    )
    binary = pkg_utils._built_binary_path(project, build, config)
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"synthetic executable")
    binary.chmod(0o750)

    def fail_package(*_args: object, **_kwargs: object) -> dict[str, Path]:
        """Fail at the actual package call before extraction or external commands."""
        message = "simulated package failure"
        raise RuntimeError(message)

    monkeypatch.setattr(pkg_utils, "package_project", fail_package)
    with pytest.raises(RuntimeError, match=r"^simulated package failure$"):
        test_package_cli_stages_binary_with_executable_permissions(
            project, build, config
        )
    assert stat.S_IMODE(binary.stat().st_mode) == 0o750, (
        "The permission check must restore the borrowed binary after failure"
    )
