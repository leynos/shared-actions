"""Tests for the staging-reset source guard."""

from __future__ import annotations

import errno
import os
import pathlib
import sys
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from collections import abc as cabc
    from pathlib import Path

    _AliasLayout = cabc.Callable[
        [Path, cabc.Callable[..., Path]], tuple[Path, Path, Path, str]
    ]
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)


def _plain_reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create a plain file that the staging reset removes."""
    if kind == "staging-directory":
        source = tmp_path / ".macos-package" / "build" / "completion.bash"
        content = "completion"
    else:
        source = tmp_path / ".macos-package" / "dist.xml"
        content = "distribution"
    source.parent.mkdir(parents=True)
    source.write_text(content, encoding="utf-8")
    return source, content


def _symlink_reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create a symlinked source that the staging reset would break."""
    target = tmp_path / "completions" / "mytool.bash"
    target.parent.mkdir(parents=True)
    target.write_text("completion", encoding="utf-8")
    build = tmp_path / ".macos-package" / "build"
    build.mkdir(parents=True)
    link = build / "mytool.bash"
    link.symlink_to(target)
    if kind == "staging-symlink":
        return link, "completion"

    alias = tmp_path / "build-alias"
    alias.symlink_to(build)
    if kind == "staging-alias":
        return alias / "mytool.bash", "completion"
    if kind == "staging-chain":
        chain_source = tmp_path / "mytool.bash"
        chain_source.symlink_to(link)
        return chain_source, "completion"
    if kind == "staging-chain-alias":
        chain_source = tmp_path / "chained.bash"
        chain_source.symlink_to(alias / "mytool.bash")
        return chain_source, "completion"

    links = tmp_path / "links"
    links.mkdir()
    if kind == "staging-relative":
        source = links / "relative.bash"
        source.symlink_to("../.macos-package/build/mytool.bash")
        return source, "completion"
    if kind == "staging-relative-chain":
        second = links / "second.bash"
        second.symlink_to("../.macos-package/build/mytool.bash")
        source = links / "first.bash"
        source.symlink_to("second.bash")
        return source, "completion"
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    source = links / "dist.bash"
    source.symlink_to("../.macos-package/dist.xml")
    return source, "distribution"


def _reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create the source named by one reset-source case."""
    if kind in {"staging-directory", "dist-xml"}:
        return _plain_reset_source(tmp_path, kind)
    return _symlink_reset_source(tmp_path, kind)


@pytest.mark.parametrize(
    "kind",
    [
        "staging-directory",
        "dist-xml",
        "staging-symlink",
        "staging-alias",
        "staging-chain",
        "staging-chain-alias",
        "staging-relative",
        "staging-relative-chain",
        "staging-relative-dist-xml",
    ],
)
def test_prepare_payload_rejects_reset_sources(payload_env: object, kind: str) -> None:
    """Reject sources the staging reset would delete before it runs."""
    if kind.startswith("staging-") and sys.platform == "win32":
        pytest.skip("symlinks need extra privileges")
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    source, expected = _reset_source(tmp_path, kind)

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    if kind in {
        "staging-symlink",
        "staging-alias",
        "staging-chain",
        "staging-chain-alias",
        "staging-relative",
        "staging-relative-chain",
        "staging-relative-dist-xml",
    }:
        assert source.is_symlink(), (
            f"rejection should leave the source symlink {source} intact"
        )
    assert source.read_text(encoding="utf-8") == expected, (
        f"rejection should leave the contents of {source} unchanged"
    )


def _require_case_insensitive_volume(
    tmp_path: Path,
    write_file: cabc.Callable[..., Path],
) -> None:
    """Skip the test unless the temporary volume ignores filename case."""
    probe = write_file(tmp_path / "CaseProbe", "")
    if not (tmp_path / "caseprobe").exists():
        pytest.skip("requires a case-insensitive volume")
    probe.unlink()


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("BUILD/completion.bash", "completion"),
        ("DIST.XML", "distribution"),
    ],
    ids=["staging-directory", "dist-xml"],
)
def test_prepare_payload_rejects_reset_path_case_alias(
    payload_env: object,
    relative: str,
    content: str,
) -> None:
    """Reject a case-only alias of a reset path on a case-insensitive volume."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    _require_case_insensitive_volume(tmp_path, payload_env.write_file)

    source = tmp_path / ".macos-package" / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(content, encoding="utf-8")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    assert source.read_text(encoding="utf-8") == content, (
        f"rejection should leave the contents of {source} unchanged"
    )


