#!/usr/bin/env -S uv run python
# /// script
# requires-python = ">=3.12"
# dependencies = ["cyclopts>=2.9"]
# ///

"""Stage the payload root for the macOS installer component package.

The payload root mirrors the target filesystem. This module places the
binary, the optional manual page and licence, and any caller-supplied
additional files beneath ``install-prefix`` before ``pkgbuild`` runs.

``additional-files`` (passed by ``action.yml`` as ``INPUT_ADDITIONAL_FILES``)
holds newline-separated ``source|relative/destination`` mappings. A mapping
without a destination installs the supplied source filename at the prefix
root. Every source must be an existing regular file, and every destination
must stay beneath the prefix, name a file rather than a directory, and avoid
the binary, manual page, licence, and other additional files.

Collision checks use the payload volume's filename semantics from
``_volume_semantics``. ``probe_volume_semantics_in_scratch`` runs only when
additional files are supplied, and ``comparison_path`` builds the comparison
keys.
"""

from __future__ import annotations

import dataclasses
import gzip
import itertools
import os
import shutil
import typing as typ
from pathlib import Path, PurePosixPath

from _filesystem_inspection import ScratchProber, VolumeInspector
from _staging_guard import (
    probe_dist_xml_name_equivalence,
    reject_staging_sources,
)
from _utils import (
    ActionError,
    Parameter,
    action_work_dir,
    configure_app,
    ensure_regular_file,
    remove_file,
    run_app,
)
from _volume_semantics import comparison_path, probe_volume_semantics_in_scratch

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from _filesystem_inspection import Inspection, VolumeProber
    from _volume_semantics import VolumeSemantics

app = configure_app()


@dataclasses.dataclass(frozen=True)
class _AdditionalFile:
    """A validated additional payload file and its destination."""

    source: Path
    destination: Path


def _safe_unlink(path: Path) -> None:
    """Remove files or directories if they already exist."""
    if not path.exists():
        return
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _reset_staging_dirs(*paths: Path) -> None:
    """Clear staging directories before the new build."""
    for path in paths:
        _safe_unlink(path)
        path.mkdir(parents=True, exist_ok=True)


def _destination_prefix(root: Path, install_prefix: str) -> Path:
    """Return the validated install prefix beneath ``root``.

    Validation is lexical and read-only. ``root`` is the staging entry the
    reset replaces, so resolving a stale ``pkgroot`` symlink here would point
    later staging at its old target; the caller creates the fresh directory
    after the reset.
    """
    prefix = install_prefix.strip()
    relative_prefix = Path(prefix.lstrip("/")) if prefix else Path()
    lexical_root = Path(os.path.normpath(root))
    destination = (
        Path(os.path.normpath(lexical_root / relative_prefix))
        if str(relative_prefix)
        else lexical_root
    )
    if destination != lexical_root and lexical_root not in destination.parents:
        msg = f"install_prefix escapes pkgroot: {install_prefix!r}"
        raise ActionError(msg)
    return destination


def _binary_destination(prefix: Path, name: str) -> Path:
    """Return the staged binary path beneath ``prefix``."""
    return prefix / "bin" / name


def _man_section(manpage_path: Path) -> str:
    """Return the manual section named by the file, defaulting to ``1``."""
    name = manpage_path.name.removesuffix(".gz")
    if "." in name:
        section = name.rsplit(".", 1)[-1]
        if section and section[0].isdigit():
            return section
    return "1"


def _manpage_destination(prefix: Path, name: str, manpage_path: Path) -> Path:
    """Return the staged, gzip-compressed manpage path beneath ``prefix``."""
    section = _man_section(manpage_path)
    return prefix / "share" / "man" / f"man{section}" / f"{name}.{section}.gz"


def _license_destination(prefix: Path, name: str) -> Path:
    """Return the staged licence path beneath ``prefix``."""
    return prefix / "share" / "doc" / name / "LICENSE"


