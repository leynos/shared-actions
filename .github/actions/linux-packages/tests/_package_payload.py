"""Inspect the payloads of built .deb and .rpm packages."""

from __future__ import annotations

import io
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

import pytest
from plumbum import local
from plumbum.commands.processes import ProcessExecutionError

from cmd_utils_importer import import_cmd_utils

run_cmd = import_cmd_utils().run_cmd


def _read_ar_members(path: Path) -> dict[str, bytes]:
    """Return the members of the ar archive at *path*."""
    data = path.read_bytes()
    magic = b"!<arch>\n"
    if not data.startswith(magic):
        pytest.fail(f"{path} is not an ar archive")
    members: dict[str, bytes] = {}
    offset = len(magic)
    while offset < len(data):
        header = data[offset : offset + 60]
        if len(header) != 60:
            pytest.fail(f"truncated ar header in {path}")
        name = header[:16].decode("ascii").strip().removesuffix("/")
        size = int(header[48:58].decode("ascii").strip())
        body_start = offset + 60
        body_end = body_start + size
        members[name] = data[body_start:body_end]
        offset = body_end + (size % 2)
    return members


def _extracted_entries(root: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits below *root* by absolute path."""
    entries: dict[str, tuple[bytes, int]] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        entries["/" + relative] = (path.read_bytes(), path.stat().st_mode & 0o7777)
    return entries


def deb_entries(deb_path: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits from a .deb package.

    Parameters
    ----------
    deb_path : Path
        Path to an existing ``.deb`` package.

    Returns
    -------
    dict[str, tuple[bytes, int]]
        Mapping from each absolute install path to its file bytes and
        permission bits masked to ``0o7777``.

    Notes
    -----
    Extracts with ``dpkg-deb -x`` when available, otherwise parses the
    package's ``ar`` archive and its ``data.tar`` member directly. A malformed
    archive fails the calling test through :func:`pytest.fail`.
    """
    dpkg_deb = shutil.which("dpkg-deb")
    if dpkg_deb is not None:
        with tempfile.TemporaryDirectory() as td:
            run_cmd(local[dpkg_deb]["-x", str(deb_path), td])
            return _extracted_entries(Path(td))

    members = _read_ar_members(deb_path)
    data_name = next((name for name in members if name.startswith("data.tar")), None)
    if data_name is None:
        pytest.fail(f"{deb_path} has no data.tar member")
    with tarfile.open(fileobj=io.BytesIO(members[data_name]), mode="r:*") as archive:
        entries: dict[str, tuple[bytes, int]] = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            parts = PurePosixPath(member.name).parts
            entries["/" + "/".join(parts)] = (
                handle.read(),
                member.mode & 0o7777,
            )
        return entries


def _rpm_modes(rpm_path: Path) -> dict[str, int]:
    """Return RPM header file modes keyed by installed path."""
    rpm = shutil.which("rpm")
    if rpm is None:
        return {}
    try:
        output = run_cmd(
            local[rpm][
                "-qp",
                "--qf",
                "[%{FILEMODES:octal} %{FILENAMES}\n]",
                str(rpm_path),
            ]
        )
    except ProcessExecutionError:
        return {}
    modes: dict[str, int] = {}
    for line in str(output).splitlines():
        mode_text, _, name = line.partition(" ")
        if name:
            modes[name] = int(mode_text, 8) & 0o7777
    return modes


def rpm_entries(rpm_path: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits from an RPM package.

    Parameters
    ----------
    rpm_path : Path
        Path to an existing ``.rpm`` package.

    Returns
    -------
    dict[str, tuple[bytes, int]]
        Mapping from each absolute install path to its file bytes and
        permission bits masked to ``0o7777``.

    Notes
    -----
    Requires ``rpm2cpio`` and ``cpio`` on ``PATH``; without them the calling
    test is skipped. Extraction runs ``rpm2cpio | cpio -idm``. When ``rpm`` is
    available, its header modes replace the modes cpio recorded, preserving
    special bits.
    """
    rpm2cpio = shutil.which("rpm2cpio")
    cpio = shutil.which("cpio")
    if rpm2cpio is None or cpio is None:
        pytest.skip("rpm2cpio and cpio are required to inspect RPM payloads")
    with tempfile.TemporaryDirectory() as td:
        with local.cwd(td):
            (
                local[rpm2cpio][str(rpm_path)]
                | local[cpio]["-idm", "--quiet", "--no-absolute-filenames"]
            ).run(retcode=(0, 1))
        entries = _extracted_entries(Path(td))
    for name, mode in _rpm_modes(rpm_path).items():
        if name in entries:
            entries[name] = (entries[name][0], mode)
    return entries


__all__ = ["deb_entries", "rpm_entries"]
