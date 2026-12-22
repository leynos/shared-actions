"""Read a library's consumer declaration and check that it covers its features.

The package description is the one `cargo metadata` prints for the packaged,
normalized manifest, so the declaration checked is the one published.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from fc_model import FreshConsumerError, Selection

if typ.TYPE_CHECKING:
    from fc_model import Json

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
_LIBRARY_KINDS = frozenset(
    {"lib", "rlib", "dylib", "cdylib", "staticlib", "proc-macro"}
)


@dc.dataclass(frozen=True)
class Declaration:
    """The check a library declares in `package.metadata.df12.consumer`."""

    selections: tuple[Selection, ...]
    dependencies: tuple[tuple[str, str], ...]
    siblings: tuple[str, ...]
    exclusions: tuple[tuple[str, str], ...]


def is_library(package: Json) -> bool:
    """Return whether *package* offers a library or procedural-macro target."""
    return any(
        _LIBRARY_KINDS.intersection(target["kind"]) for target in package["targets"]
    )


def is_publishable(package: Json) -> bool:
    """Return whether *package* does not set `publish = false`."""
    return package.get("publish") != []


def permits_crates_io(package: Json) -> bool:
    """Return whether *package* may be published to crates.io."""
    publish = package.get("publish")
    return publish is None or "crates-io" in publish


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
        names = ", ".join(map(_toml_string, _strings(table["features"], where)))
        fields.append(f"features = [{names}]")
    if "default-features" in table:
        flag = _boolean(table["default-features"], where)
        fields.append(f"default-features = {str(flag).lower()}")
    return "{ " + ", ".join(fields) + " }"


def _closure(features: Json, roots: typ.Iterable[str]) -> set[str]:
    """Return every feature that enabling *roots* turns on.

    `x/f` turns on dependency `x`, and with it the feature `x` where there is
    one. The weak form `x?/f` turns nothing on.
    """
    seen: set[str] = set()
    pending = list(roots)
    while pending:
        entry = pending.pop()
        head, slash, _ = entry.partition("/")
        name = head if slash else entry
        if name in features and name not in seen:
            seen.add(name)
            pending.extend(features[name])
    return seen


def _optional_dependencies(package: Json) -> set[str]:
    """Return the names by which features refer to optional dependencies."""
    return {
        dependency.get("rename") or dependency["name"]
        for dependency in package["dependencies"]
        if dependency["optional"]
    }


def _turns_on(entry: str, optional: set[str]) -> bool:
    """Return whether one feature entry turns an optional dependency on."""
    if entry.startswith("dep:"):
        return True
    head, slash, _ = entry.partition("/")
    return bool(slash) and head in optional


def optional_features(package: Json) -> set[str]:
    """Return the features whose selection enables an optional dependency."""
    features = package["features"]
    optional = _optional_dependencies(package)
    direct = {
        name
        for name, entries in features.items()
        if any(_turns_on(entry, optional) for entry in entries)
    }
    return {
        name
        for name in features
        if name != "default" and direct.intersection(_closure(features, [name]))
    }


def _require_known(wanted: tuple[str, ...], features: Json, where: str) -> None:
    """Refuse a selection that names no feature, or one that does not exist."""
    _require(wanted, f"{where}.features must name at least one feature")
    unknown = sorted(f for f in wanted if "/" not in f and f not in features)
    _require(not unknown, f"{where} names unknown features: {', '.join(unknown)}")


def _selection(entry: Json, table: Json, features: Json, where: str) -> Selection:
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


def _selections(table: Json, features: Json) -> tuple[Selection, ...]:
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


def _exclusions(table: Json, features: Json) -> tuple[tuple[str, str], ...]:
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


def _read(raw: object, package: Json) -> Declaration:
    """Return the declaration that the table *raw* makes."""
    features = package["features"]
    table = _keys(raw, _TABLE_KEYS, "the table")
    selections = _selections(table, features)
    exclusions = _exclusions(table, features)
    _require_one_fate(selections, exclusions)
    dependencies = _dependencies(table)
    siblings = _siblings(table, package["name"], dependencies)
    return Declaration(selections, dependencies, siblings, exclusions)


def _require_coverage(package: Json, declaration: Declaration) -> None:
    """Require every optional dependency's feature to be checked or excluded."""
    features = package["features"]
    wanted = ["default", *(f for s in declaration.selections for f in s.features)]
    covered = _closure(features, wanted)
    covered.update(name for name, _ in declaration.exclusions)
    missing = sorted(optional_features(package) - covered)
    _require(
        not missing,
        "these features enable optional dependencies and are in no checked "
        f"selection or exclusion: {', '.join(missing)}",
    )


def parse_declaration(package: Json) -> Declaration | None:
    """Return the check *package* declares, or ``None`` when it declares none.

    Parameters
    ----------
    package:
        One package as `cargo metadata` describes it.

    Returns
    -------
    Declaration | None
        The selections, extra canary dependencies, siblings and exclusions.

    Raises
    ------
    FreshConsumerError
        If the table is malformed, or a feature that enables an optional
        dependency is neither checked nor excluded with a reason.
    """
    raw = ((package.get("metadata") or {}).get("df12") or {}).get("consumer")
    if raw is None:
        return None
    try:
        declaration = _read(raw, package)
        _require_coverage(package, declaration)
    except FreshConsumerError as error:
        message = f"{package['name']}: package.metadata.df12.consumer: {error}"
        raise FreshConsumerError(message) from None
    return declaration