def _split_additional_specs(raw: str | None) -> list[tuple[str, str]]:
    """Split ``raw`` into non-blank source and destination text pairs."""
    specs: list[tuple[str, str]] = []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        source_text, _, destination_text = stripped.partition("|")
        source_text = source_text.strip()
        if not source_text:
            msg = f"Additional file source is empty: {stripped!r}"
            raise ActionError(msg)
        specs.append((source_text, destination_text.strip()))
    return specs


def _ends_with_directory_component(destination_text: str) -> bool:
    """Return whether the destination names a directory, not a file."""
    if destination_text.endswith(("/", "\\")):
        return True
    terminal = destination_text.rstrip("/").rsplit("/", 1)[-1]
    return terminal in {".", ".."}


def _relative_additional_path(
    destination_text: str,
    source_name: str,
) -> tuple[Path, str]:
    """Return the relative destination path and the text used in errors."""
    if not destination_text:
        return Path(source_name), source_name

    relative = PurePosixPath(destination_text)
    if relative.is_absolute() or Path(destination_text).is_absolute():
        msg = (
            "Additional file destination must be relative to the "
            f"install prefix: {destination_text!r}"
        )
        raise ActionError(msg)
    if not relative.parts or _ends_with_directory_component(destination_text):
        msg = (
            "Additional file destination must include a filename, "
            f"not just a directory: {destination_text!r}"
        )
        raise ActionError(msg)
    return Path(*relative.parts), destination_text


def _resolve_additional_destination(
    destination_text: str,
    source_name: str,
    prefix: Path,
) -> Path:
    """Return the lexical destination beneath ``prefix``.

    Destinations are validated against the fresh post-reset layout, where the
    prefix contains no symlinks. Following a stale symlink from the previous
    pkgroot would stage an additional file outside the requested path (or
    reject a valid mapping), so the path is normalized lexically instead.

    ``source_name`` is the filename supplied by the caller, before symlink
    resolution, so a source-only mapping keeps its documented name.
    """
    relative_path, display = _relative_additional_path(destination_text, source_name)
    destination = Path(os.path.normpath(prefix / relative_path))
    if destination == prefix or prefix not in destination.parents:
        msg = f"Additional file destination escapes the install prefix: {display!r}"
        raise ActionError(msg)
    return destination


def _paths_overlap(first: Path, second: Path) -> bool:
    """Return whether ``first`` and ``second`` are equal or nested."""
    if first == second:
        return True
    if first in second.parents:
        return True
    return second in first.parents


@dataclasses.dataclass(frozen=True)
class _ConflictContext:
    """Volume facts used to confirm destination conflicts."""

    semantics: VolumeSemantics
    prefix: Path
    inspection: Inspection


@dataclasses.dataclass(frozen=True)
class _ConflictEntry:
    """One destination taking part in conflict confirmation."""

    path: Path
    description: str | None


@dataclasses.dataclass(frozen=True)
class _ConflictScan:
    """Destination entries, comparison keys and volume facts being scanned."""

    entries: cabc.Sequence[_ConflictEntry]
    keys: cabc.Sequence[Path]
    context: _ConflictContext
    prober: VolumeProber


@dataclasses.dataclass(frozen=True)
class _ConflictDecisions:
    """Pairs the payload volume confirms as equal or nesting."""

    equal: frozenset[tuple[int, int]]
    nested: frozenset[tuple[int, int]]


def _conflict_entries(
    extras: cabc.Sequence[_AdditionalFile],
    reserved: cabc.Mapping[Path, str],
) -> list[_ConflictEntry]:
    """Return extras followed by reserved destinations, with stable indices."""
    entries = [_ConflictEntry(extra.destination, None) for extra in extras]
    entries.extend(
        _ConflictEntry(path, description) for path, description in reserved.items()
    )
    return entries


