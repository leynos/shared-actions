"""Exercise nfpm release verification and scoped PATH changes through command doubles.

The shared downloader writes fixed archive/checksum files while the real
_packaging_utils installer owns verification and cleanup. Module-level doubles
isolate its environment and command lookup from the parent process.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import hashlib
import os
import typing as typ

import _packaging_utils as pkg_utils
import pytest
from _nfpm_test_support import _FakeBoundCommand, _FakeLocal, _make_fake_run_cmd

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

DEFAULT_VERSION = "v2.44.1"
ORIGINAL_PATH = "/original/bin:/fallback/bin"
ARCHIVE_DIGEST = hashlib.sha256(b"dummy nfpm archive").hexdigest()


@dc.dataclass(slots=True)
class _InstallerRig:
    """Record authored command calls against an isolated installer environment."""

    monkeypatch: pytest.MonkeyPatch
    environment: dict[str, str]
    calls: list[list[str]] = dc.field(default_factory=list)

    @staticmethod
    def find_executable(_name: str) -> str | None:
        """Model an NFPM executable that is absent from the host PATH."""
        return None

    def ensure_nfpm(
        self,
        project_dir: Path,
        version: str | cabc.Callable[[], str] = DEFAULT_VERSION,
    ) -> contextlib.AbstractContextManager[Path]:
        """Create an NFPM scope with this fixture's explicit dependencies.

        Parameters
        ----------
        project_dir : Path
            Project directory used for the retained NFPM executable.
        version : str or Callable, optional
            Concrete release or lazy release provider.

        Returns
        -------
        AbstractContextManager[Path]
            Scope yielding the available executable and restoring PATH.
        """
        return pkg_utils.ensure_nfpm(
            project_dir,
            version,
            process_environment=self.environment,
            find_executable=self.find_executable,
        )

    def stub_downloads(
        self, *, checksum_text: str | None = None, fail_checksums: bool = False
    ) -> None:
        """Install the existing downloader double and record its commands."""
        fake = _make_fake_run_cmd(
            checksum_text=checksum_text, fail_checksums=fail_checksums
        )

        def record_command(
            command: _FakeBoundCommand, *args: object, **kwargs: object
        ) -> str:
            """Record the command before forwarding to its authored response."""
            self.calls.append(command.formulate())
            return fake(command, *args, **kwargs)

        self.monkeypatch.setattr(pkg_utils, "run_cmd", record_command)


@pytest.fixture
def installer(monkeypatch: pytest.MonkeyPatch) -> cabc.Iterator[_InstallerRig]:
    """Replace module dependencies while preserving parent PATH and nFPM version.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Scoped fixture for replacing installer dependencies.

    Yields
    ------
    _InstallerRig
        Recorder for isolated installer commands and its module-local environment.
    """
    parent_values = os.environ.get("PATH"), os.environ.get("NFPM_VERSION")
    environment = {"PATH": ORIGINAL_PATH}
    monkeypatch.setattr(pkg_utils, "local", _FakeLocal())
    rig = _InstallerRig(monkeypatch, environment)
    rig.stub_downloads()
    yield rig
    assert (os.environ.get("PATH"), os.environ.get("NFPM_VERSION")) == parent_values, (
        "Installer unit tests must preserve the parent process environment"
    )


def test_ensure_nfpm_raises_when_checksum_download_fails(
    installer: _InstallerRig, tmp_path: Path
) -> None:
    """A failed checksums.txt request raises the download-specific error.

    Parameters
    ----------
    installer : _InstallerRig
        Isolated command recorder configured for this test.
    tmp_path : Path
        Temporary project directory passed to the installer.
    """
    installer.stub_downloads(fail_checksums=True)
    checks_url = (
        "https://github.com/goreleaser/nfpm/releases/download/v2.44.1/checksums.txt"
    )
    with (
        pytest.raises(pkg_utils.ChecksumDownloadError) as raised,
        installer.ensure_nfpm(tmp_path),
    ):
        pass
    assert raised.value.url == checks_url, (
        "Download errors must retain the manifest URL"
    )
    assert checks_url in str(raised.value), (
        "The download error must name the failed URL"
    )


def test_ensure_nfpm_errors_when_checksum_entry_missing(
    installer: _InstallerRig, tmp_path: Path
) -> None:
    """A readable manifest lacking the selected archive raises its concrete error.

    Parameters
    ----------
    installer : _InstallerRig
        Isolated installer commands and module-local environment.
    tmp_path : Path
        Temporary project directory used by the installer.
    """
    installer.stub_downloads(checksum_text="deadbeef  other_asset.tar.gz\n")
    with (
        pytest.raises(pkg_utils.ChecksumManifestEntryMissingError) as raised,
        installer.ensure_nfpm(tmp_path),
    ):
        pass
    assert raised.value.asset == "nfpm_2.44.1_Linux_x86_64.tar.gz", (
        "The missing-entry error must retain the selected archive name"
    )
    assert "missing entry" in str(raised.value), (
        "The error must identify a missing manifest entry"
    )


def test_checksum_file_read_error_retains_the_manifest_url(
    installer: _InstallerRig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A successful command without its output file reports a checksum-read error.

    Parameters
    ----------
    installer : _InstallerRig
        Shared fixture whose environment must remain unchanged.
    monkeypatch : pytest.MonkeyPatch
        Scoped replacement for the file-reading command.
    tmp_path : Path
        Temporary location of the absent checksum file.
    """
    checks_url = "https://example.test/checksums.txt"
    monkeypatch.setattr(pkg_utils, "run_cmd", lambda *_args, **_kwargs: "")
    with pytest.raises(pkg_utils.ChecksumReadError) as raised:
        pkg_utils._read_nfpm_checksums(checks_url, tmp_path / "checksums.txt")
    assert raised.value.url == checks_url, "Read errors must retain the manifest URL"
    assert isinstance(raised.value.__cause__, OSError), (
        "The underlying file read error must remain chained"
    )
    assert installer.environment == {"PATH": ORIGINAL_PATH}, (
        "The module-local PATH must remain unchanged"
    )


