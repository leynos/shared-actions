"""Tests for the payload filesystem inspection boundary."""

from __future__ import annotations

import errno
import os
import pathlib
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from collections import abc as cabc
    from pathlib import Path


def test_read_only_inspection_queries_leave_entries_unchanged(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Confirm the read-only inspection protocol performs no writes."""
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    link = work / "entry-link"
    link.symlink_to(dist_xml)
    before_files = {
        entry.name: entry.read_bytes()
        for entry in work.iterdir()
        if not entry.is_symlink()
    }
    before_links = sorted(entry.name for entry in work.iterdir() if entry.is_symlink())

    assert inspection.lstat(dist_xml) is not None, "dist.xml should be inspectable"
    assert inspection.resolve(link) == dist_xml.resolve(), (
        "the link should resolve to dist.xml"
    )
    stored_target = inspection.readlink(link)
    assert stored_target.resolve() == dist_xml.resolve(), (
        "readlink should return a path to the stored target"
    )
    assert inspection.same_directory(work, work), (
        "the work directory should be the same directory"
    )

    after_files = {
        entry.name: entry.read_bytes()
        for entry in work.iterdir()
        if not entry.is_symlink()
    }
    after_links = sorted(entry.name for entry in work.iterdir() if entry.is_symlink())
    assert after_files == before_files, (
        f"read-only queries changed file contents: {before_files} -> {after_files}"
    )
    assert after_links == before_links, (
        f"read-only queries changed links: {before_links} -> {after_links}"
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(OSError(errno.EIO, "input/output error"), id="eio"),
        pytest.param(PermissionError(errno.EACCES, "permission denied"), id="eacces"),
    ],
)
def test_prepare_payload_fails_before_reset_when_probe_fails(
    payload_env: object,
    error: OSError,
) -> None:
    """Report probe lookup failures and leave the reset entry in place."""
    module = payload_env.module
    inspection_module = payload_env.load_module("_filesystem_inspection")
    tmp_path = payload_env.tmp_path
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    hard_link = work / "source.xml"
    try:
        os.link(dist_xml, hard_link)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    class _FailingInspector(inspection_module.VolumeInspector):
        """Inspection stub that fails the name-equivalence probe."""

        def lstat(self, path: Path) -> object:
            """Raise the injected error for the probe lookup only."""
            if path.name == hard_link.name and path.parent.parent == work:
                msg = f"Could not inspect additional file source path {path}: {error}"
                raise module.ActionError(msg)
            return super().lstat(path)

    def _failing_prober(scratch: Path, inspector: object) -> object:
        """Return a prober backed by the failing inspector."""
        return inspection_module.ScratchProber(
            scratch=scratch, inspector=_FailingInspector()
        )

    payload_env.monkeypatch.setattr(module, "ScratchProber", _failing_prober)

    with pytest.raises(module.ActionError, match="Could not inspect"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(hard_link),
        )

    assert dist_xml.exists(), (
        "the reset must not run when the source guard cannot inspect the volume"
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(OSError(errno.EIO, "input/output error"), id="eio"),
        pytest.param(PermissionError(errno.EACCES, "permission denied"), id="eacces"),
    ],
)
def test_volume_inspection_lstat_reports_unexpected_errors(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
) -> None:
    """Convert unexpected lstat failures into ActionError at the boundary."""
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    path = tmp_path / "source"
    original_lstat = pathlib.Path.lstat

    def _failing_lstat(self: pathlib.Path) -> os.stat_result:
        """Raise the injected error for the inspected path only."""
        if self == path:
            raise error
        return original_lstat(self)

    monkeypatch.setattr(pathlib.Path, "lstat", _failing_lstat)

    with pytest.raises(
        inspection_module.ActionError, match="Could not inspect"
    ) as excinfo:
        inspection.lstat(path)

    assert str(path) in str(excinfo.value), (
        f"the error should name the affected path {path}: {excinfo.value}"
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(FileNotFoundError(errno.ENOENT, "no such file"), id="enoent"),
        pytest.param(
            NotADirectoryError(errno.ENOTDIR, "not a directory"), id="enotdir"
        ),
    ],
)
def test_volume_inspection_lstat_treats_absence_as_none(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
) -> None:
    """Treat ENOENT and ENOTDIR as absence at the inspection boundary."""
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    path = tmp_path / "missing"
    original_lstat = pathlib.Path.lstat

    def _failing_lstat(self: pathlib.Path) -> os.stat_result:
        """Raise the injected absence error for the inspected path only."""
        if self == path:
            raise error
        return original_lstat(self)

    monkeypatch.setattr(pathlib.Path, "lstat", _failing_lstat)

    assert inspection.lstat(path) is None, (
        f"{error.__class__.__name__} should be reported as absence"
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(OSError(errno.EIO, "input/output error"), id="eio"),
        pytest.param(PermissionError(errno.EACCES, "permission denied"), id="eacces"),
    ],
)
def test_volume_inspection_probe_reports_unexpected_errors(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
) -> None:
    """Report unexpected probe lookup errors naming the affected path."""
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.ScratchProber(
        scratch=tmp_path, inspector=inspection_module.VolumeInspector()
    )
    candidate_name = "candidate.xml"
    original_lstat = pathlib.Path.lstat
    failing_paths: list[pathlib.Path] = []

    def _failing_lstat(self: pathlib.Path) -> os.stat_result:
        """Raise the injected error inside the temporary probe tree."""
        if self.name == candidate_name and self.parent.parent == tmp_path:
            failing_paths.append(self)
            raise error
        return original_lstat(self)

    monkeypatch.setattr(pathlib.Path, "lstat", _failing_lstat)

    with pytest.raises(
        inspection_module.ActionError, match="Could not inspect"
    ) as excinfo:
        inspection.probe_names_equivalent(candidate_name, "dist.xml")

    assert failing_paths, "the probe lookup should have failed"
    failing_path = failing_paths[0]
    assert str(failing_path) in str(excinfo.value), (
        f"the error should name the full probe path {failing_path}: {excinfo.value}"
    )
