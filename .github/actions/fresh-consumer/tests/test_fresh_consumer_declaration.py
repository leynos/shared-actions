"""What a library's declaration admits, and what it refuses."""

from __future__ import annotations

import sys
import typing as typ
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_declaration import is_library, is_publishable, parse_declaration
from fc_manifest import sibling_requirements
from fc_model import FreshConsumerError, exact_toolchain


def _package(table: object, **features: list[str]) -> dict[str, typ.Any]:
    """Return a package with optional dependencies `pq` and `json`."""
    return {
        "name": "lib",
        "metadata": {"df12": {"consumer": table}},
        "features": {
            "default": [],
            "plain": [],
            "pq": ["dep:pq"],
            "json": ["dep:json"],
            **features,
        },
        "dependencies": [
            {"name": "pq", "rename": None, "optional": True},
            {"name": "serde-json", "rename": "json", "optional": True},
        ],
    }


def _sets(*features: str, **extra: object) -> dict[str, object]:
    """Return a table whose one feature set enables *features*."""
    return {
        "canary": "consumer/canary.rs",
        "no-default-features": False,
        "feature-sets": [{"name": "all", "features": list(features)}],
        **extra,
    }


def test_selections_start_with_the_default_features() -> None:
    """Default features are always checked; other selections are declared."""
    declaration = parse_declaration(
        _package(_sets("pq", "json", **{"no-default-features": True, "run": False}))
    )
    assert declaration is not None, "the table is valid"
    assert [(s.name, s.default_features, s.run) for s in declaration.selections] == [
        ("default", True, False),
        ("no-default-features", False, False),
        ("all", True, False),
    ], "each selection inherits the package's run flag"


def test_no_table_is_no_declaration() -> None:
    """A package without the table is undeclared, not invalid."""
    package = _package(None)
    package["metadata"] = None
    assert parse_declaration(package) is None


@pytest.mark.parametrize(
    ("table", "features", "named"),
    [
        (_sets("pq"), {}, "json"),
        (_sets("pq", "json"), {"full": ["via"], "via": ["dep:pq"]}, "full, via"),
        (_sets("pq", "json"), {"tls": ["pq/tls"]}, "tls"),
    ],
    ids=["direct", "through-another-feature", "dependency-feature"],
)
def test_an_unchecked_optional_dependency_feature_fails(
    table: dict[str, object], features: dict[str, list[str]], named: str
) -> None:
    """A feature that enables an optional dependency must be checked."""
    with pytest.raises(FreshConsumerError, match=f"exclusion: {named}$"):
        parse_declaration(_package(table, **features))


def test_an_exclusion_with_a_reason_is_accepted_and_recorded() -> None:
    """An excluded internal feature is reported with its reason."""
    exclusions = [{"name": "json", "reason": "test only"}]
    declaration = parse_declaration(
        _package(_sets("pq", **{"internal-features": exclusions}))
    )
    assert declaration is not None, "the table is valid"
    assert declaration.exclusions == (("json", "test only"),)


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ({"canary": "c.rs", "skip": True}, "unknown keys: skip"),
        ({"run": True}, "canary must be"),
        ({"canary": "c.rs"}, "no-default-features must be true or false"),
        (_sets(), "at least one feature"),
        (
            _sets(
                "pq", "json", **{"internal-features": [{"name": "json", "reason": "x"}]}
            ),
            "both checked and internal: json",
        ),
        (_sets("pq", "json", siblings=["lib"]), "not its own sibling"),
        (
            _sets("pq", "json", siblings=["a"], dependencies={"a": "1"}),
            "sibling is also a dependency",
        ),
        (_sets("pq", "json", run="no"), "run must be true or false"),
        (_sets("pq", "nope"), "unknown features: nope"),
        (
            _sets("pq", **{"internal-features": [{"name": "json", "reason": " "}]}),
            "reason must be a non-empty",
        ),
        (
            _sets("pq", "json", **{"internal-features": [{"name": "default"}]}),
            "cannot exclude the default",
        ),
        (
            _sets("pq", "json", dependencies={"a": {"path": "../a"}}),
            "unknown keys: path",
        ),
        (
            _sets("pq", "json", dependencies={"a": {"git": "x", "version": "1"}}),
            "unknown keys: git",
        ),
    ],
)
def test_a_malformed_table_fails_by_name(table: object, message: str) -> None:
    """Unknown keys, empty reasons and non-registry dependencies are refused."""
    with pytest.raises(FreshConsumerError, match=message):
        parse_declaration(_package(table))


