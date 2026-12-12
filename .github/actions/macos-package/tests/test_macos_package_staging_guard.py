"""Tests for the staging-reset source guard."""

from __future__ import annotations

import os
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
    inspection = inspection_module.VolumeInspector()
    prober = inspection_module.ScratchProber(scratch=work, inspector=inspection)
    name_probes = {
        hard_link.name: prober.probe_names_equivalent(hard_link.name, dist_xml.name)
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

    inspection = inspection_module.VolumeInspector()
    prober = inspection_module.ScratchProber(scratch=work, inspector=inspection)
    specs = [(str(hard_link), ""), (str(source), "")]
    name_probes = guard.probe_dist_xml_name_equivalence(specs, work, inspection, prober)
    guard.reject_staging_sources(specs, work, inspection, name_probes)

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


def _hidden_route_layout(root: Path) -> tuple[Path, Path, Path]:
    """Create a source whose only route traverses a staging symlink."""
    extras = root / "extras"
    (extras / "dir").mkdir(parents=True)
    data = extras / "dir" / "data"
    data.write_text("data", encoding="utf-8")
    build = root / ".macos-package" / "build"
    build.mkdir(parents=True)
    bridge = build / "bridge"
    bridge.symlink_to(extras, target_is_directory=True)
    alias = extras / "alias"
    alias.symlink_to(bridge, target_is_directory=True)
    link = extras / "dir" / "link"
    link.symlink_to(alias / "dir")
    return link / "data", data, alias


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_route_through_hidden_symlink(
    payload_env: object,
) -> None:
    """Reject a route whose staging symlink a deduplicated entry would hide."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    supplied, direct, alias = _hidden_route_layout(tmp_path)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(supplied),
        )

    assert alias.is_symlink(), f"rejection should leave the alias {alias} intact"
    assert direct.read_text(encoding="utf-8") == "data", (
        f"rejection should leave {direct} unchanged"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_dotdot_route_through_symlink(
    payload_env: object,
) -> None:
    """Reject a route whose normalized parent hides a staging symlink."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = tmp_path / "external"
    external.mkdir()
    (external / "other").write_text("other", encoding="utf-8")
    build = tmp_path / ".macos-package" / "build"
    build.mkdir(parents=True)
    bridge = build / "bridge"
    bridge.symlink_to(external, target_is_directory=True)
    deep = tmp_path / "b" / "deep"
    deep.mkdir(parents=True)
    (tmp_path / "b" / "X").symlink_to(bridge, target_is_directory=True)
    (tmp_path / "a" / "X").mkdir(parents=True)
    (tmp_path / "a" / "U").symlink_to(deep, target_is_directory=True)
    source = tmp_path / "a" / "X" / "file"
    source.symlink_to(tmp_path / "a" / "U" / ".." / "X" / "other")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    assert bridge.is_symlink(), f"rejection should leave the bridge {bridge} intact"
    assert (external / "other").read_text(encoding="utf-8") == "other", (
        "rejection should leave the external target unchanged"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_accepts_direct_route_source(payload_env: object) -> None:
    """Accept the direct source beside a route that traverses staging."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    _, direct, _ = _hidden_route_layout(tmp_path)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{direct}|share/doc/mytool/data",
    )

    staged = tmp_path / ".macos-package" / "pkgroot" / "usr/local/share/doc/mytool/data"
    assert staged.read_text(encoding="utf-8") == "data", (
        f"the direct source should be staged at {staged}"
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


def test_iter_candidates_bounds_deep_route_work(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep candidate traversal linear for a deep, symlink-free source."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    depth = 20
    current = tmp_path
    for index in range(depth):
        current = current / f"level-{index}"
    current.mkdir(parents=True)
    source = current / "data"
    source.write_text("data", encoding="utf-8")
    inspection = inspection_module.VolumeInspector()

    calls: list[Path] = []
    original_key = guard._candidate_key

    def _counting_key(path: Path, inner_inspection: object) -> object:
        """Count candidate-key evaluations during traversal."""
        calls.append(path)
        return original_key(path, inner_inspection)

    monkeypatch.setattr(guard, "_candidate_key", _counting_key)
    candidates = list(guard._iter_candidates(source, inspection))

    expected = depth + 1 + len(tmp_path.parts)
    assert len(candidates) == expected, (
        f"the source and its {depth + 1} ancestors should each appear once: "
        f"{len(candidates)}"
    )
    assert len(calls) <= 2 * expected, (
        f"traversal work grew to {len(calls)} candidate-key calls"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_iter_candidates_stops_at_the_hop_bound(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Terminate a symlink chain longer than the hop bound."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    hops = guard._MAX_LINK_HOPS + 4
    nodes = [tmp_path / f"bound-{index}" for index in range(hops + 1)]
    for index in range(hops):
        nodes[index].symlink_to(nodes[index + 1])
    nodes[-1].write_text("data", encoding="utf-8")

    candidates = list(guard._iter_candidates(nodes[0], inspection))

    assert len(candidates) < 10 * hops, (
        f"traversal produced {len(candidates)} candidates for {hops} links"
    )