def test_prepare_payload_accepts_external_hard_link(payload_env: object) -> None:
    """Accept an external hard link to dist.xml as a source."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(tmp_path / "external" / "dist.xml", "external")
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.parent.mkdir(parents=True)
    try:
        os.link(external, dist_xml)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{external}|share/doc/mytool/dist.xml",
    )

    staged = (
        tmp_path / ".macos-package" / "pkgroot" / "usr/local/share/doc/mytool/dist.xml"
    )
    assert staged.read_text(encoding="utf-8") == "external", (
        f"the hard-linked source should be staged at {staged}"
    )


def test_names_dist_xml_entry_accepts_separate_entry(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Treat a separately listed hard link as its own directory entry."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    hard_link = work / "hard.xml"
    try:
        os.link(dist_xml, hard_link)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    inspection = inspection_module.VolumeInspection(scratch=work)
    name_probes = {
        hard_link.name: inspection.probe_names_equivalent(hard_link.name, dist_xml.name)
    }

    assert guard._names_dist_xml_entry(dist_xml, dist_xml, name_probes, inspection), (
        f"{dist_xml} should name the dist.xml entry"
    )
    assert not guard._names_dist_xml_entry(
        hard_link, dist_xml, name_probes, inspection
    ), f"{hard_link} is a separate directory entry and should be accepted"


def test_reject_staging_sources_leaves_staging_root_unchanged(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Leave the staging root unchanged when the guard accepts a source."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    hard_link = work / "hard.xml"
    try:
        os.link(dist_xml, hard_link)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    source = tmp_path / "source"
    source.write_text("source", encoding="utf-8")
    before = {entry.name: entry.read_bytes() for entry in work.iterdir()}

    guard.reject_staging_sources(
        [(str(hard_link), ""), (str(source), "")],
        work,
        inspection_module.VolumeInspection(scratch=work),
    )

    after = {entry.name: entry.read_bytes() for entry in work.iterdir()}
    assert after == before, f"the guard changed the staging root: {before} -> {after}"


@pytest.mark.parametrize(
    ("reset_name", "requires_case_insensitive"),
    [
        pytest.param("dist.xml", False, id="exact-spelling"),
        pytest.param("DIST.XML", True, id="case-preserving"),
    ],
)
def test_prepare_payload_accepts_same_dir_hard_links(
    payload_env: object,
    reset_name: str,
    requires_case_insensitive: bool,  # noqa: FBT001 - parametrized flag.
) -> None:
    """Accept separately named hard links beside the reset entry."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    if requires_case_insensitive:
        _require_case_insensitive_volume(tmp_path, payload_env.write_file)
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / reset_name
    dist_xml.write_text("distribution", encoding="utf-8")
    hard_link = work / "hard.xml"
    try:
        os.link(dist_xml, hard_link)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{hard_link}|share/doc/mytool/distribution.xml",
    )

    staged = (
        tmp_path
        / ".macos-package"
        / "pkgroot"
        / "usr/local/share/doc/mytool/distribution.xml"
    )
    assert staged.read_text(encoding="utf-8") == "distribution", (
        f"the hard-linked source should be staged at {staged}"
    )
    assert not dist_xml.exists(), f"the reset should remove the reset entry {dist_xml}"
    assert hard_link.read_text(encoding="utf-8") == "distribution", (
        f"the separately named hard link {hard_link} should survive"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_accepts_dist_xml_symlink_target(payload_env: object) -> None:
    """Accept the target of a dist.xml symlink; the reset removes the link."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(
        tmp_path / "external" / "distribution.xml", "distribution"
    )
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.parent.mkdir(parents=True)
    dist_xml.symlink_to(external)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{external}|share/doc/mytool/distribution.xml",
    )

    staged = (
        tmp_path
        / ".macos-package"
        / "pkgroot"
        / "usr/local/share/doc/mytool/distribution.xml"
    )
    assert staged.read_text(encoding="utf-8") == "distribution", (
        f"the external target should be staged at {staged}"
    )
    assert not dist_xml.exists(), (
        f"the reset should remove the dist.xml symlink entry {dist_xml}"
    )
    assert external.read_text(encoding="utf-8") == "distribution", (
        f"the external target {external} should survive the reset"
    )


def _dist_xml_dir_alias(
    root: Path, write_file: cabc.Callable[..., Path]
) -> tuple[Path, Path, Path, str]:
    """Create the dist.xml entry and a work-directory alias to it."""
    external = write_file(root / "external" / "distribution.xml", "distribution")
    work = root / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.symlink_to(external)
    alias = root / "work-alias"
    alias.symlink_to(work, target_is_directory=True)
    return alias / "dist.xml", dist_xml, external, "distribution"


def _hop_dir_alias(
    root: Path, write_file: cabc.Callable[..., Path]
) -> tuple[Path, Path, Path, str]:
    """Create a hop whose parent reaches the build directory through an alias."""
    external = write_file(root / "external" / "source", "external")
    build = root / ".macos-package" / "build"
    (build / "sub").mkdir(parents=True)
    staged_source = build / "source"
    staged_source.symlink_to(external)
    alias = root / "alias"
    alias.symlink_to(build / "sub", target_is_directory=True)
    source = root / "source"
    source.symlink_to("alias/../source")
    return source, staged_source, external, "external"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
@pytest.mark.parametrize(
    "make_layout",
    [_dist_xml_dir_alias, _hop_dir_alias],
    ids=["dist-xml-entry", "hop-parent"],
)
def test_prepare_payload_rejects_dir_alias_sources(
    payload_env: object,
    make_layout: _AliasLayout,
) -> None:
    """Reject staging entries reached through directory aliases."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    source, preserved, external, content = make_layout(tmp_path, payload_env.write_file)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    assert preserved.is_symlink(), (
        f"rejection should leave the staging symlink {preserved} intact"
    )
    assert external.read_text(encoding="utf-8") == content, (
        f"rejection should leave the external target {external} intact"
    )


