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
import types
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
    """Replace installer module dependencies while preserving parent PATH/version."""
    parent_values = os.environ.get("PATH"), os.environ.get("NFPM_VERSION")
    environment = {"PATH": ORIGINAL_PATH}
    monkeypatch.setattr(pkg_utils, "os", types.SimpleNamespace(environ=environment))
    monkeypatch.setattr(
        pkg_utils, "shutil", types.SimpleNamespace(which=lambda _name: None)
    )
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
    """A failed checksums.txt request raises the download-specific error."""
    installer.stub_downloads(fail_checksums=True)
    checks_url = (
        "https://github.com/goreleaser/nfpm/releases/download/v2.44.1/checksums.txt"
    )
    with (
        pytest.raises(pkg_utils.ChecksumDownloadError) as raised,
        pkg_utils.ensure_nfpm(tmp_path),
    ):
        pass
    assert raised.value.url == checks_url
    assert checks_url in str(raised.value)


def test_ensure_nfpm_errors_when_checksum_entry_missing(
    installer: _InstallerRig, tmp_path: Path
) -> None:
    """A readable manifest lacking the selected archive raises its concrete error."""
    installer.stub_downloads(checksum_text="deadbeef  other_asset.tar.gz\n")
    with (
        pytest.raises(pkg_utils.ChecksumManifestEntryMissingError) as raised,
        pkg_utils.ensure_nfpm(tmp_path),
    ):
        pass
    assert raised.value.asset == "nfpm_2.44.1_Linux_x86_64.tar.gz"
    assert "missing entry" in str(raised.value)


def test_checksum_file_read_error_retains_the_manifest_url(
    installer: _InstallerRig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A successful command without its output file reports a checksum-read error."""
    checks_url = "https://example.test/checksums.txt"
    monkeypatch.setattr(pkg_utils, "run_cmd", lambda *_args, **_kwargs: "")
    with pytest.raises(pkg_utils.ChecksumReadError) as raised:
        pkg_utils._read_nfpm_checksums(checks_url, tmp_path / "checksums.txt")
    assert raised.value.url == checks_url
    assert isinstance(raised.value.__cause__, OSError)
    assert installer.environment == {"PATH": ORIGINAL_PATH}


def test_checksum_mismatch_prevents_archive_installation(
    installer: _InstallerRig, tmp_path: Path
) -> None:
    """The real archive verifier rejects a digest before extraction or installation."""
    wrong_digest = "0" * 64
    asset = "nfpm_2.44.1_Linux_x86_64.tar.gz"
    installer.stub_downloads(checksum_text=f"{wrong_digest}  {asset}\n")
    with (
        pytest.raises(pkg_utils.ChecksumMismatchError) as raised,
        pkg_utils.ensure_nfpm(tmp_path),
    ):
        pass
    assert f"expected {wrong_digest}" in str(raised.value)
    assert f"computed {ARCHIVE_DIGEST}" in str(raised.value)
    commands = [call[0] for call in installer.calls]
    assert commands == ["uname", "uname", "curl", "curl"], (
        "Checksum rejection must precede archive extraction and installation"
    )


@pytest.mark.parametrize("override", [None, "v9.8.7"], ids=["pinned", "environment"])
def test_selected_version_controls_release_url_and_asset(
    installer: _InstallerRig, tmp_path: Path, override: str | None
) -> None:
    """The pinned default and NFPM_VERSION select verified release downloads."""
    version = override or DEFAULT_VERSION
    if override is not None:
        installer.environment["NFPM_VERSION"] = override
    asset = f"nfpm_{version[1:]}_Linux_x86_64.tar.gz"
    installer.stub_downloads(checksum_text=f"{ARCHIVE_DIGEST}  {asset}\n")
    before = installer.environment.copy()
    tools = tmp_path / "dist" / ".tools"
    with pkg_utils.ensure_nfpm(tmp_path) as executable:
        assert executable == tools / "nfpm"
        assert installer.environment["PATH"] == f"{tools.as_posix()}:{ORIGINAL_PATH}"
    assert installer.environment == before
    urls = [
        argument
        for call in installer.calls
        for argument in call
        if argument.startswith("https://")
    ]
    base_url = f"https://github.com/goreleaser/nfpm/releases/download/{version}"
    assert urls == [f"{base_url}/{asset}", f"{base_url}/checksums.txt"]
    assert [call[0] for call in installer.calls][-2:] == ["tar", "install"], (
        "A matching manifest must allow extraction and installation"
    )


class _ScopeBodyError(RuntimeError):
    """Represent a failure in a caller after the PATH scope has been entered."""


def _exercise_path_scope(
    tools: Path, environment: dict[str, str], expected: str, *, fail: bool
) -> None:
    """Observe the scoped PATH and optionally fail through its cleanup."""
    with pkg_utils._nfpm_path_scope(tools):
        assert environment["PATH"] == expected
        if fail:
            raise _ScopeBodyError


@pytest.mark.parametrize("fail", [False, True], ids=["normal", "body-error"])
@pytest.mark.parametrize(
    "original", [None, "", ORIGINAL_PATH], ids=["unset", "empty", "set"]
)
def test_nfpm_path_scope_restores_original(
    installer: _InstallerRig, tmp_path: Path, original: str | None, *, fail: bool
) -> None:
    """Normal completion and failure unwinding restore every original PATH state."""
    if original is None:
        installer.environment.pop("PATH")
    else:
        installer.environment["PATH"] = original
    before = installer.environment.copy()
    expected = f"{tmp_path.as_posix()}:{original}" if original else tmp_path.as_posix()
    expectation = pytest.raises(_ScopeBodyError) if fail else contextlib.nullcontext()
    with expectation:
        _exercise_path_scope(tmp_path, installer.environment, expected, fail=fail)
    assert installer.environment == before