def _probe_nested_collision(
    first: Path,
    second: Path,
    context: _ConflictContext,
    prober: VolumeProber,
) -> bool:
    """Return whether nested destinations share the same ancestor entry.

    This is a write-capable check: the prober creates and removes temporary
    entries beneath its scratch directory.
    """
    first_parts = first.relative_to(context.prefix).parts
    second_parts = second.relative_to(context.prefix).parts
    if len(first_parts) == len(second_parts) or not context.semantics.normalize_unicode:
        return True
    shallow, shallow_parts, deep = (
        (first, first_parts, second)
        if len(first_parts) < len(second_parts)
        else (second, second_parts, first)
    )
    deep_parts = deep.relative_to(context.prefix).parts
    ancestor = context.prefix.joinpath(*deep_parts[: len(shallow_parts)])
    return prober.probe_paths_equivalent(shallow, ancestor, prefix=context.prefix)


def _confirm_conflicts(
    extras: cabc.Sequence[_AdditionalFile],
    reserved: cabc.Mapping[Path, str],
    context: _ConflictContext,
    prober: VolumeProber,
) -> _ConflictDecisions:
    """Probe the volume for the destination pairs validation needs.

    This is the write-capable phase: the prober creates and removes temporary
    entries beneath its scratch directory. Validation consumes only the
    returned decisions.
    """
    entries = _conflict_entries(extras, reserved)
    scan = _ConflictScan(
        entries=entries,
        keys=[comparison_path(entry.path, context.semantics) for entry in entries],
        context=context,
        prober=prober,
    )
    equal: set[tuple[int, int]] = set()
    nested: set[tuple[int, int]] = set()
    for first_index, second_index in itertools.combinations(range(len(entries)), 2):
        pair = _classify_conflict_pair(first_index, second_index, scan)
        if pair == "equal":
            equal.add((first_index, second_index))
        elif pair == "nested":
            nested.add((first_index, second_index))
    return _ConflictDecisions(equal=frozenset(equal), nested=frozenset(nested))


def _classify_conflict_pair(
    first_index: int, second_index: int, scan: _ConflictScan
) -> str | None:
    """Classify a destination pair as volume-confirmed equal, nested or clear."""
    if scan.keys[first_index] == scan.keys[second_index]:
        if not scan.context.semantics.normalize_unicode or (
            scan.prober.probe_paths_equivalent(
                scan.entries[first_index].path,
                scan.entries[second_index].path,
                prefix=scan.context.prefix,
            )
        ):
            return "equal"
        return None
    if _paths_overlap(
        scan.keys[first_index], scan.keys[second_index]
    ) and _probe_nested_collision(
        scan.entries[first_index].path,
        scan.entries[second_index].path,
        scan.context,
        scan.prober,
    ):
        return "nested"
    return None


def _split_extra_reserved(
    first: _ConflictEntry, second: _ConflictEntry
) -> tuple[_ConflictEntry, _ConflictEntry]:
    """Return the extra and reserved entries of a mixed conflict pair."""
    if first.description is None:
        return first, second
    return second, first


def _conflict_message(
    first: _ConflictEntry, second: _ConflictEntry, *, duplicate: bool
) -> str:
    """Return the error message for a confirmed conflict pair."""
    if first.description is None and second.description is None:
        if duplicate:
            return (
                f"Duplicate additional file destination {first.path} and {second.path}"
            )
        return (
            "Additional file destination conflicts with another "
            f"additional file: {first.path} and {second.path}"
        )
    extra, reserved_entry = _split_extra_reserved(first, second)
    return (
        f"Additional file destination {extra.path} collides with the "
        f"{reserved_entry.description} at {reserved_entry.path}"
    )


def _raise_first_conflict(
    entries: cabc.Sequence[_ConflictEntry],
    pairs: cabc.Iterable[tuple[int, int]],
    *,
    duplicate: bool,
) -> None:
    """Raise for the first confirmed conflict pair, if any."""
    for first_index, second_index in sorted(pairs):
        msg = _conflict_message(
            entries[first_index], entries[second_index], duplicate=duplicate
        )
        raise ActionError(msg)


