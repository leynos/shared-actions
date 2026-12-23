"""What a library's declaration admits, and what it refuses."""

from __future__ import annotations

import re
import sys
import typing as typ
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_declaration import parse_declaration
from fc_manifest import sibling_requirements
from fc_metadata import package_record
from fc_model import FreshConsumerError, exact_toolchain

if typ.TYPE_CHECKING:
    from fc_records import Package

_EXCLUDED = {"name": "json", "reason": "x"}


def _package(table: object, **features: list[str]) -> Package:
    """Return a package with optional dependencies `pq` and `json`."""
    return package_record(
        {
            "name": "lib",
            "version": "0.3.0",
            "metadata": None if table is None else {"df12": {"consumer": table}},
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
                {"name": "lib-macros", "req": "^0.4", "kind": None},
            ],
        }
    )


def _named(error: FreshConsumerError) -> list[str]:
    """Return the features a coverage refusal names."""
    return re.findall(r'add \{ name = "([^"]+)"', str(error))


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
    assert parse_declaration(_package(None)) is None, "nothing is declared"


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
    """A feature that enables an optional dependency must be checked.

    Parameters
    ----------
    table:
        The declaration.
    features:
        Features added to the package.
    named:
        The features the refusal must name.
    """
    with pytest.raises(FreshConsumerError) as refused:
        parse_declaration(_package(table, **features))

    assert _named(refused.value) == named.split(", "), refused.value


def test_an_exclusion_with_a_reason_is_accepted_and_recorded() -> None:
    """An excluded internal feature is reported with its reason."""
    declaration = parse_declaration(
        _package(_sets("pq", **{"internal-features": [_EXCLUDED]}))
    )

    assert declaration is not None, "the table is valid"
    assert declaration.exclusions == (("json", "x"),), "the reason is kept"


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ({"canary": "c.rs", "skip": True}, "unknown keys: skip"),
        ({"run": True}, "canary must be"),
        ({"canary": "c.rs"}, "no-default-features must be true or false"),
        (_sets(), "at least one feature"),
        (
            _sets("pq", "json", **{"internal-features": [_EXCLUDED]}),
            "both checked and internal: json",
        ),
        (_sets("pq", "json", siblings=["lib"]), "not its own sibling"),
        (
            _sets("pq", "json", siblings=["a"], dependencies={"a": "1"}),
            "sibling is also a dependency",
        ),
        (_sets("pq", "json", run="no"), "run must be true or false"),
        (_sets("pq", "nope"), "unknown features: nope"),
        (_sets("pq/tls", "json"), "unknown features: pq/tls"),
        (
            _sets(
                "pq",
                "json",
                dependencies={"a": {"version": "1", "features": ["b/c"]}},
            ),
            "cannot contain '/'",
        ),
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
    """Unknown keys, empty reasons and unusable requirements are refused.

    Parameters
    ----------
    table:
        The declaration.
    message:
        What the refusal must say.
    """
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
    }, "each becomes a TOML requirement"


@pytest.mark.parametrize(
    ("kinds", "publish", "expected"),
    [
        (["lib"], None, (True, True, True)),
        (["proc-macro"], ["crates-io"], (True, True, True)),
        (["lib"], ["private"], (True, True, False)),
        (["bin"], None, (False, True, True)),
        (["lib"], [], (True, False, False)),
    ],
)
def test_libraries_and_publishability(
    kinds: list[str], publish: list[str] | None, expected: tuple[bool, bool, bool]
) -> None:
    """Only libraries that do not set `publish = false` are checked.

    Parameters
    ----------
    kinds:
        The target's kinds.
    publish:
        The `publish` setting.
    expected:
        Whether it is a library, publishable, and allowed on crates.io.
    """
    package = package_record(
        {
            "name": "a",
            "version": "1.0.0",
            "targets": [{"kind": kinds}],
            "publish": publish,
        }
    )

    found = (package.is_library, package.is_publishable, package.permits_crates_io)

    assert found == expected, (kinds, publish)


