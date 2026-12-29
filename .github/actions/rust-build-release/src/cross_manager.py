"""Utilities for ensuring the `cross` tool is available."""

from __future__ import annotations

import hashlib
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import typer
from packaging import version as pkg_version
from plumbum import local
from plumbum.commands.processes import ProcessExecutionError
from utils import (
    UnexpectedExecutableError,
    ensure_allowed_executable,
    run_validated,
)

from cmd_utils_importer import import_cmd_utils

run_cmd = import_cmd_utils().run_cmd

_NON_HTTPS_ERROR = "non-HTTPS URL"
# Cross-check the official archive against the independent release inventory.
# https://github.com/taiki-e/install-action/blob/72c3ce8c13229c05980c8b8d810f42bc12148908/manifests/cross.json
_WINDOWS_SHA256 = {
    "0.2.5": "3d4d6dbebf448b1f6856c662b2b342db0a7f6827e91ed88e2bf0e5ca00a30a81",
}


def _download_https(url: str, destination: Path) -> None:
    """Download *url* to *destination*, enforcing HTTPS transport."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(_NON_HTTPS_ERROR)
    with urllib.request.urlopen(url) as response:  # noqa: S310
        destination.write_bytes(response.read())


def _compute_sha256(path: Path) -> str:
    """Compute the SHA-256 digest of *path*."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _get_cross_version(path: str) -> str | None:
    """Return the version reported by the cross binary at ``path``, or None."""
    try:
        cross_exec = ensure_allowed_executable(path, ("cross", "cross.exe"))
        result = run_validated(
            cross_exec,
            ["--version"],
            allowed_names=("cross", "cross.exe"),
        )
    except (
        OSError,
        ProcessExecutionError,
        UnexpectedExecutableError,
    ):
        return None
    fields = result.stdout.split(maxsplit=2)
    if result.returncode == 0 and len(fields) >= 2 and fields[0] == "cross":
        return fields[1]
    return None


def _extract_cross(archive_path: Path, destination: Path) -> None:
    """Copy one regular root member without trusting paths or archive links."""
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        expected = {"cross.exe", "cross-util.exe"}
        if (
            len(members) != len(expected)
            or {member.name for member in members} != expected
            or not all(member.isfile() for member in members)
        ):
            message = (
                "expected only regular cross.exe and cross-util.exe at archive root"
            )
            raise ValueError(message)
        source = archive.extractfile("cross.exe")
        if source is None:
            raise FileNotFoundError(destination)
        with source, destination.open("xb") as target:
            shutil.copyfileobj(source, target)


def _download_windows_archive(url: str, archive: Path) -> bool:
    """Allow source fallback only for missing or unavailable releases."""
    try:
        _download_https(url, archive)
    except urllib.error.HTTPError as exc:
        if exc.code not in {404, 410} and not 500 <= exc.code < 600:
            raise
        typer.echo(
            f"::warning:: Windows cross archive unavailable (HTTP {exc.code}). "
            "Falling back to locked Cargo installation.",
            err=True,
        )
        return False
    return True


def _verify_windows_archive(archive: Path, expected: str, version: str) -> Path:
    """Verify the digest before extraction and the version before replacement."""
    if _compute_sha256(archive) != expected:
        message = "downloaded cross archive hash mismatch"
        raise ValueError(message)
    candidate = archive.with_name("cross.exe")
    _extract_cross(archive, candidate)
    if _get_cross_version(str(candidate)) != version:
        message = "unexpected Windows cross version"
        raise ValueError(message)
    return candidate


def install_cross_release(required_version: str) -> bool:
    """Install a verified Windows release.

    Parameters
    ----------
    required_version : str
        Exact version requested by the build action.

    Returns
    -------
    bool
        True after atomic replacement, False only for an unavailable archive.

    Raises
    ------
    typer.Exit
        Missing trust data, failed verification or a local installation error.
    """
    expected = _WINDOWS_SHA256.get(required_version)
    if expected is None:
        typer.echo(
            f"::error:: no Windows archive digest for cross {required_version}",
            err=True,
        )
        raise typer.Exit(1)
    asset = "cross-x86_64-pc-windows-msvc.tar.gz"
    url = f"https://github.com/cross-rs/cross/releases/download/v{required_version}/{asset}"
    destination = Path.home() / ".cargo" / "bin" / "cross.exe"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmpdir:
            archive = Path(tmpdir) / asset
            if not _download_windows_archive(url, archive):
                return False
            candidate = _verify_windows_archive(archive, expected, required_version)
            candidate.replace(destination)
    except (OSError, ValueError, tarfile.TarError, EOFError) as exc:
        typer.echo(
            f"::error:: failed to install Windows cross archive: {exc}", err=True
        )
        raise typer.Exit(1) from exc
    typer.echo(f"Installed verified cross {required_version} from {url}")
    return True


def ensure_cross(required_cross_version: str) -> tuple[str | None, str | None]:
    """Ensure cross is installed and up to date."""

    def version_compare(installed: str, required: str) -> bool:
        """Return True when ``installed`` is at least ``required``."""
        return pkg_version.parse(installed) >= pkg_version.parse(required)

    cross_path = shutil.which("cross")
    cross_version = _get_cross_version(cross_path) if cross_path else None

    needs_install = cross_path is None or not version_compare(
        cross_version or "0", required_cross_version
    )

    if needs_install:
        if cross_path is None:
            typer.echo("Installing cross (not found)...")
        else:
            typer.echo(
                "Upgrading cross (found version "
                f"{cross_version}, required >= {required_cross_version})..."
            )
        installed = False
        if sys.platform == "win32":
            installed = install_cross_release(required_cross_version)
        if not installed:
            try:
                run_cmd(
                    local["cargo"][
                        "install",
                        "cross",
                        "--locked",
                        "--version",
                        required_cross_version,
                    ]
                )
            except ProcessExecutionError:
                try:
                    run_cmd(
                        local["cargo"][
                            "install",
                            "cross",
                            "--locked",
                            "--git",
                            "https://github.com/cross-rs/cross",
                            "--tag",
                            f"v{required_cross_version}",
                        ]
                    )
                except ProcessExecutionError:
                    if sys.platform == "win32":
                        typer.echo(
                            "::warning:: cross install failed; continuing without "
                            "cross",
                            err=True,
                        )
                        return None, None
                    raise
    else:
        typer.echo(f"Using cached cross ({cross_version})")

    cross_path = shutil.which("cross")
    cross_version = _get_cross_version(cross_path) if cross_path else None
    return cross_path, cross_version