def _validate_additional_conflicts(
    extras: cabc.Sequence[_AdditionalFile],
    reserved: cabc.Mapping[Path, str],
    decisions: _ConflictDecisions,
) -> None:
    """Reject the conflict pairs the volume confirmation established."""
    entries = _conflict_entries(extras, reserved)
    _raise_first_conflict(entries, decisions.equal, duplicate=True)
    _raise_first_conflict(entries, decisions.nested, duplicate=False)


def _additional_source(source_text: str) -> Path:
    """Return the validated source path for an additional file."""
    try:
        return ensure_regular_file(Path(source_text), "Additional file source")
    except ActionError:
        raise
    except (OSError, RuntimeError) as exc:
        msg = f"Additional file source could not be resolved: {source_text}: {exc}"
        raise ActionError(msg) from exc


def _prepare_additional_files(
    specs: cabc.Sequence[tuple[str, str]],
    reserved: cabc.Mapping[Path, str],
    context: _ConflictContext,
    prober: VolumeProber,
) -> list[_AdditionalFile]:
    """Resolve, confirm and validate the parsed additional payload files."""
    extras: list[_AdditionalFile] = []
    for source_text, destination_text in specs:
        source_path = Path(source_text)
        source = _additional_source(source_text)
        destination = _resolve_additional_destination(
            destination_text, source_path.name, context.prefix
        )
        extras.append(_AdditionalFile(source=source, destination=destination))
    decisions = _confirm_conflicts(extras, reserved, context, prober)
    _validate_additional_conflicts(extras, reserved, decisions)
    return extras


def _stage_binary(binary_path: Path, destination_prefix: Path, name: str) -> None:
    """Copy the binary into ``bin`` under the prefix and make it executable."""
    dest = _binary_destination(destination_prefix, name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary_path, dest)
    dest.chmod(0o755)


def _stage_manpage(manpage_path: Path, destination_prefix: Path, name: str) -> None:
    """Copy the manpage under ``share/man``, gzip-compressing it when needed."""
    man_dest_gz = _manpage_destination(destination_prefix, name, manpage_path)
    man_dest_gz.parent.mkdir(parents=True, exist_ok=True)

    if manpage_path.suffix == ".gz":
        shutil.copy2(manpage_path, man_dest_gz)
    else:
        with (
            manpage_path.open("rb") as source,
            gzip.GzipFile(
                filename=str(man_dest_gz), mode="wb", compresslevel=9, mtime=0
            ) as target,
        ):
            shutil.copyfileobj(source, target)
    man_dest_gz.chmod(0o644)


def _stage_license(license_path: Path, destination_prefix: Path, name: str) -> None:
    """Copy the licence to ``share/doc/<name>/LICENSE`` with mode 0644."""
    dest_license = _license_destination(destination_prefix, name)
    dest_license.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(license_path, dest_license)
    dest_license.chmod(0o644)


def _stage_additional_file(extra: _AdditionalFile) -> None:
    """Copy an additional file to its destination, preserving its mode.

    Refuse to overwrite an existing payload entry. The comparison keys model
    the volume's filename rules, but a rule they do not model could otherwise
    make this copy silently replace the binary, manual page, licence or an
    earlier extra.
    """
    if extra.destination.is_symlink() or extra.destination.exists():
        msg = (
            "Additional file destination already exists; refusing to "
            f"overwrite it: {extra.destination}"
        )
        raise ActionError(msg)
    try:
        extra.destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        msg = (
            "Could not create the parent directory for additional file "
            f"{extra.destination}: {exc}"
        )
        raise ActionError(msg) from exc
    shutil.copy2(extra.source, extra.destination)


@dataclasses.dataclass(frozen=True)
class _OptionalFiles:
    """Validated paths of the optional man page and licence."""

    manpage: Path | None
    license: Path | None


