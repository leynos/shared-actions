"""Tests for staging-source route discovery and traversal bounds."""

from __future__ import annotations

import sys
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from collections import abc as cabc
    from pathlib import Path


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


def _long_symlink_chain(root: Path, guard: object) -> tuple[list[Path], int]:
    """Create a symlink chain longer than the hop bound."""
    hops = guard._MAX_LINK_HOPS + 5
    nodes = [root / f"hop-{index}" for index in range(hops + 1)]
    for index in range(hops):
        nodes[index].symlink_to(nodes[index + 1])
    nodes[-1].write_text("data", encoding="utf-8")
    return nodes, hops


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
@pytest.mark.parametrize("mode", ["candidates", "targets"])
def test_traversal_stops_at_the_hop_bound(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    mode: str,
) -> None:
    """Stop the hop walk, and candidate traversal, at the hop bound."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    nodes, hops = _long_symlink_chain(tmp_path, guard)

    if mode == "targets":
        targets = list(guard._symlink_targets(nodes[0], inspection))
        assert len(targets) == guard._MAX_LINK_HOPS, (
            f"expected the {guard._MAX_LINK_HOPS}-hop bound, got {len(targets)}"
        )
        return
    candidates = list(guard._iter_candidates(nodes[0], inspection))
    assert len(candidates) < 10 * hops, (
        f"traversal produced {len(candidates)} candidates for {hops} links"
    )