def test_checksum_mismatch_prevents_archive_installation(
    installer: _InstallerRig, tmp_path: Path
) -> None:
    """The real verifier rejects a digest before extraction or installation.

    Parameters
    ----------
    installer : _InstallerRig
        Isolated installer commands used to observe the rejection boundary.
    tmp_path : Path
        Temporary project directory for downloaded fixture files.
    """
    wrong_digest = "0" * 64
    asset = "nfpm_2.44.1_Linux_x86_64.tar.gz"
    installer.stub_downloads(checksum_text=f"{wrong_digest}  {asset}\n")
    with (
        pytest.raises(pkg_utils.ChecksumMismatchError) as raised,
        installer.ensure_nfpm(tmp_path),
    ):
        pass
    assert f"expected {wrong_digest}" in str(raised.value), (
        "The mismatch must show the expected digest"
    )
    assert f"computed {ARCHIVE_DIGEST}" in str(raised.value), (
        "The mismatch must show the computed digest"
    )
    commands = [call[0] for call in installer.calls]
    assert commands == ["uname", "uname", "curl", "curl"], (
        "Checksum rejection must precede archive extraction and installation"
    )


@pytest.mark.parametrize("override", [None, "v9.8.7"], ids=["pinned", "environment"])
def test_selected_version_controls_release_url_and_asset(
    installer: _InstallerRig, tmp_path: Path, override: str | None
) -> None:
    """The pinned default and NFPM_VERSION select verified release downloads.

    Parameters
    ----------
    installer : _InstallerRig
        Isolated installer dependencies and command recorder.
    tmp_path : Path
        Project directory used for the retained tool and download files.
    override : str or None
        Optional NFPM_VERSION value replacing the pinned release.
    """
    version = override or DEFAULT_VERSION
    if override is not None:
        installer.environment["NFPM_VERSION"] = override
    asset = f"nfpm_{version[1:]}_Linux_x86_64.tar.gz"
    installer.stub_downloads(checksum_text=f"{ARCHIVE_DIGEST}  {asset}\n")
    before = installer.environment.copy()
    tools = tmp_path / "dist" / ".tools"
    with installer.ensure_nfpm(
        tmp_path,
        lambda: pkg_utils._selected_nfpm_version(
            DEFAULT_VERSION, installer.environment
        ),
    ) as executable:
        assert executable == tools / "nfpm", (
            "The context must yield the installed project-local executable"
        )
        assert installer.environment["PATH"] == f"{tools.as_posix()}:{ORIGINAL_PATH}", (
            "The installed tool directory must lead the scoped PATH"
        )
    assert installer.environment == before, (
        "Exiting the tool context must restore all scoped values"
    )
    urls = [
        argument
        for call in installer.calls
        for argument in call
        if argument.startswith("https://")
    ]
    base_url = f"https://github.com/goreleaser/nfpm/releases/download/{version}"
    assert urls == [f"{base_url}/{asset}", f"{base_url}/checksums.txt"], (
        "Downloads must use the selected version and matching archive asset"
    )
    assert [call[0] for call in installer.calls][-2:] == ["tar", "install"], (
        "A matching manifest must allow extraction and installation"
    )