def _resolve_optional_files(
    manpage: str | None, license_file: str | None
) -> _OptionalFiles:
    """Validate the optional man page and licence inputs."""
    manpage_path = ensure_regular_file(Path(manpage), "Manpage") if manpage else None
    license_path = (
        ensure_regular_file(Path(license_file), "License file")
        if license_file
        else None
    )
    return _OptionalFiles(manpage=manpage_path, license=license_path)


def _reserved_destinations(
    prefix: Path,
    name: str,
    optional: _OptionalFiles,
) -> dict[Path, str]:
    """Return the built-in payload paths that additional files must not use."""
    reserved = {Path(os.path.normpath(_binary_destination(prefix, name))): "binary"}
    if optional.manpage is not None:
        manpage_destination = _manpage_destination(prefix, name, optional.manpage)
        reserved[Path(os.path.normpath(manpage_destination))] = "manpage"
    if optional.license is not None:
        licence_destination = _license_destination(prefix, name)
        reserved[Path(os.path.normpath(licence_destination))] = "licence"
    return reserved


@app.default
def main(
    *,
    name: typ.Annotated[str, Parameter(required=True)],
    install_prefix: typ.Annotated[str, Parameter(required=True)],
    binary: typ.Annotated[str, Parameter(required=True)],
    manpage: typ.Annotated[str | None, Parameter()] = None,
    license_file: typ.Annotated[str | None, Parameter()] = None,
    additional_files: typ.Annotated[str | None, Parameter()] = None,
) -> None:
    """Create the directory layout expected by ``pkgbuild``.

    Parameters
    ----------
    name : str
        Display name used for the binary, man page and licence destinations.
    install_prefix : str
        Prefix beneath the package root that receives the payload.
    binary : str
        Path to the compiled executable.
    manpage : str | None
        Optional path to a man page, gzip-compressed when staged.
    license_file : str | None
        Optional path to the licence text.
    additional_files : str | None
        Newline-separated ``source|relative/destination`` mappings. A mapping
        without a destination installs the supplied filename at the prefix
        root. Sources must be existing regular files outside the action
        staging paths (``pkgroot``, ``build``, ``Resources``, and
        ``dist.xml``); destinations must stay beneath the prefix and avoid the
        built-in payload paths and other extras.

    Raises
    ------
    ActionError
        When an input is missing, a destination is invalid, or payload entries
        collide.
    """
    binary_path = ensure_regular_file(Path(binary), "Binary")

    work_dir = action_work_dir().resolve()
    root = work_dir / "pkgroot"
    build_dir = work_dir / "build"
    resources_dir = work_dir / "Resources"
    dist_xml = work_dir / "dist.xml"

    specs = _split_additional_specs(additional_files)
    semantics = probe_volume_semantics_in_scratch(work_dir) if specs else None
    inspection = VolumeInspector()
    prober = ScratchProber(scratch=work_dir, inspector=inspection)
    name_probes = probe_dist_xml_name_equivalence(specs, work_dir, inspection, prober)
    reject_staging_sources(specs, work_dir, inspection, name_probes)

    destination_prefix = _destination_prefix(root, install_prefix)
    optional = _resolve_optional_files(manpage, license_file)
    reserved = _reserved_destinations(destination_prefix, name, optional)

    extras: list[_AdditionalFile] = []
    if semantics is not None:
        context = _ConflictContext(
            semantics=semantics,
            prefix=destination_prefix,
            inspection=inspection,
        )
        extras = _prepare_additional_files(specs, reserved, context, prober)

    _reset_staging_dirs(root, build_dir, resources_dir)
    remove_file(dist_xml, context=f"Distribution XML '{dist_xml}'")
    destination_prefix.mkdir(parents=True, exist_ok=True)

    _stage_binary(binary_path, destination_prefix, name)

    if optional.manpage is not None:
        _stage_manpage(optional.manpage, destination_prefix, name)

    if optional.license is not None:
        _stage_license(optional.license, destination_prefix, name)

    for extra in extras:
        _stage_additional_file(extra)

    print(f"Prepared payload root at {root}")


if __name__ == "__main__":
    run_app(app)