def test_extra_dependencies_render_as_registry_requirements() -> None:
    """A canary's own dependencies become crates.io requirements."""
    extra = {"clap": {"version": "4", "features": ["derive"]}, "serde": "1"}
    declaration = parse_declaration(_package(_sets("pq", "json", dependencies=extra)))
    assert declaration is not None, "the table is valid"
    assert dict(declaration.dependencies) == {
        "clap": '{ version = "4", features = ["derive"] }',
        "serde": '"1"',
    }


@pytest.mark.parametrize(
    ("kinds", "publish", "expected"),
    [
        (["lib"], None, (True, True)),
        (["proc-macro"], ["crates-io"], (True, True)),
        (["bin"], None, (False, True)),
        (["lib"], [], (True, False)),
    ],
)
def test_libraries_and_publishability(
    kinds: list[str], publish: list[str] | None, expected: tuple[bool, bool]
) -> None:
    """Only libraries that do not set `publish = false` are checked."""
    package = {"targets": [{"kind": kinds}], "publish": publish}
    assert (is_library(package), is_publishable(package)) == expected


def test_a_two_part_floor_names_its_first_release() -> None:
    """`1.94` means 1.94.0, not the newest 1.94 patch release."""
    assert exact_toolchain("1.94") == "1.94.0"


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        ({"lib": "0.3.0", "lib-macros": "0.4.0"}, "=0.4.0"),
        ({}, "^0.4"),
    ],
    ids=["candidate", "published"],
)
def test_a_sibling_takes_its_version_from_the_source(
    release: dict[str, str], expected: str
) -> None:
    """Archives fix the version; a published release follows the library."""
    package = {
        "version": "0.3.0",
        "dependencies": [{"name": "lib-macros", "req": "^0.4", "kind": None}],
    }

    found = sibling_requirements(package, ("lib-macros",), release)

    assert found == (("lib-macros", expected),)


def test_a_sibling_outside_the_archives_fails() -> None:
    """A sibling must be one of the packages released together."""
    with pytest.raises(FreshConsumerError, match="not among the packages: other"):
        sibling_requirements({}, ("other",), {"lib": "1.0.0"})


@pytest.mark.parametrize(
    ("default", "feature_set"),
    [
        (["pq/tls", "json"], ["plain"]),
        ([], ["pq/tls", "json"]),
    ],
    ids=["through-default", "named-in-a-feature-set"],
)
def test_a_dependency_feature_covers_the_feature_it_turns_on(
    default: list[str], feature_set: list[str]
) -> None:
    """`pq/tls` enables `pq`, so checking it checks the feature `pq` too."""
    table = _sets(*feature_set)

    declaration = parse_declaration(_package(table, default=default))

    assert declaration is not None, "every optional dependency is reached"


def test_a_weak_dependency_feature_covers_nothing() -> None:
    """`pq?/tls` does not turn the dependency on."""
    with pytest.raises(FreshConsumerError, match=r"exclusion: pq$"):
        parse_declaration(_package(_sets("pq?/tls", "json")))


def test_an_internal_feature_does_not_cover_what_it_enables() -> None:
    """Excluding a feature excuses that name only."""
    table = _sets("json", **{"internal-features": [{"name": "full", "reason": "x"}]})

    with pytest.raises(FreshConsumerError, match=r"exclusion: pq$"):
        parse_declaration(_package(table, full=["pq"]))