class _ScopeBodyError(RuntimeError):
    """Represent a failure in a caller after the PATH scope has been entered."""


def _exercise_path_scope(
    tools: Path, environment: dict[str, str], expected: str, *, fail: bool
) -> None:
    """Observe the scoped PATH and optionally fail through its cleanup.

    Parameters
    ----------
    tools : Path
        Directory prepended during the nFPM scope.
    environment : dict[str, str]
        Module-local environment mapping under test.
    expected : str
        PATH value visible while the scope is active.
    fail : bool
        Whether to raise after observing the scoped value.
    """
    with pkg_utils._nfpm_path_scope(tools, environment):
        assert environment["PATH"] == expected, (
            "The active PATH must begin with the scoped tool directory"
        )
        if fail:
            raise _ScopeBodyError


@pytest.mark.parametrize("fail", [False, True], ids=["normal", "body-error"])
@pytest.mark.parametrize(
    "original", [None, "", ORIGINAL_PATH], ids=["unset", "empty", "set"]
)
def test_nfpm_path_scope_restores_original(
    installer: _InstallerRig, tmp_path: Path, original: str | None, *, fail: bool
) -> None:
    """Normal completion and errors restore every original PATH state.

    Parameters
    ----------
    installer : _InstallerRig
        Fixture providing the module-local environment.
    tmp_path : Path
        Tool directory used during the scoped call.
    original : str or None
        Original PATH value, with ``None`` selecting the unset case.
    fail : bool
        Whether the scope body raises after observing PATH.
    """
    if original is None:
        installer.environment.pop("PATH")
    else:
        installer.environment["PATH"] = original
    before = installer.environment.copy()
    expected = f"{tmp_path.as_posix()}:{original}" if original else tmp_path.as_posix()
    expectation = pytest.raises(_ScopeBodyError) if fail else contextlib.nullcontext()
    with expectation:
        _exercise_path_scope(tmp_path, installer.environment, expected, fail=fail)
    assert installer.environment == before, (
        "The original PATH state must be restored after scope exit"
    )


@dc.dataclass(frozen=True, slots=True)
class _HostAsset:
    """One host platform and its expected NFPM release archive."""

    host_os: str
    host_arch: str
    asset: str


@pytest.mark.parametrize(
    "case",
    [
        _HostAsset("Linux", "aarch64", "nfpm_2.44.1_Linux_arm64.tar.gz"),
        _HostAsset("Linux", "arm64", "nfpm_2.44.1_Linux_arm64.tar.gz"),
        _HostAsset("Darwin", "arm64", "nfpm_2.44.1_Darwin_arm64.tar.gz"),
    ],
    ids=["linux-aarch64", "linux-arm64", "darwin-arm64"],
)
def test_ensure_nfpm_downloads_non_x86_64_asset(
    installer: _InstallerRig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: _HostAsset,
) -> None:
    """The observed host architecture determines the requested release URL.

    Parameters
    ----------
    installer : _InstallerRig
        Recorder for platform commands, downloads and installer actions.
    monkeypatch : pytest.MonkeyPatch
        Scoped replacement for the uname command provider.
    tmp_path : Path
        Temporary project directory used for installation.
    case : _HostAsset
        Operating system, architecture and expected archive for this host.
    """
    monkeypatch.setattr(
        pkg_utils,
        "local",
        _FakeLocal(host_os=case.host_os, host_arch=case.host_arch),
    )
    installer.stub_downloads(checksum_text=f"{ARCHIVE_DIGEST}  {case.asset}\n")
    with installer.ensure_nfpm(tmp_path):
        pass
    expected_url = (
        f"https://github.com/goreleaser/nfpm/releases/download/"
        f"{DEFAULT_VERSION}/{case.asset}"
    )
    downloads = [command for command in installer.calls if command[0] == "curl"]
    assert [command[1] for command in downloads] == ["-fsSL", "-fsSL"], (
        "The installer must request the archive and checksum manifest"
    )
    assert expected_url in downloads[0], (
        "The archive download must use the asset for the observed host"
    )
