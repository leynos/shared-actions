"""Check release selection stays at the packaging composition boundary."""

from __future__ import annotations

import typing as typ
from collections import UserDict
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest
from _nfpm_test_support import _FakeLocal

from test_support.nfpm_installation import _selected_nfpm_version

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from _nfpm_test_support import _FakeBoundCommand


class _RejectAmbientVersion(UserDict[str, str]):
    """Reject installer reads of NFPM_VERSION while allowing PATH scoping."""

    def __getitem__(self, key: str) -> str:
        """Reject the ambient version key and preserve ordinary mapping lookup."""
        if key == "NFPM_VERSION":
            message = "Installer must not read ambient NFPM_VERSION"
            raise AssertionError(message)
        return super().__getitem__(key)


@pytest.mark.parametrize(
    ("environment", "expected"),
    [({}, "v2.44.1"), ({"NFPM_VERSION": "v9.8.7"}, "v9.8.7")],
    ids=["pinned-default", "explicit-environment-override"],
)
def test_nfpm_version_selection_uses_supplied_environment(
    environment: dict[str, str], expected: str
) -> None:
    """The version selector reads its supplied mapping and preserves the default.

    Parameters
    ----------
    environment : dict[str, str]
        Explicit environment snapshot used by the packaging boundary.
    expected : str
        Release selected from the snapshot or pinned default.
    """
    assert _selected_nfpm_version("v2.44.1", environment) == expected, (
        "The explicit environment must select the override or pinned release"
    )


def _configure_install(
    monkeypatch: pytest.MonkeyPatch,
    environment: cabc.MutableMapping[str, str],
    installed: list[tuple[str, str]],
) -> None:
    """Replace installer dependencies and record explicitly selected releases."""
    monkeypatch.setattr(pkg_utils, "local", _FakeLocal())

    def run_command(command: _FakeBoundCommand) -> str:
        """Supply host identity for installer setup without running a process."""
        arguments = command.formulate()
        if arguments == ["uname", "-m"]:
            return "x86_64"
        if arguments == ["uname", "-s"]:
            return "Linux"
        pytest.fail(f"Unexpected installer command: {arguments}")

    def install(nfpm_path: Path, version: str, asset: str) -> None:
        """Record the selected archive and satisfy the retained tool path."""
        installed.append((version, asset))
        nfpm_path.write_bytes(b"authored nfpm executable")

    monkeypatch.setattr(pkg_utils, "run_cmd", run_command)
    monkeypatch.setattr(pkg_utils, "_install_nfpm_release", install)


def test_ensure_nfpm_default_ignores_ambient_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The pinned provider never asks the ambient mapping for NFPM_VERSION.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replaces installer dependencies with deterministic test doubles.
    tmp_path : Path
        Temporary project root that retains the provisioned executable.
    """
    environment = _RejectAmbientVersion(PATH="original-path", NFPM_VERSION="v9.8.7")
    installed: list[tuple[str, str]] = []
    _configure_install(monkeypatch, environment, installed)

    with pkg_utils.ensure_nfpm(
        tmp_path,
        process_environment=environment,
        find_executable=lambda _name: None,
    ) as executable:
        assert executable == tmp_path / "dist" / ".tools" / "nfpm", (
            "A missing PATH executable must use the retained project tool"
        )
    assert installed == [("v2.44.1", "nfpm_2.44.1_Linux_x86_64.tar.gz")], (
        "The default provider must use the pinned version without reading env"
    )
    assert environment["PATH"] == "original-path", (
        "Provisioning must restore the fixture environment PATH"
    )


def test_ensure_nfpm_resolves_provider_when_context_is_entered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A lazy provider sees the fixture mapping at provisioning time.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replaces installer dependencies with deterministic test doubles.
    tmp_path : Path
        Temporary project root that retains the provisioned executable.
    """
    environment = {"PATH": "original-path", "NFPM_VERSION": "v2.44.1"}
    installed: list[tuple[str, str]] = []
    _configure_install(monkeypatch, environment, installed)

    def provider() -> str:
        """Select the release from the current fixture environment."""
        return _selected_nfpm_version("v2.44.1", environment)

    scope = pkg_utils.ensure_nfpm(
        tmp_path,
        provider,
        process_environment=environment,
        find_executable=lambda _name: None,
    )
    environment["NFPM_VERSION"] = "v9.8.7"

    assert installed == [], "Creating the context must not invoke its version provider"
    with scope as executable:
        assert executable == tmp_path / "dist" / ".tools" / "nfpm", (
            "A missing PATH executable must use the retained project tool"
        )
    assert installed == [("v9.8.7", "nfpm_9.8.7_Linux_x86_64.tar.gz")], (
        "Context entry must resolve the provider against its current fixture map"
    )
    assert environment["PATH"] == "original-path", (
        "Provisioning must restore the fixture environment PATH"
    )


