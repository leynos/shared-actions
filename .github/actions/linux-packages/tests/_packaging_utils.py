"""Utility helpers shared by the packaging integration tests."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import os
import shutil
import sys
import typing as typ
from pathlib import Path

from plumbum import local
from syspath_hack import add_to_syspath

from cmd_utils_importer import import_cmd_utils

add_to_syspath(Path(__file__).resolve().parents[4])

from test_support import nfpm_installation as _nfpm
from test_support import packaging_targets as _targets
from test_support import polythene_support as _polythene

ChecksumDownloadError = _nfpm.ChecksumDownloadError
ChecksumManifestEntryMissingError = _nfpm.ChecksumManifestEntryMissingError
ChecksumMismatchError = _nfpm.ChecksumMismatchError
ChecksumReadError = _nfpm.ChecksumReadError
_nfpm_asset_name = _nfpm._nfpm_asset_name
_verify_nfpm_archive = _nfpm._verify_nfpm_archive
DEFAULT_CONFIG = _targets.DEFAULT_CONFIG
DEFAULT_TARGET = _targets.DEFAULT_TARGET
BuildArtefacts = _targets.BuildArtefacts
Command = _targets.Command
PackagingConfig = _targets.PackagingConfig
PackagingProject = _targets.PackagingProject
_build_child_environment = _targets._build_child_environment
_built_binary_path = _targets._built_binary_path
_effective_target_root = _targets._effective_target_root
_normalized_package_formats = _targets._normalized_package_formats
_project_target_root = _targets._project_target_root
_reject_drive_relative_target = _targets._reject_drive_relative_target
_remove_previous_packages = _targets._remove_previous_packages
_resolve_man_page = _targets._resolve_man_page
_toolchain_install_lock = _targets._toolchain_install_lock
_validate_target_root = _targets._validate_target_root
clone_packaging_project = _targets.clone_packaging_project
packaging_project_scope = _targets.packaging_project_scope
IsolationUnavailableError = _polythene.IsolationUnavailableError

if typ.TYPE_CHECKING:
    import collections.abc as cabc

run_cmd = import_cmd_utils().run_cmd

TESTS_ROOT = Path(__file__).resolve().parents[1]

add_to_syspath(TESTS_ROOT / "scripts")

from script_utils import unique_match

SCRIPTS_DIR = TESTS_ROOT.parent / "scripts"

add_to_syspath(SCRIPTS_DIR)

import architectures
import package

packaging_script = package

deb_arch_for_target = architectures.deb_arch_for_target

DEFAULT_POLYTHENE_COMMAND: Command = ("polythene",)


def _podman_runtime_available(timeout: float = 5.0) -> bool:
    """Probe Podman through the facade's current command dependencies."""
    return _polythene.podman_available(
        executable=shutil.which("podman"),
        probe=lambda executable: (
            run_cmd(local[executable]["info"], method="run", timeout=timeout).returncode
        ),
    )


HAS_PODMAN_RUNTIME: typ.Final[bool] = _podman_runtime_available()


def packaging_project() -> PackagingProject:
    """Return the filesystem layout for the packaging fixtures."""
    return _targets._packaging_project(
        Path(__file__).resolve(), DEFAULT_POLYTHENE_COMMAND
    )


def build_release_artefacts(
    project: PackagingProject,
    target: str,
    *,
    environment: cabc.Mapping[str, str],
    config: PackagingConfig = DEFAULT_CONFIG,
) -> BuildArtefacts:
    """Build the cloned project and locate its generated man page.

    Parameters
    ----------
    project : PackagingProject
        Owned clone with a validated frozen root; keep it alive until return.
        Borrowed targets remain available after its source scope closes.
    target : str
        Rust target triple passed to the build script.
    environment : Mapping[str, str]
        Captured child controls, copied without changing parent state. Merge
        Plumbum then process values before calling; build overrides target/engine.
    config : PackagingConfig, optional
        Package metadata used to locate the generated man page.

    Returns
    -------
    BuildArtefacts
        The target triple and man page found under the frozen target root.

    Raises
    ------
    ValueError
        The project has no frozen target root.
    FileNotFoundError
        No generated man page exists under that root.
    RuntimeError
        Legacy build outputs contain multiple matching man pages.
    ProcessExecutionError
        Toolchain installation or the build command fails.

    Examples
    --------
    With environment=controls, the child retains admission controls and uses
    project.target_root for compilation and man-page lookup.
    """
    target_root = _project_target_root(project)
    with local.cwd(project.project_dir):
        # Keep install and build together to avoid concurrent ~/.rustup races.
        with _toolchain_install_lock():
            run_cmd(
                local["rustup"][
                    "toolchain",
                    "install",
                    "1.89.0",
                    "--profile",
                    "minimal",
                    "--no-self-update",
                ],
                env=dict(environment),
            )
            run_cmd(
                local[sys.executable][project.build_script.as_posix(), target],
                env=_build_child_environment(
                    target_root,
                    {},
                    environment,
                    container_engine="podman",
                ),
            )
        man_src = _resolve_man_page(target_root, target, config)
    return BuildArtefacts(target=target, man_page=man_src)


