"""Property tests for the macos-package payload invariants."""

from __future__ import annotations

import dataclasses
import tempfile
import typing as typ
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from collections import abc as cabc


def _text_strategy() -> st.SearchStrategy[str]:
    """Return destination-like text with slashes, dots and accented letters."""
    return st.text(
        alphabet=st.sampled_from("ab/.é"),
        min_size=1,
        max_size=12,
    )


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(text=_text_strategy())
def test_resolve_additional_destination_keeps_entries_beneath_prefix(
    text: str,
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """An accepted destination is strictly beneath the resolved prefix."""
    module = load_module("prepare_payload")
    inspection_module = load_module("_filesystem_inspection")
    with tempfile.TemporaryDirectory(dir=tmp_path) as work:
        prefix = Path(work) / "pkgroot"
        prefix.mkdir()
        inspection = inspection_module.VolumeInspector()

        try:
            destination = module._resolve_additional_destination(
                text, "source", prefix, inspection
            )
        except module.ActionError:
            return

        assert destination != prefix, f"{text!r} resolved to the prefix itself"
        assert prefix in destination.parents, (
            f"{text!r} resolved outside the prefix: {destination}"
        )


def _relative_path_strategy() -> st.SearchStrategy[str]:
    """Return short relative destination paths without parent escapes."""
    component = st.sampled_from(["a", "b", "x", "y"])
    return st.lists(component, min_size=1, max_size=3).map("/".join)


def _keys_collide(module: object, keys: list[Path]) -> bool:
    """Return whether any pair of comparison keys is equal or nested."""
    return any(
        keys[left] == keys[right] or module._paths_overlap(keys[left], keys[right])
        for left in range(len(keys))
        for right in range(left + 1, len(keys))
    )


@dataclasses.dataclass(frozen=True)
class _ConflictExpectation:
    """Conflict inputs and whether validation should reject them."""

    extras: list[object]
    reserved: dict[Path, str]
    decisions: object
    collides: bool


def _assert_conflict_decision(
    module: object, expectation: _ConflictExpectation
) -> None:
    """Assert validation raises exactly when a collision is expected."""
    args = (expectation.extras, expectation.reserved, expectation.decisions)
    if not expectation.collides:
        module._validate_additional_conflicts(*args)
        return
    with pytest.raises(module.ActionError):
        module._validate_additional_conflicts(*args)


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(first=_relative_path_strategy(), second=_relative_path_strategy())
def test_conflict_decisions_match_volume_keys(
    first: str,
    second: str,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Reject equal or nested pairs and accept pairs that are neither."""
    module = load_module("prepare_payload")
    volumes = load_module("_volume_semantics")
    semantics = volumes.VolumeSemantics(ignore_case=False, normalize_unicode=False)
    prefix = Path("/prefix")
    extras = [
        module._AdditionalFile(source=Path("/source-one"), destination=prefix / first),
        module._AdditionalFile(source=Path("/source-two"), destination=prefix / second),
    ]
    reserved = {prefix / "reserved": "binary"}
    keys = [
        volumes.comparison_path(extra.destination, semantics) for extra in extras
    ] + [volumes.comparison_path(prefix / "reserved", semantics)]

    class _NoProbe:
        """Prober stub that must not be called under these semantics."""

        def probe_paths_equivalent(
            self, first_path: Path, second_path: Path, *, prefix: Path
        ) -> bool:
            """Fail the property if the prober is consulted."""
            msg = "the prober should not run for these semantics"
            raise AssertionError(msg)

    context = module._ConflictContext(
        semantics=semantics, prefix=prefix, inspection=_NoProbe()
    )
    decisions = module._confirm_conflicts(extras, reserved, context, _NoProbe())

    _assert_conflict_decision(
        module,
        _ConflictExpectation(
            extras=extras,
            reserved=reserved,
            decisions=decisions,
            collides=_keys_collide(module, keys),
        ),
    )


@settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(length=st.integers(min_value=0, max_value=5), cyclic=st.booleans())
def test_iter_candidates_terminates_on_generated_chains(
    length: int,
    cyclic: bool,  # noqa: FBT001 - parametrized by Hypothesis.
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Terminate on generated symlink chains and cycles within the hop bound."""
    guard = load_module("_staging_guard")
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.VolumeInspector()
    with tempfile.TemporaryDirectory(dir=tmp_path) as work:
        root = Path(work)
        nodes = [root / f"link-{index}" for index in range(length + 1)]
        for index in range(length):
            nodes[index].symlink_to(nodes[index + 1])
        if cyclic:
            nodes[-1].symlink_to(nodes[0])
        else:
            nodes[-1].write_text("data", encoding="utf-8")

        candidates = list(guard._iter_candidates(nodes[0], inspection))

    assert len(candidates) <= 8 * (length + 2), (
        f"traversal produced {len(candidates)} candidates for {length} links"
    )
