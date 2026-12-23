"""Read a library's consumer declaration and check that it covers its features.

The package record is made from the packaged, normalized manifest, so the
declaration checked is the one published.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from fc_model import FreshConsumerError, Selection

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_model import Json
    from fc_records import Package

_TABLE_KEYS = frozenset(
    {
        "canary",
        "run",
        "no-default-features",
        "dependencies",
        "siblings",
        "internal-features",
        "feature-sets",
    }
)
_SET_KEYS = frozenset({"name", "features", "default-features", "canary"})
_DEPENDENCY_KEYS = frozenset({"version", "features", "default-features"})


@dc.dataclass(frozen=True)
class Declaration:
    """The check a library declares.

    Attributes
    ----------
    selections:
        The feature selections to build.
    dependencies:
        The canary's own crates.io dependencies, as TOML values.
    siblings:
        Packages released with this one that a consumer names too.
    exclusions:
        Internal features left unchecked, each with its reason.
    """

    selections: tuple[Selection, ...]
    dependencies: tuple[tuple[str, str], ...]
    siblings: tuple[str, ...]
    exclusions: tuple[tuple[str, str], ...]


def _require(condition: object, message: str) -> None:
    """Raise a named error unless *condition* holds."""
    if not condition:
        raise FreshConsumerError(message)


def _keys(table: object, allowed: frozenset[str], where: str) -> Json:
    """Return *table* after refusing a non-table or an unknown key."""
    _require(isinstance(table, dict), f"{where} must be a table")
    table = typ.cast("Json", table)
    unknown = sorted(set(table) - allowed)
    _require(not unknown, f"{where} has unknown keys: {', '.join(unknown)}")
    return table


def _string(value: object, where: str) -> str:
    """Return *value* after requiring a non-empty string without control bytes."""
    _require(
        isinstance(value, str) and value.strip() and value.isprintable(),
        f"{where} must be a non-empty single-line string",
    )
    return typ.cast("str", value)


def _boolean(value: object, where: str) -> bool:
    """Return *value* after requiring a boolean."""
    _require(isinstance(value, bool), f"{where} must be true or false")
    return typ.cast("bool", value)


def _strings(value: object, where: str) -> tuple[str, ...]:
    """Return *value* as a tuple of strings."""
    _require(isinstance(value, list), f"{where} must be an array")
    return tuple(_string(item, where) for item in typ.cast("list[object]", value))


def _toml_string(value: str) -> str:
    """Return *value* as a TOML basic string."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _feature_list(value: object, where: str) -> str:
    """Return a dependency's features as a TOML array."""
    names = _strings(value, where)
    slashed = [n for n in names if "/" in n]
    _require(not slashed, f"{where} features cannot contain '/': {slashed}")
    return f"[{', '.join(map(_toml_string, names))}]"


def _dependency(name: str, value: object) -> str:
    """Return the TOML value of one extra canary dependency, from crates.io only."""
    where = f"dependencies.{name}"
    _require(
        name.replace("-", "").replace("_", "").isalnum() and name.isascii(),
        f"{where} is not a crate name",
    )
    if isinstance(value, str):
        return _toml_string(_string(value, where))
    table = _keys(value, _DEPENDENCY_KEYS, where)
    fields = [f"version = {_toml_string(_string(table.get('version'), where))}"]
    if "features" in table:
        fields.append(f"features = {_feature_list(table['features'], where)}")
    if "default-features" in table:
        flag = _boolean(table["default-features"], where)
        fields.append(f"default-features = {str(flag).lower()}")
    return "{ " + ", ".join(fields) + " }"


def _optional_dependencies(package: Package) -> set[str]:
    """Return the names by which the package's optional dependencies are known."""
    return {d.alias for d in package.dependencies if d.optional}


def _activating_dependencies(package: Package) -> set[str]:
    """Return the optional dependencies that `x/f` surely turns on.

    Cargo turns the feature `x` on only through an optional declaration that
    applies to the platform being built. A declaration limited to a platform
    may not apply, so only an unlimited one counts.
    """
    return {
        d.alias
        for d in package.dependencies
        if d.optional and d.target is None and d.kind != "dev"
    }


