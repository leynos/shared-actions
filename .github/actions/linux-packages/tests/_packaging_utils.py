"""Compose packaging fixtures for Linux package and Rust release tests.

Delegate to test_support.nfpm_installation and test_support.packaging_targets.
Bind Polythene wrappers to captured command and refresh callbacks. Fixture
composition roots supply process controls and executable lookup explicitly.
"""

from __future__ import annotations

import contextlib
import functools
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
from test_support.packaging_commands import run_package_child as _run_package_child
from test_support.packaging_environment import (
    PackagingEnvironment as PackagingEnvironment,
)
from test_support.packaging_environment import (
    _package_child_environment,
    _package_input_variables,
)
from test_support.packaging_records import DEFAULT_REQUEST, PackagingRequest
from test_support.polythene_facade import _Dependencies as _PolytheneDependencies
from test_support.polythene_facade import make_polythene_facade
from test_support.polythene_support import (
    IsolationUnavailableError as IsolationUnavailableError,
)

ChecksumDownloadError = _nfpm.ChecksumDownloadError
ChecksumManifestEntryMissingError = _nfpm.ChecksumManifestEntryMissingError
ChecksumMismatchError = _nfpm.ChecksumMismatchError
ChecksumReadError = _nfpm.ChecksumReadError
_selected_nfpm_version = _nfpm._selected_nfpm_version
DEFAULT_CONFIG = _targets.DEFAULT_CONFIG
DEFAULT_TARGET = _targets.DEFAULT_TARGET
BuildArtefacts = _targets.BuildArtefacts
Command = _targets.Command
PackagingConfig = _targets.PackagingConfig
PackagingProject = _targets.PackagingProject
_build_child_environment = _targets._build_child_environment
_built_binary_path = _targets._built_binary_path
_effective_target_root = _targets._effective_target_root
_project_target_root = _targets._project_target_root
_reject_drive_relative_target = _targets._reject_drive_relative_target
_toolchain_install_lock = _targets._toolchain_install_lock
_validate_target_root = _targets._validate_target_root
packaging_project_scope = _targets.packaging_project_scope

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


def _probe_podman_runtime(
    timeout: float = 5.0,
) -> _polythene.PodmanProbeResult:
    """Probe Podman through the facade's current command dependencies."""
    return _polythene.probe_podman(
        executable=shutil.which("podman"),
        probe=lambda executable: (
            run_cmd(local[executable]["info"], method="run", timeout=timeout).returncode
        ),
    )