def package_project(
    project: PackagingProject,
    build: BuildArtefacts,
    *,
    config: PackagingConfig = DEFAULT_CONFIG,
    formats: typ.Iterable[str] = ("deb",),
) -> dict[str, Path]:
    """Package the built project using its frozen external output root.

    Parameters
    ----------
    project : PackagingProject
        Owned clone with a validated frozen root; keep it alive until return.
        Borrowed targets remain available after its source scope closes.
    build : BuildArtefacts
        Target triple and generated man page from the completed build.
    config : PackagingConfig, optional
        Package metadata used by the child script and output lookup.
    formats : Iterable[str], optional
        Requested formats. Nonblank values are stripped, lowercased and
        deduplicated while preserving their first occurrence.

    Returns
    -------
    dict[str, Path]
        Generated package paths keyed by format. Empty normalized input returns
        an empty mapping before any packaging command is invoked.

    Raises
    ------
    ValueError
        A nonempty packaging request uses a project without a frozen target.
    ProcessExecutionError
        Packaging fails; NFPM errors documented by ensure_nfpm also propagate.
    typer.Exit
        A requested package output cannot be found uniquely.

    Examples
    --------
    For formats=(" DEB ", "deb"), package_project requests one deb package and
    returns its path under the "deb" key.
    """
    ordered_formats = _normalized_package_formats(formats)
    if not ordered_formats:
        return {}

    with local.cwd(project.project_dir):
        _remove_previous_packages(project.project_dir, config)
        with ensure_nfpm(project.project_dir):
            env_vars = {
                "INPUT_PACKAGE_NAME": config.name,
                "INPUT_BIN_NAME": config.bin_name,
                "INPUT_TARGET": build.target,
                "INPUT_VERSION": config.version,
                "INPUT_RELEASE": config.release,
                "INPUT_FORMATS": "\n".join(ordered_formats),
                "INPUT_MAN_PATHS": build.man_page.as_posix(),
                "INPUT_MAN_SECTION": "1",
                "INPUT_BINARY_DIR": str(_project_target_root(project)),
                "INPUT_OUTDIR": "dist",
                "INPUT_CONFIG_PATH": "dist/nfpm.yaml",
            }
            with local.env(**env_vars):
                run_cmd(local["uv"]["run", project.package_script.as_posix()])

        return _packaged_outputs(project.project_dir, config, ordered_formats)


@dc.dataclass(slots=True)
class PolytheneRootfs:
    """Descriptor for an exported polythene root filesystem."""

    command: Command
    uid: str
    store: Path

    def exec(self, *cmd: str) -> str:
        """Execute ``cmd`` inside the rootfs via polythene."""
        return polythene_exec(self.command, self.uid, self.store.as_posix(), *cmd)

    @property
    def root(self) -> Path:
        """Filesystem path to the exported root."""
        return self.store / self.uid


def polythene_cmd(polythene: Command, *args: str) -> str:
    """Execute ``polythene`` with ``uv run`` and return its output."""
    return _polythene.run_polythene(polythene, args, run_command=_run_tool_command)


def polythene_exec(polythene: Command, uid: str, store: str, *cmd: str) -> str:
    """Run a command inside the exported rootfs identified by ``uid``."""
    return polythene_cmd(polythene, "exec", uid, "--store", store, "--", *cmd)


def _refresh_registry_image(image: str) -> None:
    """Refresh an image through the facade's current command dependencies."""
    run_cmd(local["podman"]["pull", image])