def _closure(
    package: Package,
    roots: cabc.Iterable[str],
    followed: cabc.Set[str] | None = None,
) -> set[str]:
    """Return every feature that enabling *roots* turns on.

    As in Cargo, `x/f` turns on the feature `x` only when `x` is an optional
    dependency; for a required one it sets the dependency's feature and nothing
    else. The weak form `x?/f` turns nothing on. *followed* narrows the
    dependencies for which `x/f` counts; by default every optional one does.
    """
    features = package.features
    optional = _optional_dependencies(package) if followed is None else followed
    seen: set[str] = set()
    pending = list(roots)
    while pending:
        head, slash, _ = pending.pop().partition("/")
        if slash and head not in optional:
            continue
        if head in features and head not in seen:
            seen.add(head)
            pending.extend(features[head])
    return seen


def _turns_on(entry: str, optional: set[str]) -> bool:
    """Return whether one feature entry turns an optional dependency on."""
    if entry.startswith("dep:"):
        return True
    head, slash, _ = entry.partition("/")
    return bool(slash) and head in optional


def optional_features(package: Package) -> set[str]:
    """Return the features whose selection enables an optional dependency.

    Parameters
    ----------
    package:
        The package.

    Returns
    -------
    set[str]
        Feature names, other than ``default``.
    """
    features = package.features
    optional = _optional_dependencies(package)
    direct = {
        name
        for name, entries in features.items()
        if any(_turns_on(entry, optional) for entry in entries)
    }
    return {
        name
        for name in features
        if name != "default" and direct.intersection(_closure(package, [name]))
    }


def dependency_feature_holders(package: Package) -> set[str]:
    """Return the features that name a feature of a dependency.

    `dep/feature` and `dep?/feature` change what a consumer compiles, and may
    bring in the dependency's own optional dependencies, which this package's
    manifest does not show.

    Parameters
    ----------
    package:
        The package.

    Returns
    -------
    set[str]
        Feature names, other than ``default``.
    """
    return {
        name
        for name, entries in package.features.items()
        if name != "default" and any("/" in entry for entry in entries)
    }


def _require_known(
    wanted: tuple[str, ...], features: cabc.Collection[str], where: str
) -> None:
    """Require a selection to name the library's own features.

    A consumer's dependency table cannot name `x/f`, so the library has to
    offer a feature of its own for it.
    """
    _require(wanted, f"{where}.features must name at least one feature")
    unknown = sorted(f for f in wanted if f not in features)
    _require(not unknown, f"{where} names unknown features: {', '.join(unknown)}")


def _selection(
    entry: Json, table: Json, features: cabc.Collection[str], where: str
) -> Selection:
    """Return one declared feature set as a selection."""
    wanted = _strings(entry.get("features", []), f"{where}.features")
    _require_known(wanted, features, where)
    return Selection(
        name=_string(entry.get("name"), f"{where}.name"),
        features=wanted,
        default_features=_boolean(
            entry.get("default-features", True), f"{where}.default-features"
        ),
        canary=_string(entry.get("canary", table["canary"]), f"{where}.canary"),
        run=_boolean(table.get("run", True), "run"),
    )


def _standard_selections(table: Json) -> list[Selection]:
    """Return the default selection and, where declared, the one without it."""
    canary = _string(table.get("canary"), "canary")
    run = _boolean(table.get("run", True), "run")
    selections = [
        Selection("default", (), default_features=True, canary=canary, run=run)
    ]
    if _boolean(table.get("no-default-features"), "no-default-features"):
        selections.append(
            Selection(
                "no-default-features",
                (),
                default_features=False,
                canary=canary,
                run=run,
            )
        )
    return selections


def _selections(table: Json, features: cabc.Collection[str]) -> tuple[Selection, ...]:
    """Return the default, no-default and declared selections."""
    selections = _standard_selections(table)
    entries = table.get("feature-sets", [])
    _require(isinstance(entries, list), "feature-sets must be an array of tables")
    for index, raw in enumerate(entries):
        where = f"feature-sets[{index}]"
        selection = _selection(_keys(raw, _SET_KEYS, where), table, features, where)
        _require(
            selection.name not in {s.name for s in selections},
            f"{where} repeats the name {selection.name!r}",
        )
        selections.append(selection)
    return tuple(selections)


