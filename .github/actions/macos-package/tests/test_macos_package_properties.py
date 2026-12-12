"""Property tests for the macos-package payload invariants."""

from __future__ import annotations

import dataclasses
import itertools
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
    with tempfile.TemporaryDirectory(dir=tmp_path) as work:
        prefix = Path(work) / "pkgroot"
        prefix.mkdir()
        try:
            destination = module._resolve_additional_destination(text, "source", prefix)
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


def _pair_collides(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """Return whether two component tuples are equal or one is a prefix."""
    if left == right:
        return True
    if len(left) < len(right):
        return right[: len(left)] == left
    return left[: len(right)] == right


def _oracle_collides(relative_paths: list[str]) -> bool:
    """Return whether any pair of relative paths is equal or nested.

    The oracle works on path components directly, independently of the
    production comparison helpers.
    """
    parts = [tuple(path.split("/")) for path in relative_paths]
    return any(
        _pair_collides(left, right)
        for left_index, left in enumerate(parts)
        for right in parts[left_index + 1 :]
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
@given(
    first=_relative_path_strategy(),
    second=_relative_path_strategy(),
    reserved_name=_relative_path_strategy(),
)
def test_conflict_decisions_match_volume_keys(
    first: str,
    second: str,
    reserved_name: str,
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
    reserved = {prefix / reserved_name: "binary"}
    relative_paths = [first, second, reserved_name]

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
            collides=_oracle_collides(relative_paths),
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

        bound = 8 * (length + 2 + len(nodes[0].parts))
        candidates = list(
            itertools.islice(guard._iter_candidates(nodes[0], inspection), bound + 1)
        )

    assert len(candidates) <= bound, (
        f"traversal produced {len(candidates)} candidates for {length} links"
    )


@settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(equivalent=st.booleans())
def test_equal_destinations_follow_the_volume_probe(
    equivalent: bool,  # noqa: FBT001 - generated by Hypothesis.
    load_module: cabc.Callable[[str], object],
) -> None:
    """Accept or reject an equal pair according to the probed volume."""
    module = load_module("prepare_payload")
    volumes = load_module("_volume_semantics")
    semantics = volumes.VolumeSemantics(ignore_case=False, normalize_unicode=True)
    prefix = Path("/prefix")
    extras = [
        module._AdditionalFile(
            source=Path("/source-one"), destination=prefix / "share" / "a"
        ),
        module._AdditionalFile(
            source=Path("/source-two"), destination=prefix / "share" / "a"
        ),
    ]

    class _Probe:
        """Prober stub returning the parametrized equivalence answer."""

        def probe_paths_equivalent(
            self, first_path: Path, second_path: Path, *, prefix: Path
        ) -> bool:
            """Return the generated equivalence answer."""
            return equivalent

    context = module._ConflictContext(
        semantics=semantics, prefix=prefix, inspection=_Probe()
    )
    decisions = module._confirm_conflicts(extras, {}, context, _Probe())

    if equivalent:
        with pytest.raises(module.ActionError):
            module._validate_additional_conflicts(extras, {}, decisions)
    else:
        module._validate_additional_conflicts(extras, {}, decisions)


def test_validate_additional_conflicts_does_not_write(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Reject nothing and write nothing when the decisions are clear."""
    module = load_module("prepare_payload")
    prefix = tmp_path / "pkgroot"
    prefix.mkdir()
    existing = prefix / "existing"
    existing.write_text("keep", encoding="utf-8")
    before = {entry.name: entry.read_bytes() for entry in prefix.iterdir()}
    extras = [
        module._AdditionalFile(source=Path("/source-one"), destination=prefix / "a"),
        module._AdditionalFile(source=Path("/source-two"), destination=prefix / "b"),
    ]
    decisions = module._ConflictDecisions(equal=frozenset(), nested=frozenset())

    module._validate_additional_conflicts(extras, {}, decisions)

    after = {entry.name: entry.read_bytes() for entry in prefix.iterdir()}
    assert after == before, (
        f"the decision phase changed the prefix: {before} -> {after}"
    )