def packaging_project(
    *, process_environment: cabc.Mapping[str, str]
) -> PackagingProject:
    """Compose packaging sources and their lazy release-selection dependency.

    Parameters
    ----------
    process_environment : Mapping[str, str]
        Captured controls copied into the lazy release-selection provider.

    Returns
    -------
    PackagingProject
        Uncloned sources with a lazy NFPM provider and no frozen target root.
        Keep a cloned source scope alive while building or packaging.
    """
    environment = dict(process_environment)
    return _targets._packaging_project(
        Path(__file__).resolve(),
        DEFAULT_POLYTHENE_COMMAND,
        nfpm_version_provider=lambda: _selected_nfpm_version("v2.44.1", environment),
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
        Clone with a validated root. Keep its source scope alive through use.
    target : str
        Rust target triple passed to the build script.
    environment : Mapping[str, str]
        Captured child controls. Process values override Plumbum snapshots;
        build routing overrides the target root and selects Podman.
    config : PackagingConfig, optional
        Package metadata used to locate the generated man page.

    Returns
    -------
    BuildArtefacts
        Target triple and man page under the frozen root. The caller must keep
        its owner alive while consuming the returned path.

    Raises
    ------
    ValueError
        No frozen target root is available.
    FileNotFoundError
        No generated man page exists under the frozen root.
    RuntimeError
        Multiple legacy man-page matches exist.
    ProcessExecutionError
        Toolchain installation or build command fails.

    Examples
    --------
    ``environment={"RUSTDOC": "managed-rustdoc"}`` forwards the documentation
    wrapper while selecting the project's frozen root.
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
        man_src = _targets._resolve_man_page(target_root, target, config)
    return BuildArtefacts(target=target, man_page=man_src)


def package_project(
    project: PackagingProject,
    build: BuildArtefacts,
    *,
    environment: PackagingEnvironment,
    request: PackagingRequest = DEFAULT_REQUEST,
) -> dict[str, Path]:
    """Remove earlier package outputs, then package the built project.

    Before running the child, remove existing .deb and .rpm outputs from
    project.project_dir/dist for this package name.

    Parameters
    ----------
    project : PackagingProject
        Clone with a validated root. Keep its source scope alive through use.
    build : BuildArtefacts
        Target triple and generated man page from the completed build.
    environment : PackagingEnvironment
        Immutable process controls and executable lookup supplied by the fixture.
    request : PackagingRequest, optional
        Package metadata and formats; blank formats are dropped and duplicates
        are removed in first-seen order.

    Returns
    -------
    dict[str, Path]
        Package paths keyed by format. Empty normalized input returns an empty
        mapping without resolving a target or invoking tools.

    Raises
    ------
    ValueError
        A nonempty request has no frozen target root.
    ProcessExecutionError
        Packaging or nFPM provisioning fails; its checksum errors also propagate.
    OSError
        Tool lookup, output removal or creating the package child fails.
    typer.Exit
        A requested package output cannot be matched uniquely.

    Examples
    --------
    ``PackagingRequest(formats=(" DEB ", "deb"))`` requests one deb package
    and returns its path under the ``"deb"`` key.
    """
    ordered_formats = _targets._normalized_package_formats(request.formats)
    if not ordered_formats:
        return {}
    target_root = _project_target_root(project)

    process_environment = dict(environment.process_environment)
    config = request.config
    with local.cwd(project.project_dir):
        _targets._remove_previous_packages(project.project_dir, config)
        provider = project.nfpm_version_provider
        version = _nfpm._default_nfpm_version if provider is None else provider
        with ensure_nfpm(
            project.project_dir,
            version,
            process_environment=process_environment,
            find_executable=environment.find_executable,
        ):
            env_vars = _package_input_variables(
                target_root, build, PackagingRequest(config, tuple(ordered_formats))
            )
            child_environment = _package_child_environment(
                process_environment, env_vars
            )
            _run_package_child(project, child_environment, environment.find_executable)

        return _packaged_outputs(project.project_dir, config, ordered_formats)


def _refresh_registry_image(image: str, *, runner: cabc.Callable[..., str]) -> None:
    """Refresh an image through the facade's current command dependencies."""
    runner(local["podman"]["pull", image])


def _packaged_outputs(
    project_dir: Path, config: PackagingConfig, formats: typ.Iterable[str]
) -> dict[str, Path]:
    """Use the facade's artefact matcher for the requested package outputs."""
    return _targets._packaged_outputs(
        project_dir, config, formats, matcher=unique_match
    )


def _run_tool_command(
    arguments: cabc.Sequence[str | Path], *, runner: cabc.Callable[..., str]
) -> str:
    """Execute command words using the explicitly supplied runner."""
    executable, *args = arguments
    return runner(local[str(executable)][tuple(args)])


def _read_nfpm_checksums(checks_url: str, sums_path: Path) -> str:
    """Read checksums through the facade's current command dependencies."""
    return _nfpm._read_nfpm_checksums(
        checks_url,
        sums_path,
        run_command=functools.partial(_run_tool_command, runner=run_cmd),
    )


def _install_nfpm_release(nfpm_path: Path, version: str, asset: str) -> None:
    """Install the selected release through the facade's current command runner."""
    _nfpm._install_nfpm_release(
        nfpm_path,
        version,
        asset,
        run_command=functools.partial(_run_tool_command, runner=run_cmd),
    )


_nfpm_path_scope = _nfpm._nfpm_path_scope


@contextlib.contextmanager
def ensure_nfpm(
    project_dir: Path,
    version: str | cabc.Callable[[], str] = _nfpm._default_nfpm_version,
    *,
    process_environment: cabc.MutableMapping[str, str],
    find_executable: cabc.Callable[[str], str | None],
) -> typ.Iterator[Path]:
    """Keep an NFPM executable available for the duration of a context.

    Parameters
    ----------
    project_dir : Path
        Project whose dist/.tools directory retains a downloaded executable.
    version : str or Callable[[], str], optional
        Release or lazy provider, defaulting to the pinned v2.44.1 release.
        Providers run only when an executable must be provisioned.
    process_environment : MutableMapping[str, str]
        Explicit tool PATH mapping, restored when the scope exits.
    find_executable : Callable[[str], str or None]
        Resolve nFPM using the composition root's captured PATH.

    Yields
    ------
    Path
        Existing PATH executable or the retained project-local NFPM path.

    Raises
    ------
    ChecksumDownloadError, ChecksumReadError
        Manifest download or reading fails.
    ChecksumManifestEntryMissingError, ChecksumMismatchError
        The archive is missing from its manifest or its digest differs.
    ProcessExecutionError, OSError
        Tool execution or filesystem operations fail.

    Examples
    --------
    ``ensure_nfpm(project_dir, process_environment=env, find_executable=lookup)``
    yields the available tool and restores ``env`` on context exit.
    """
    existing = find_executable("nfpm")
    if existing is not None:
        yield Path(existing)
        return

    tools_dir = project_dir / "dist" / ".tools"
    nfpm_path = tools_dir / "nfpm"
    if not nfpm_path.exists():
        if callable(version):
            version = version()
        host_arch = run_cmd(local["uname"]["-m"]).strip()
        host_os = run_cmd(local["uname"]["-s"]).strip()
        asset = _nfpm._nfpm_asset_name(version, host_os=host_os, host_arch=host_arch)
        tools_dir.mkdir(parents=True, exist_ok=True)
        _install_nfpm_release(nfpm_path, version, asset)

    with _nfpm_path_scope(tools_dir, process_environment):
        yield nfpm_path


_polythene_facade = make_polythene_facade(
    _PolytheneDependencies(
        run_tool_command=functools.partial(_run_tool_command, runner=run_cmd),
        refresh_registry_image=functools.partial(
            _refresh_registry_image, runner=run_cmd
        ),
    )
)
PolytheneRootfs = _polythene_facade.rootfs_type
polythene_cmd = _polythene_facade.command
polythene_exec = _polythene_facade.execute
polythene_rootfs = _polythene_facade.rootfs