def _relative_self_cycle(root: Path) -> Path:
    """Create a relative cycle that spells its link through ``..``."""
    links = root / "links"
    links.mkdir()
    cycle = links / "cycle"
    cycle.symlink_to("../links/cycle")
    return cycle


def _two_link_cycle(root: Path) -> Path:
    """Create a cycle between two links."""
    loop_a = root / "loop-a"
    loop_b = root / "loop-b"
    loop_a.symlink_to("loop-b")
    loop_b.symlink_to("loop-a")
    return loop_a


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
@pytest.mark.parametrize(
    "make_cycle",
    [_relative_self_cycle, _two_link_cycle],
    ids=["relative-self-cycle", "two-link-cycle"],
)
def test_prepare_payload_rejects_symlink_cycles(
    payload_env: object,
    make_cycle: cabc.Callable[[Path], Path],
) -> None:
    """Reject cyclic sources with an actionable error on every runtime."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    source = make_cycle(tmp_path)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="Additional file source"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )


_IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
@pytest.mark.skipif(_IS_ROOT, reason="root ignores permission bits")
def test_prepare_payload_rejects_unreadable_source(payload_env: object) -> None:
    """Fail closed when permissions block inspection of a source."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (blocked / "source").write_text("secret", encoding="utf-8")
    blocked.chmod(0)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    try:
        with pytest.raises(module.ActionError, match="Could not inspect"):
            module.main(
                name="mytool",
                install_prefix="/usr/local",
                binary=str(binary),
                additional_files=str(blocked / "source"),
            )
    finally:
        blocked.chmod(0o755)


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

    class _FailingInspection(inspection_module.VolumeInspection):
        """Inspection stub that fails the name-equivalence probe."""

        def lstat(self, path: Path) -> object:
            """Raise the injected error for the probe lookup only."""
            if path.name == hard_link.name and path.parent.parent == work:
                msg = f"Could not inspect additional file source path {path}: {error}"
                raise module.ActionError(msg)
            return super().lstat(path)

    payload_env.monkeypatch.setattr(module, "VolumeInspection", _FailingInspection)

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
    inspection = inspection_module.VolumeInspection(scratch=tmp_path)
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
    inspection = inspection_module.VolumeInspection(scratch=tmp_path)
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
    inspection = inspection_module.VolumeInspection(scratch=tmp_path)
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
