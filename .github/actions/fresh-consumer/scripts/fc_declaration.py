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


def optional_features(package: Json) -> set[str]:
    """Return the features whose selection enables an optional dependency."""
    features = package["features"]
    optional = {
        dependency.get("rename") or dependency["name"]
        for dependency in package["dependencies"]
        if dependency["optional"]
    }

    def enables(entry: str) -> bool:
        """Return whether one feature entry turns an optional dependency on."""
        if entry.startswith("dep:"):
            return True
        head, slash, _ = entry.partition("/")
        return bool(slash) and head in optional

    return {
        name
        for name in features
        if name != "default"
        and any(enables(e) for f in _closure(features, [name]) for e in features[f])
    }


def _selection(
    entry: Json, name: str, table: Json, features: Json, where: str
) -> Selection:
    """Return one declared feature set as a selection."""
    wanted = _strings(entry.get("features", []), f"{where}.features")
    _require(wanted, f"{where}.features must name at least one feature")
    unknown = sorted(f for f in wanted if "/" not in f and f not in features)
    _require(not unknown, f"{where} names unknown features: {', '.join(unknown)}")
    return Selection(
        name=name,
        features=wanted,
        default_features=_boolean(
            entry.get("default-features", True), f"{where}.default-features"
        ),
        canary=_string(entry.get("canary", table["canary"]), f"{where}.canary"),
        run=_boolean(table.get("run", True), "run"),
    )


def _selections(table: Json, features: Json) -> tuple[Selection, ...]:
    """Return the default, no-default and declared selections."""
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
    entries = table.get("feature-sets", [])
    _require(isinstance(entries, list), "feature-sets must be an array of tables")
    for index, raw in enumerate(entries):
        where = f"feature-sets[{index}]"
        entry = _keys(raw, _SET_KEYS, where)
        name = _string(entry.get("name"), f"{where}.name")
        _require(
            name not in {s.name for s in selections},
            f"{where} repeats the name {name!r}",
        )
        selections.append(_selection(entry, name, table, features, where))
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


def parse_declaration(package: Json) -> Declaration | None:
    """Return the check *package* declares, or ``None`` when it declares none.

    Parameters
    ----------
    package:
        One package as `cargo metadata` describes it.

    Returns
    -------
    Declaration | None
        The selections, extra canary dependencies and exclusions.

    Raises
    ------
    FreshConsumerError
        If the table is malformed, or a feature that enables an optional
        dependency is neither checked nor excluded with a reason.
    """
    raw = ((package.get("metadata") or {}).get("df12") or {}).get("consumer")
    if raw is None:
        return None
    where = f"{package['name']}: package.metadata.df12.consumer"
    features = package["features"]
    try:
        table = _keys(raw, _TABLE_KEYS, "the table")
        selections = _selections(table, features)
        exclusions = _exclusions(table, features)
        checked = {f for s in selections for f in s.features}
        both = sorted(checked.intersection(name for name, _ in exclusions))
        _require(not both, f"both checked and internal: {', '.join(both)}")
        siblings = _strings(table.get("siblings", []), "siblings")
        _require(package["name"] not in siblings, "a package is not its own sibling")
        _require(len(set(siblings)) == len(siblings), "siblings repeats a name")
        extra = table.get("dependencies", {})
        _require(isinstance(extra, dict), "dependencies must be a table")
        dependencies = tuple(
            (name, _dependency(name, value)) for name, value in extra.items()
        )
        twice = sorted(set(siblings).intersection(extra))
        _require(not twice, f"a sibling is also a dependency: {', '.join(twice)}")
    except FreshConsumerError as error:
        message = f"{where}: {error}"
        raise FreshConsumerError(message) from None
    covered = _closure(features, ["default"])
    for selection in selections:
        covered |= _closure(features, selection.features)
    covered |= {name for name, _ in exclusions}
    missing = sorted(optional_features(package) - covered)
    _require(
        not missing,
        f"{where}: these features enable optional dependencies and are in no "
        f"checked selection or exclusion: {', '.join(missing)}",
    )
    return Declaration(selections, dependencies, siblings, exclusions)