def test_a_two_part_floor_names_its_first_release() -> None:
    """`1.94` means 1.94.0, not the newest 1.94 patch release."""
    assert exact_toolchain("1.94") == "1.94.0", "the floor is exact"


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
    """Archives fix the version; a published release follows the library.

    Parameters
    ----------
    release:
        Candidate versions, or none for a published release.
    expected:
        The requirement placed on the sibling.
    """
    found = sibling_requirements(_package(None), ("lib-macros",), release)

    assert found == (("lib-macros", expected),), "the source fixes the version"


def test_a_sibling_outside_the_archives_fails() -> None:
    """A sibling must be one of the packages released together."""
    with pytest.raises(FreshConsumerError, match="not among the packages: other"):
        sibling_requirements(_package(None), ("other",), {"lib": "1.0.0"})


@pytest.mark.parametrize(
    ("default", "feature_set"),
    [
        (["pq/tls", "json", "via"], ["plain"]),
        ([], ["via", "json"]),
    ],
    ids=["through-default", "through-a-feature-set"],
)
def test_a_dependency_feature_covers_the_feature_it_turns_on(
    default: list[str], feature_set: list[str]
) -> None:
    """`pq/tls` enables `pq`, so checking it checks the feature `pq` too.

    Parameters
    ----------
    default:
        The default features.
    feature_set:
        The declared set.
    """
    package = _package(_sets(*feature_set), default=default, via=["pq/tls"])

    assert parse_declaration(package) is not None, "every dependency is reached"


def test_a_weak_dependency_feature_covers_nothing() -> None:
    """`pq?/tls` does not turn the dependency on."""
    package = _package(_sets("weak", "json"), weak=["pq?/tls"])

    with pytest.raises(FreshConsumerError) as refused:
        parse_declaration(package)

    assert _named(refused.value) == ["pq"], refused.value


def test_an_internal_feature_does_not_cover_what_it_enables() -> None:
    """Excluding a feature excuses that name only."""
    table = _sets("json", **{"internal-features": [{"name": "full", "reason": "x"}]})

    with pytest.raises(FreshConsumerError) as refused:
        parse_declaration(_package(table, full=["pq"]))

    assert _named(refused.value) == ["pq"], refused.value


_YAML = {"yaml": ["lib-macros/yaml"]}


@pytest.mark.parametrize("entry", ["lib-macros/yaml", "lib-macros?/yaml"])
def test_an_unchecked_dependency_feature_says_what_to_add(entry: str) -> None:
    """The dependency's own optional dependencies are invisible from here.

    Parameters
    ----------
    entry:
        The strong or the weak form.
    """
    with pytest.raises(FreshConsumerError) as refused:
        parse_declaration(_package(_sets("pq", "json"), yaml=[entry]))

    message = str(refused.value)
    assert f"yaml (enables {entry})" in message, message
    assert 'add { name = "yaml", features = ["yaml"] } to feature-sets' in message, (
        message
    )


@pytest.mark.parametrize(
    "table",
    [
        _sets("pq", "json", "yaml"),
        _sets("pq", "json", **{"internal-features": [{"name": "yaml", "reason": "x"}]}),
        _sets("pq", "json", "full"),
    ],
    ids=["checked", "excluded-with-a-reason", "through-a-checked-feature"],
)
def test_a_dependency_feature_that_is_accounted_for_passes(table: object) -> None:
    """Checking, excluding or reaching the feature all count.

    Parameters
    ----------
    table:
        The declaration.
    """
    package = _package(table, full=["yaml"], **_YAML)

    assert parse_declaration(package) is not None, "yaml is accounted for"


def test_the_default_features_account_for_what_they_reach() -> None:
    """The default selection is always built."""
    package = _package(_sets("pq", "json"), default=["yaml"], **_YAML)

    assert parse_declaration(package) is not None, "yaml is built by default"


def test_a_slash_entry_on_a_required_dependency_reaches_no_feature() -> None:
    """`lib-macros/derive` does not turn on a feature called `lib-macros`."""
    package = _package(
        _sets("json"),
        default=["lib-macros/derive"],
        **{"lib-macros": ["dep:pq"]},
    )

    with pytest.raises(FreshConsumerError) as refused:
        parse_declaration(package)

    assert _named(refused.value) == ["lib-macros", "pq"], refused.value