def test_ensure_nfpm_accepts_explicit_version_string(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Existing callers can still select a concrete release string.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replaces installer dependencies with deterministic test doubles.
    tmp_path : Path
        Temporary project root that retains the provisioned executable.
    """
    environment = {"PATH": "original-path"}
    installed: list[tuple[str, str]] = []
    _configure_install(monkeypatch, environment, installed)

    with pkg_utils.ensure_nfpm(
        tmp_path,
        "v8.7.6",
        process_environment=environment,
        find_executable=lambda _name: None,
    ):
        pass

    assert installed == [("v8.7.6", "nfpm_8.7.6_Linux_x86_64.tar.gz")], (
        "A concrete version must remain a supported ensure_nfpm argument"
    )


def test_packaging_project_binds_snapshot_to_lazy_nfpm_provider() -> None:
    """The shared fixture captures selection input but defers selection."""
    environment = {"NFPM_VERSION": "v2.44.1"}

    project = pkg_utils.packaging_project(process_environment=environment)
    environment["NFPM_VERSION"] = "v9.8.7"

    assert project.nfpm_version_provider is not None, (
        "The fixture project must carry its version provider"
    )
    assert project.nfpm_version_provider() == "v2.44.1", (
        "The composition root provider must use its captured environment snapshot"
    )


def _fail_existing_installation() -> None:
    """Fail if an existing executable reaches the release installer."""
    message = "Existing executable must bypass installation"
    pytest.fail(message)


def _forbidden_nfpm_version() -> str:
    """Reject release selection when an existing NFPM executable is reused."""
    message = "A retained executable must bypass version selection"
    pytest.fail(message)


def _forbidden_nfpm_command(_command: _FakeBoundCommand) -> str:
    """Reject host discovery when an existing NFPM executable is reused."""
    message = "A retained executable must bypass host discovery"
    pytest.fail(message)


def _forbidden_nfpm_install(_path: Path, _version: str, _asset: str) -> None:
    """Reject release installation when an existing NFPM executable is reused."""
    message = "A retained executable must bypass release installation"
    pytest.fail(message)


def test_existing_nfpm_executable_bypasses_release_provisioning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An existing executable bypasses lazy selection and provisioning.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replaces PATH lookup and makes provisioning operations fail if called.
    tmp_path : Path
        Temporary project root passed to the context manager.
    """
    expected = Path("/usr/bin/nfpm")
    lookups: list[str] = []

    def find_executable(name: str) -> str | None:
        """Record executable lookup and return the authored host tool."""
        lookups.append(name)
        return str(expected) if name == "nfpm" else None

    def forbidden_version() -> str:
        """Fail if the existing executable invokes release selection."""
        message = "Existing executable must bypass version selection"
        pytest.fail(message)

    def forbidden_command(_command: _FakeBoundCommand) -> str:
        """Fail if the existing executable probes host tools."""
        message = "Existing executable must bypass command provisioning"
        pytest.fail(message)

    monkeypatch.setattr(pkg_utils, "run_cmd", forbidden_command)
    monkeypatch.setattr(
        pkg_utils,
        "_install_nfpm_release",
        lambda *_args: _fail_existing_installation(),
    )

    environment = {"PATH": "original-path"}
    with pkg_utils.ensure_nfpm(
        tmp_path,
        forbidden_version,
        process_environment=environment,
        find_executable=find_executable,
    ) as executable:
        assert executable == expected, (
            "The existing executable must bypass selection and provisioning"
        )
    assert lookups == ["nfpm"], "The injected lookup must resolve NFPM by name"


def test_retained_nfpm_reuses_executable_without_selecting_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reuse a retained local executable without host discovery.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Stub the initial installation and forbid further discovery or installation.
    tmp_path : Path
        Project directory that retains the executable between the two scopes.
    """
    environment = {"PATH": "original-path"}
    installed: list[tuple[str, str]] = []
    _configure_install(monkeypatch, environment, installed)
    provider_calls: list[str] = []

    def version_provider() -> str:
        """Record selection and provide the first provisioning version."""
        provider_calls.append("selected")
        return "v8.7.6"

    with pkg_utils.ensure_nfpm(
        tmp_path,
        version_provider,
        process_environment=environment,
        find_executable=lambda _name: None,
    ) as executable:
        nfpm_path = tmp_path / "dist" / ".tools" / "nfpm"
        assert executable == nfpm_path, "Provisioning must use the retained local path"
        assert environment["PATH"].startswith(nfpm_path.parent.as_posix()), (
            "The executable directory must be scoped onto PATH while in use"
        )
        assert environment["PATH"].endswith("original-path"), (
            "The original PATH entry must remain available inside the scope"
        )
    assert provider_calls == ["selected"], (
        "The first missing executable must resolve its version provider once"
    )
    assert installed == [("v8.7.6", "nfpm_8.7.6_Linux_x86_64.tar.gz")], (
        "The first context must provision the provider-selected release"
    )
    retained_bytes = nfpm_path.read_bytes()

    monkeypatch.setattr(pkg_utils, "run_cmd", _forbidden_nfpm_command)
    monkeypatch.setattr(pkg_utils, "_install_nfpm_release", _forbidden_nfpm_install)

    with pkg_utils.ensure_nfpm(
        tmp_path,
        _forbidden_nfpm_version,
        process_environment=environment,
        find_executable=lambda _name: None,
    ) as executable:
        assert executable == nfpm_path, "Reuse must select the existing project tool"
        assert environment["PATH"].startswith(nfpm_path.parent.as_posix()), (
            "The retained executable directory must be scoped onto PATH"
        )
        assert environment["PATH"].endswith("original-path"), (
            "The original PATH entry must remain available inside the scope"
        )
        assert executable.read_bytes() == retained_bytes, (
            "Reuse must leave the retained executable contents unchanged"
        )

    assert environment["PATH"] == "original-path", (
        "Each scope must restore the fixture environment PATH"
    )
    assert installed == [("v8.7.6", "nfpm_8.7.6_Linux_x86_64.tar.gz")], (
        "Reuse must not add another release installation"
    )
    assert nfpm_path.read_bytes() == retained_bytes, (
        "The retained executable contents must persist after reuse"
    )
