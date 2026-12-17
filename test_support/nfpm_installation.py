"""Select and verify nfpm releases for packaging tests.

The action-local _packaging_utils.ensure_nfpm delegates asset selection,
checksum verification, installation and temporary PATH scoping here. The
fixture supplies the environment mapping for version selection. The facade
re-exports the checksum errors used by the installer tests.
"""

from __future__ import annotations

import contextlib
import hashlib
import subprocess
import tempfile
import typing as typ
from pathlib import Path

from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _default_nfpm_version() -> str:
    """Return the pinned release without reading ambient environment values."""
    return "v2.44.1"


def _selected_nfpm_version(default: str, environment: cabc.Mapping[str, str]) -> str:
    """Select the pinned or explicitly configured NFPM release."""
    return environment.get("NFPM_VERSION", default)


class ChecksumMismatchError(RuntimeError):
    """Report that a downloaded NFPM archive differs from its manifest.

    Parameters
    ----------
    expected : str
        SHA-256 digest recorded in the checksum manifest.
    actual : str
        SHA-256 digest computed from the downloaded archive.

    Notes
    -----
    Both digest values are retained in the exception message. The class does
    not expose them as separate attributes.
    """

    def __init__(self, expected: str, actual: str) -> None:
        """Create a checksum error containing both digest values.

        Parameters
        ----------
        expected : str
            Digest expected from the release manifest.
        actual : str
            Digest computed from the downloaded archive.
        """
        super().__init__(
            f"nfpm checksum mismatch: expected {expected} but computed {actual}"
        )


class ChecksumDownloadError(RuntimeError):
    """Report a failure downloading the NFPM checksum manifest.

    Attributes
    ----------
    url : str
        Release URL requested for the manifest.
    """

    def __init__(self, url: str) -> None:
        """Create a manifest download error.

        Parameters
        ----------
        url : str
            Manifest URL that failed to download.
        """
        self.url = url
        super().__init__(f"failed to download nfpm checksums from {url}")


class ChecksumReadError(RuntimeError):
    """Report a failure reading the downloaded NFPM checksum manifest.

    Attributes
    ----------
    url : str
        Release URL associated with the unreadable manifest.
    """

    def __init__(self, url: str) -> None:
        """Create a manifest read error.

        Parameters
        ----------
        url : str
            Manifest URL associated with the failed read.
        """
        self.url = url
        super().__init__(f"failed to read nfpm checksums from {url}")


class ChecksumManifestEntryMissingError(RuntimeError):
    """Report that the release manifest lacks the required archive entry.

    Attributes
    ----------
    url : str
        Release URL from which the manifest was downloaded.
    asset : str
        Archive filename whose checksum entry was not found.
    """

    def __init__(self, url: str, asset: str) -> None:
        """Create an error for a missing archive entry.

        Parameters
        ----------
        url : str
            Manifest URL checked for the archive digest.
        asset : str
            Expected archive filename absent from the manifest.
        """
        self.url = url
        self.asset = asset
        super().__init__(f"nfpm checksum manifest missing entry for {asset} from {url}")


def _nfpm_asset_name(version: str, *, host_os: str, host_arch: str) -> str:
    """Select a release archive from explicit host values with legacy fallbacks."""
    arch_map = {"x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}
    asset_arch = arch_map.get(host_arch, "x86_64")
    os_map = {"Linux": "Linux", "Darwin": "Darwin"}
    asset_os = os_map.get(host_os, "Linux")
    return f"nfpm_{version[1:]}_{asset_os}_{asset_arch}.tar.gz"


def _verify_nfpm_archive(
    tarball: Path, sums_text: str, asset: str, checks_url: str
) -> None:
    """Verify the archive against the first matching checksum-manifest entry."""
    expected_hash = next(
        (line.split()[0] for line in sums_text.splitlines() if asset in line), None
    )
    if expected_hash is None:
        raise ChecksumManifestEntryMissingError(checks_url, asset)
    if expected_hash:
        digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
        if digest.lower() != expected_hash.lower():
            raise ChecksumMismatchError(expected_hash, digest)


def _read_nfpm_checksums(
    checks_url: str,
    sums_path: Path,
    *,
    run_command: cabc.Callable[[cabc.Sequence[str | Path]], str],
) -> str:
    """Download and read the checksum manifest with its existing domain errors."""
    try:
        run_command(
            [
                "curl",
                "-fsSL",
                "--retry",
                "3",
                "--retry-connrefused",
                "--max-time",
                "60",
                checks_url,
                "-o",
                sums_path,
            ]
        )
    except (ProcessExecutionError, subprocess.CalledProcessError) as exc:
        raise ChecksumDownloadError(checks_url) from exc
    try:
        return sums_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ChecksumReadError(checks_url) from exc


def _install_nfpm_release(
    nfpm_path: Path,
    version: str,
    asset: str,
    *,
    run_command: cabc.Callable[[cabc.Sequence[str | Path]], str],
) -> None:
    """Download, verify and install one release while owning its temporary files."""
    base_url = f"https://github.com/goreleaser/nfpm/releases/download/{version}"
    with tempfile.TemporaryDirectory() as td:
        tarball = Path(td) / "nfpm.tgz"
        run_command(
            [
                "curl",
                "-fsSL",
                "--retry",
                "3",
                "--retry-connrefused",
                "--max-time",
                "120",
                f"{base_url}/{asset}",
                "-o",
                tarball,
            ]
        )
        checks_url = f"{base_url}/checksums.txt"
        sums_text = _read_nfpm_checksums(
            checks_url, Path(td) / "checksums.txt", run_command=run_command
        )
        _verify_nfpm_archive(tarball, sums_text, asset, checks_url)
        run_command(["tar", "-xzf", tarball, "-C", td, "nfpm"])
        run_command(["install", "-m", "0755", Path(td) / "nfpm", nfpm_path])


@contextlib.contextmanager
def _nfpm_path_scope(
    tools_dir: Path, environment: cabc.MutableMapping[str, str]
) -> typ.Iterator[None]:
    """Prepend the provisioned tools directory and restore PATH on every exit."""
    original_path = environment.get("PATH")
    tools = tools_dir.as_posix()
    existing_parts = original_path.split(":") if original_path else []
    filtered_parts = [part for part in existing_parts if part != tools]
    environment["PATH"] = (
        ":".join([tools, *filtered_parts]) if filtered_parts else tools
    )
    try:
        yield
    finally:
        if original_path is None:
            environment.pop("PATH", None)
        else:
            environment["PATH"] = original_path


__all__ = [
    "ChecksumDownloadError",
    "ChecksumManifestEntryMissingError",
    "ChecksumMismatchError",
    "ChecksumReadError",
]
