"""Tests for Polythene image preparation in packaging helpers."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

from test_support.polythene_facade import (
    _Dependencies,
    _Functions,
    make_polythene_facade,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _polythene_facade(
    events: list[str],
    podman_commands: list[tuple[str, ...]],
    polythene_commands: list[tuple[str, ...]],
) -> _Functions:
    """Build an isolated facade whose callbacks record tool invocations."""

    def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
        """Record Polythene's complete child argv and model its two calls."""
        argv = tuple(str(argument) for argument in arguments)
        polythene_commands.append(argv)
        operation = argv[3] if len(argv) > 3 else ""
        if operation == "pull":
            events.append("polythene-pull")
            return "test-uid\n"
        if operation == "exec":
            events.append("polythene-exec")
            return ""
        message = f"Unexpected Polythene invocation: {argv!r}"
        raise AssertionError(message)

    def refresh_registry_image(image: str) -> None:
        """Record the registry refresh request without invoking Podman."""
        events.append("podman-pull")
        podman_commands.append(("podman", "pull", image))

    return make_polythene_facade(
        _Dependencies(
            run_tool_command=run_tool_command,
            refresh_registry_image=refresh_registry_image,
        )
    )


def test_polythene_rootfs_refreshes_registry_image_before_export() -> None:
    """Opted-in registry images refresh before Polythene exports and probes."""
    events: list[str] = []
    podman_commands: list[tuple[str, ...]] = []
    polythene_commands: list[tuple[str, ...]] = []
    facade = _polythene_facade(events, podman_commands, polythene_commands)
    image = "docker.io/library/rockylinux:9"

    with facade.rootfs(("polythene",), image, refresh_registry_image=True) as rootfs:
        assert rootfs.uid == "test-uid", "The handle must expose the pulled UID"

    assert events == ["podman-pull", "polythene-pull", "polythene-exec"], (
        "Registry refresh must precede export and the isolation probe"
    )
    assert podman_commands == [("podman", "pull", image)], (
        "Refresh must request Podman to pull the selected registry image"
    )
    assert len(polythene_commands) == 2, (
        "Rootfs creation must pull the image and run one isolation probe"
    )
    pull, probe = polythene_commands
    assert pull[:5] == ("uv", "run", "polythene", "pull", image), (
        "The export must pass the selected image to Polythene pull"
    )
    assert pull[5] == "--store", "The export must pass a store option"
    assert pull[6], "The export must use a non-empty temporary store"
    assert probe == (
        "uv",
        "run",
        "polythene",
        "exec",
        "test-uid",
        "--store",
        pull[6],
        "--",
        "true",
    ), "The isolation probe must use the exported UID and its store"


def test_polythene_rootfs_keeps_local_only_image_path() -> None:
    """Local-only images skip registry refresh but still export and probe."""
    events: list[str] = []
    podman_commands: list[tuple[str, ...]] = []
    polythene_commands: list[tuple[str, ...]] = []
    facade = _polythene_facade(events, podman_commands, polythene_commands)

    with facade.rootfs(("polythene",), "localhost/local-only:dev"):
        pass

    assert events == ["polythene-pull", "polythene-exec"], (
        "Local-only images must skip registry refresh and retain the probe"
    )
    assert podman_commands == [], "A local-only image must not invoke Podman pull"
    assert len(polythene_commands) == 2, (
        "Local-only images still require export and isolation probe commands"
    )
    pull, probe = polythene_commands
    assert pull[:5] == (
        "uv",
        "run",
        "polythene",
        "pull",
        "localhost/local-only:dev",
    ), "The local image must be passed unchanged to Polythene pull"
    assert probe[3:6] == ("exec", "test-uid", "--store"), (
        "The local image export must still be followed by the UID probe"
    )
    assert probe[-2:] == ("--", "true"), (
        "The isolation probe must execute true inside the exported rootfs"
    )