@contextlib.contextmanager
def polythene_rootfs(
    polythene: Command, image: str, *, refresh_registry_image: bool = False
) -> typ.Iterator[PolytheneRootfs]:
    """Yield an exported rootfs, optionally refreshing its registry image first."""
    operations = _polythene.PolytheneOperations(
        command=polythene_cmd, execute=polythene_exec, refresh=_refresh_registry_image
    )
    with _polythene.rootfs_scope(
        polythene,
        image,
        refresh_registry_image=refresh_registry_image,
        operations=operations,
    ) as (uid, store):
        yield PolytheneRootfs(command=polythene, uid=uid, store=store)


def _packaged_outputs(
    project_dir: Path, config: PackagingConfig, formats: typ.Iterable[str]
) -> dict[str, Path]:
    """Use the facade's artifact matcher for the requested package outputs."""
    return _targets._packaged_outputs(
        project_dir, config, formats, matcher=unique_match
    )


def _run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
    """Build commands using the facade's current tool and runner dependencies."""
    executable, *args = arguments
    return run_cmd(local[str(executable)][tuple(args)])


def _read_nfpm_checksums(checks_url: str, sums_path: Path) -> str:
    """Read checksums through the facade's current command dependencies."""
    return _nfpm._read_nfpm_checksums(
        checks_url, sums_path, run_command=_run_tool_command
    )


def _install_nfpm_release(nfpm_path: Path, version: str, asset: str) -> None:
    """Install the selected release through the facade's current command runner."""
    _nfpm._install_nfpm_release(
        nfpm_path, version, asset, run_command=_run_tool_command
    )


@contextlib.contextmanager
def _nfpm_path_scope(tools_dir: Path) -> typ.Iterator[None]:
    """Scope PATH through the facade's current environment dependency."""
    with _nfpm._nfpm_path_scope(tools_dir, os.environ):
        yield


@contextlib.contextmanager
def ensure_nfpm(project_dir: Path, version: str = "v2.44.1") -> typ.Iterator[Path]:
    """Keep an NFPM executable available for the duration of a context.

    Parameters
    ----------
    project_dir : Path
        Project whose dist/.tools directory retains a downloaded executable.
    version : str, optional
        Default release, pinned to v2.44.1. NFPM_VERSION overrides this value
        when an executable must be provisioned.

    Yields
    ------
    Path
        Existing PATH executable or the retained project-local NFPM path.

    Raises
    ------
    ChecksumDownloadError, ChecksumReadError
        The release checksum manifest cannot be downloaded or read.
    ChecksumManifestEntryMissingError, ChecksumMismatchError
        The archive is missing from its manifest or has a different digest.
    ProcessExecutionError
        Archive download, extraction or installation fails.
    OSError
        Required filesystem operations fail.

    Notes
    -----
    Existing executables bypass provisioning. Downloads are removed before
    yielding; installed tools persist. PATH is restored on every context exit.

    Examples
    --------
    In ``with ensure_nfpm(project_dir) as executable``, executable names the
    available tool. A configured NFPM_VERSION selects its release while the
    context restores the original PATH on exit.
    """
    existing = shutil.which("nfpm")
    if existing is not None:
        yield Path(existing)
        return

    # Allow overriding the pinned version in CI environments.
    version = os.environ.get("NFPM_VERSION", version)
    host_arch = run_cmd(local["uname"]["-m"]).strip()
    host_os = run_cmd(local["uname"]["-s"]).strip()
    asset = _nfpm_asset_name(version, host_os=host_os, host_arch=host_arch)
    tools_dir = project_dir / "dist" / ".tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    nfpm_path = tools_dir / "nfpm"
    if not nfpm_path.exists():
        _install_nfpm_release(nfpm_path, version, asset)

    with _nfpm_path_scope(tools_dir):
        yield nfpm_path


__all__ = sorted(
    [
        *_targets.__all__,
        *_nfpm.__all__,
        *_polythene.__all__,
        "build_release_artefacts",
        "deb_arch_for_target",
        "HAS_PODMAN_RUNTIME",
        "ensure_nfpm",
        "package_project",
        "packaging_project",
        "polythene_cmd",
        "polythene_exec",
        "polythene_rootfs",
        "PolytheneRootfs",
    ],
    key=str.casefold,
)