def _exclusions(
    table: Json, features: cabc.Collection[str]
) -> tuple[tuple[str, str], ...]:
    """Return the internal features left unchecked, each with its reason."""
    entries = table.get("internal-features", [])
    _require(isinstance(entries, list), "internal-features must be an array")
    exclusions = []
    for index, raw in enumerate(entries):
        where = f"internal-features[{index}]"
        entry = _keys(raw, frozenset({"name", "reason"}), where)
        name = _string(entry.get("name"), f"{where}.name")
        _require(name in features, f"{where} names unknown feature {name!r}")
        _require(name != "default", f"{where} cannot exclude the default features")
        exclusions.append((name, _string(entry.get("reason"), f"{where}.reason")))
    return tuple(exclusions)


def _dependencies(table: Json) -> tuple[tuple[str, str], ...]:
    """Return the canary's own dependencies."""
    extra = table.get("dependencies", {})
    _require(isinstance(extra, dict), "dependencies must be a table")
    return tuple((name, _dependency(name, value)) for name, value in extra.items())


def _siblings(
    table: Json, package: str, dependencies: tuple[tuple[str, str], ...]
) -> tuple[str, ...]:
    """Return the packages a consumer names beside this one."""
    siblings = _strings(table.get("siblings", []), "siblings")
    _require(package not in siblings, "a package is not its own sibling")
    _require(len(set(siblings)) == len(siblings), "siblings repeats a name")
    twice = sorted(set(siblings).intersection(name for name, _ in dependencies))
    _require(not twice, f"a sibling is also a dependency: {', '.join(twice)}")
    return siblings


def _require_one_fate(
    selections: tuple[Selection, ...], exclusions: tuple[tuple[str, str], ...]
) -> None:
    """Refuse a feature that is both checked and excluded."""
    checked = {f for s in selections for f in s.features}
    both = sorted(checked.intersection(name for name, _ in exclusions))
    _require(not both, f"both checked and internal: {', '.join(both)}")


def _read(package: Package) -> Declaration:
    """Return the declaration that a package's table makes."""
    table = _keys(package.consumer, _TABLE_KEYS, "the table")
    selections = _selections(table, package.features)
    exclusions = _exclusions(table, package.features)
    _require_one_fate(selections, exclusions)
    dependencies = _dependencies(table)
    siblings = _siblings(table, package.name, dependencies)
    return Declaration(selections, dependencies, siblings, exclusions)


def _uncovered(package: Package, name: str) -> str:
    """Name an unchecked feature, what it enables and the set that checks it."""
    enables = ", ".join(package.features[name])
    line = f'{{ name = "{name}", features = ["{name}"] }}'
    return f"{name} (enables {enables}): add {line} to feature-sets"


def _require_coverage(package: Package, declaration: Declaration) -> None:
    """Require features that reach into dependencies to be checked or excluded."""
    wanted = ["default", *(f for s in declaration.selections for f in s.features)]
    covered = _closure(package, wanted, _activating_dependencies(package))
    covered.update(name for name, _ in declaration.exclusions)
    required = optional_features(package) | dependency_feature_holders(package)
    missing = [_uncovered(package, name) for name in sorted(required - covered)]
    _require(
        not missing,
        "these features enable optional dependencies or dependency features and "
        f"are in no checked selection or exclusion: {'; '.join(missing)}; or list "
        'one in internal-features as { name = "...", reason = "..." }',
    )


def parse_declaration(package: Package) -> Declaration | None:
    """Return the check a package declares.

    Parameters
    ----------
    package:
        The package.

    Returns
    -------
    Declaration | None
        The declaration, or ``None`` when the package declares none.

    Raises
    ------
    FreshConsumerError
        If the table is malformed, or a feature that enables an optional
        dependency or a dependency's feature is neither checked nor excluded
        with a reason.
    """
    if package.consumer is None:
        return None
    try:
        declaration = _read(package)
        _require_coverage(package, declaration)
    except FreshConsumerError as error:
        message = f"{package.name}: package.metadata.df12.consumer: {error}"
        raise FreshConsumerError(message) from None
    return declaration
