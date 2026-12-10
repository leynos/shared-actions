"""Property tests for additional-file collision invariants."""

from __future__ import annotations

import sys
import typing as typ
from itertools import combinations
from pathlib import PurePosixPath

import additional_files as additional_script
import pytest
from _assertions import assert_packaging_error
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from _synthetic_project import SyntheticProject

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux package payloads and POSIX permissions require a POSIX host",
)

_COMPONENTS = st.sampled_from(["bin", "share", "toy", "doc", "man", "extra"])
_PROPERTY = settings(
    max_examples=60,
    deadline=None,
    # The fixture only provides read-only paths; it does not need resetting.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


def _destinations(parts: list[list[str]]) -> list[str]:
    """Return unique absolute destinations from generated path components."""
    destinations: list[str] = []
    for components in parts:
        destination = "/" + "/".join(components)
        if destination not in destinations:
            destinations.append(destination)
    return destinations


def _nesting_pairs(paths: list[str]) -> list[tuple[str, str]]:
    """Return pairs where one destination is an ancestor of the other."""
    pairs: list[tuple[str, str]] = []
    for first, second in combinations(paths, 2):
        first_path = PurePosixPath(first)
        second_path = PurePosixPath(second)
        nested = (
            first_path == second_path
            or first_path in second_path.parents
            or second_path in first_path.parents
        )
        if nested:
            pairs.append((first, second))
    return pairs


def _entries(
    values: list[str],
    *,
    reserved_destinations: tuple[str, ...] = (),
) -> list[dict[str, typ.Any]]:
    """Resolve mappings and build their nFPM entries."""
    sources = additional_script.resolve_additional_sources(values)
    return additional_script.build_additional_entries(
        sources, reserved_destinations=reserved_destinations
    )


@given(
    st.lists(
        st.lists(_COMPONENTS, min_size=1, max_size=4),
        min_size=1,
        max_size=4,
    )
)
@_PROPERTY
def test_generated_destinations_are_pairwise_disjoint(
    synthetic_project: SyntheticProject, parts: list[list[str]]
) -> None:
    """Accepted destinations never nest; colliding sets are rejected."""
    destinations = _destinations(parts)
    specs = [
        f"{synthetic_project.completion}|{destination}" for destination in destinations
    ]

    if _nesting_pairs(destinations):
        assert_packaging_error(lambda: _entries(specs), "collides")
        return

    entries = _entries(specs)
    accepted = [str(entry["dst"]) for entry in entries]
    assert accepted == destinations, "accepted destinations should preserve input order"
    assert _nesting_pairs(accepted) == [], (
        "accepted destinations should be pairwise non-nesting"
    )

    reversed_entries = _entries(list(reversed(specs)))
    assert {str(entry["dst"]) for entry in reversed_entries} == set(accepted), (
        "acceptance should not depend on entry order"
    )


@given(st.lists(_COMPONENTS, min_size=1, max_size=3))
@_PROPERTY
def test_generated_destination_below_reserved_is_rejected(
    synthetic_project: SyntheticProject, parts: list[str]
) -> None:
    """A destination below a reserved file path is rejected."""
    child = "/usr/bin/toy/" + "/".join(parts)
    spec = f"{synthetic_project.completion}|{child}"

    assert_packaging_error(
        lambda: _entries([spec], reserved_destinations=["/usr/bin/toy"]),
        "collides",
    )


@given(st.lists(_COMPONENTS, min_size=1, max_size=4))
@_PROPERTY
def test_generated_prefix_sharing_siblings_are_accepted(
    synthetic_project: SyntheticProject, parts: list[str]
) -> None:
    """A destination and its ``-extra`` sibling never collide."""
    base = "/" + "/".join(parts)
    sibling = f"{base}-extra"

    entries = _entries(
        [
            f"{synthetic_project.completion}|{base}",
            f"{synthetic_project.completion}|{sibling}",
        ]
    )

    assert [entry["dst"] for entry in entries] == [base, sibling], (
        "prefix-sharing siblings should both be accepted"
    )
