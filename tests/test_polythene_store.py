"""Check rootfs store injection at the Polythene repository boundary."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import tempfile
import typing as typ
from pathlib import Path

import pytest

from test_support.polythene_support import PolytheneOperations, rootfs_scope

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dc.dataclass(slots=True)
class _StoreBoundary:
    """Record repository callback order and the injected store lifetime."""

    tmp_path: Path
    failure_point: str | None
    events: list[str] = dc.field(default_factory=list)
    store_paths: list[Path] = dc.field(default_factory=list)

    @contextlib.contextmanager
    def store_scope(self) -> cabc.Iterator[str]:
        """Allocate a real temporary store and record cleanup on every exit."""
        path: Path | None = None
        try:
            with tempfile.TemporaryDirectory(dir=self.tmp_path) as store:
                path = Path(store)
                self.store_paths.append(path)
                self.events.append("enter")
                yield store
        finally:
            assert path is not None, "Store entry must allocate its path"
            assert not path.exists(), "Injected rootfs store must be removed on exit"
            self.events.append("exit")

    def store_factory(self) -> contextlib.AbstractContextManager[str]:
        """Return the instrumented temporary-store context manager."""
        self.events.append("factory")
        return self.store_scope()

    def pull(self, command: tuple[str, ...], *args: str) -> str:
        """Record that Polythene pull receives the live injected store."""
        self.events.append("pull")
        assert command == ("polythene",), "Pull must use the requested command"
        assert args == (
            "pull",
            "image:tag",
            "--store",
            str(self.store_paths[0]),
        ), "Pull must receive the injected store path"
        assert self.store_paths[0].is_dir(), "Pull must receive a live store"
        return "notice\nuid-9\n"

    def probe(self, command: tuple[str, ...], uid: str, store: str, *args: str) -> str:
        """Record the probe and its optional controlled failure."""
        self.events.append("probe")
        assert command == ("polythene",), "Probe must use the requested command"
        assert uid == "uid-9", "Probe must use the selected image UID"
        assert Path(store) == self.store_paths[0], (
            "Probe must use the injected store path"
        )
        assert Path(store).is_dir(), "Probe must use a live injected store"
        assert args == ("true",), "Probe must retain the rootfs command"
        if self.failure_point == "probe":
            message = "probe failed"
            raise RuntimeError(message)
        return ""

    def operations(self) -> PolytheneOperations:
        """Build callbacks that observe the scoped repository operations."""
        return PolytheneOperations(
            command=self.pull,
            execute=self.probe,
            refresh=lambda _image: None,
            temporary_directory_factory=self.store_factory,
        )


@pytest.mark.parametrize("failure_point", [None, "probe", "consumer"])
def test_rootfs_scope_uses_injected_store_through_cleanup(
    tmp_path: Path, failure_point: str | None
) -> None:
    """Repository callbacks use the injected live store and its cleanup scope.

    Parameters
    ----------
    tmp_path : Path
        Parent for the real temporary rootfs directory.
    failure_point : str or None
        Optional repository callback or consumer boundary that raises.
    """
    boundary = _StoreBoundary(tmp_path, failure_point)
    scope = rootfs_scope(
        ("polythene",),
        "image:tag",
        refresh_registry_image=False,
        operations=boundary.operations(),
    )
    if failure_point == "probe":
        with pytest.raises(RuntimeError, match="probe failed"), scope:
            pytest.fail("A failed probe must not yield the rootfs")
    elif failure_point == "consumer":
        _raise_from_rootfs_consumer(scope, boundary)
    else:
        _consume_rootfs(scope, boundary)

    expected_events = ["factory", "enter", "pull", "probe"]
    if failure_point != "probe":
        expected_events.append("consumer")
    expected_events.append("exit")
    assert boundary.events == expected_events, (
        "Store and repository operations must be ordered"
    )
    assert len(boundary.store_paths) == 1, "One rootfs scope must allocate one store"
    assert not boundary.store_paths[0].exists(), (
        "Injected store must be removed after scope exit"
    )


def _consume_rootfs(
    scope: contextlib.AbstractContextManager[tuple[str, Path]],
    boundary: _StoreBoundary,
    failure: str | None = None,
) -> None:
    """Assert that the rootfs consumer sees the live injected store."""
    with scope as (uid, store):
        boundary.events.append("consumer")
        assert uid == "uid-9", "Scope must yield the pulled UID"
        assert Path(store) == boundary.store_paths[0], (
            "Scope must yield the injected store path"
        )
        assert Path(store).is_dir(), "Scope must yield a live injected store"
        if failure is not None:
            raise RuntimeError(failure)


def _raise_from_rootfs_consumer(
    scope: contextlib.AbstractContextManager[tuple[str, Path]],
    boundary: _StoreBoundary,
) -> None:
    """Raise at the caller boundary and verify context cleanup still occurs."""
    message = "consumer failed"
    with pytest.raises(RuntimeError, match=message):
        _consume_rootfs(scope, boundary, message)
