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
import os
import shutil
import typing as typ
from pathlib import Path, PurePosixPath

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


def _normalize_prefix(root: Path, install_prefix: str) -> Path:
    """Ensure the install prefix remains within the package root."""
    prefix = install_prefix.strip()
    relative_prefix = Path(prefix.lstrip("/")) if prefix else Path()
    destination = (root / relative_prefix).resolve()
    root_resolved = root.resolve()
    if destination != root_resolved and root_resolved not in destination.parents:
        msg = f"install_prefix escapes pkgroot: {install_prefix!r}"
        raise ActionError(msg)
    destination.mkdir(parents=True, exist_ok=True)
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
    """Resolve an additional destination and keep it beneath ``prefix``.

    ``source_name`` is the filename supplied by the caller, before symlink
    resolution, so a source-only mapping keeps its documented name.
    """
    relative_path, display = _relative_additional_path(destination_text, source_name)
    resolved_prefix = prefix.resolve()
    destination = (resolved_prefix / relative_path).resolve()
    if destination == resolved_prefix or resolved_prefix not in destination.parents:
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


def _reject_staged_destination(
    destination: Path,
    real_destination: Path,
    staged: cabc.Mapping[Path, _AdditionalFile],
) -> None:
    """Reject a destination that aliases or nests with a staged extra."""
    existing = staged.get(destination)
    if existing is not None:
        msg = (
            "Duplicate additional file destination "
            f"{existing.destination} and {real_destination}"
        )
        raise ActionError(msg)
    for other, other_extra in staged.items():
        if _paths_overlap(destination, other):
            msg = (
                "Additional file destination conflicts with another "
                f"additional file: {real_destination} and "
                f"{other_extra.destination}"
            )
            raise ActionError(msg)


def _reject_reserved_destination(
    destination: Path,
    real_destination: Path,
    reserved_lookup: cabc.Mapping[Path, tuple[Path, str]],
) -> None:
    """Reject a destination that aliases or nests with a reserved file."""
    for reserved_key, (reserved_path, description) in reserved_lookup.items():
        if _paths_overlap(destination, reserved_key):
            msg = (
                f"Additional file destination {real_destination} collides "
                f"with the {description} at {reserved_path}"
            )
            raise ActionError(msg)


def _validate_additional_conflicts(
    extras: cabc.Sequence[_AdditionalFile],
    reserved: cabc.Mapping[Path, str],
    *,
    semantics: VolumeSemantics,
) -> None:
    """Reject conflicting additional destinations before staging begins."""
    reserved_lookup = {
        comparison_path(path, semantics): (path, description)
        for path, description in reserved.items()
    }
    staged: dict[Path, _AdditionalFile] = {}
    for extra in extras:
        destination = comparison_path(extra.destination, semantics)
        _reject_staged_destination(destination, extra.destination, staged)
        _reject_reserved_destination(destination, extra.destination, reserved_lookup)
        staged[destination] = extra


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
    prefix: Path,
    reserved: cabc.Mapping[Path, str],
    *,
    semantics: VolumeSemantics,
) -> list[_AdditionalFile]:
    """Validate the parsed additional payload files."""
    extras: list[_AdditionalFile] = []
    for source_text, destination_text in specs:
        source_path = Path(source_text)
        source = _additional_source(source_text)
        destination = _resolve_additional_destination(
            destination_text, source_path.name, prefix
        )
        extras.append(_AdditionalFile(source=source, destination=destination))
    _validate_additional_conflicts(extras, reserved, semantics=semantics)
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
    extra.destination.parent.mkdir(parents=True, exist_ok=True)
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
    reserved = {_binary_destination(prefix, name).resolve(): "binary"}
    if optional.manpage is not None:
        manpage_destination = _manpage_destination(prefix, name, optional.manpage)
        reserved[manpage_destination.resolve()] = "manpage"
    if optional.license is not None:
        reserved[_license_destination(prefix, name).resolve()] = "licence"
    return reserved


_RESET_DIRECTORY_NAMES = ("pkgroot", "build", "Resources")


def _is_reset_path(
    candidate: Path, reset_dirs: cabc.Sequence[Path], dist_xml: Path
) -> bool:
    """Return whether the staging reset removes ``candidate``."""
    if candidate == dist_xml:
        return True
    return any(
        candidate == directory or directory in candidate.parents
        for directory in reset_dirs
    )


_MAX_LINK_HOPS = 64


def _link_key(path: Path) -> Path:
    """Return a normalized key for cycle detection along a link chain."""
    return Path(os.path.normpath(path))


def _symlink_targets(path: Path) -> cabc.Iterator[Path]:
    """Yield each symlink target on the chain from ``path``.

    Link paths are tracked in normalized form and the walk is bounded, so a
    relative cycle that spells the same entry through ``..`` terminates.
    """
    current = path
    seen: set[Path] = set()
    while current.is_symlink():
        key = _link_key(current)
        if key in seen or len(seen) >= _MAX_LINK_HOPS:
            break
        seen.add(key)
        target = current.readlink()
        if not target.is_absolute():
            target = current.parent / target
        yield target
        current = target


def _same_entry(first: Path, second: Path) -> bool:
    """Return whether two paths name the same entry, not following links."""
    try:
        return os.path.samestat(first.lstat(), second.lstat())
    except OSError:
        return False


def _resolved(path: Path) -> Path | None:
    """Return ``path`` with symlinks resolved, or ``None`` if unresolvable."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return None


def _same_directory(first: Path, second: Path) -> bool:
    """Return whether two paths resolve to the same directory."""
    try:
        return first.samefile(second)
    except OSError:
        return False


def _is_dist_xml_alias(candidate: Path, dist_xml: Path, *, ignore_case: bool) -> bool:
    """Return whether ``candidate`` names the dist.xml entry through an alias."""
    if not _same_directory(candidate.parent, dist_xml.parent):
        return False
    if candidate.name == dist_xml.name:
        return True
    return ignore_case and candidate.name.casefold() == dist_xml.name.casefold()


def _candidate_key(path: Path) -> tuple[Path, str]:
    """Return a traversal key that keeps distinct parent locations apart.

    The parent is resolved so cycles that spell the same link through ``..``
    share a key, while the raw final component keeps two entries beneath
    different directories distinct even when their lexical spellings agree.
    """
    parent = path.parent
    resolved_parent = _resolved(parent)
    base = resolved_parent if resolved_parent is not None else _link_key(parent)
    return (base, path.name)


def _candidate_touches_reset(
    candidate: Path,
    reset_dirs: cabc.Sequence[Path],
    dist_xml: Path,
    *,
    ignore_case: bool,
) -> bool:
    """Return whether ``candidate`` names a reset entry or an alias of one."""
    if _is_reset_path(candidate, reset_dirs, dist_xml):
        return True
    if _is_dist_xml_alias(candidate, dist_xml, ignore_case=ignore_case):
        return True
    resolved = _resolved(candidate)
    if resolved is not None and _is_reset_path(resolved, reset_dirs, dist_xml):
        return True
    return any(_same_entry(candidate, directory) for directory in reset_dirs)


def _neighbours(candidate: Path) -> cabc.Iterator[Path]:
    """Yield the ancestors and symlink targets of ``candidate``."""
    yield from candidate.parents
    yield from _symlink_targets(candidate)


def _path_touches_reset(
    path: Path,
    reset_dirs: cabc.Sequence[Path],
    dist_xml: Path,
    *,
    ignore_case: bool,
) -> bool:
    """Return whether ``path`` or any link or ancestor touches a reset path."""
    pending = [path]
    visited: set[tuple[Path, str]] = set()
    while pending:
        candidate = pending.pop()
        key = _candidate_key(candidate)
        if key in visited:
            continue
        visited.add(key)
        if _candidate_touches_reset(
            candidate, reset_dirs, dist_xml, ignore_case=ignore_case
        ):
            return True
        pending.extend(_neighbours(candidate))
    return False


def _reject_staging_sources(
    specs: cabc.Sequence[tuple[str, str]],
    work_dir: Path,
    *,
    ignore_case: bool,
) -> None:
    """Reject additional sources that the staging reset would delete.

    The reset unlinks the staging entries themselves, so comparisons use the
    entry paths beneath the resolved work directory rather than resolving a
    ``build``, ``Resources`` or ``dist.xml`` symlink to its target, which the
    reset leaves in place.
    """
    staging_root = work_dir.resolve()
    reset_dirs = [staging_root / name for name in _RESET_DIRECTORY_NAMES]
    dist_xml = staging_root / "dist.xml"
    for source_text, _ in specs:
        supplied = Path(source_text).expanduser().absolute()
        if _path_touches_reset(supplied, reset_dirs, dist_xml, ignore_case=ignore_case):
            msg = (
                "Additional file source must be outside the action staging "
                f"paths: {source_text}"
            )
            raise ActionError(msg)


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

    work_dir = action_work_dir()
    root = work_dir / "pkgroot"
    build_dir = work_dir / "build"
    resources_dir = work_dir / "Resources"

    specs = _split_additional_specs(additional_files)
    semantics = probe_volume_semantics_in_scratch(work_dir) if specs else None
    _reject_staging_sources(
        specs,
        work_dir,
        ignore_case=semantics.ignore_case if semantics is not None else False,
    )

    _reset_staging_dirs(root, build_dir, resources_dir)
    dist_xml = work_dir / "dist.xml"
    remove_file(dist_xml, context=f"Distribution XML '{dist_xml}'")

    destination_prefix = _normalize_prefix(root, install_prefix)
    optional = _resolve_optional_files(manpage, license_file)
    reserved = _reserved_destinations(destination_prefix, name, optional)

    extras: list[_AdditionalFile] = []
    if semantics is not None:
        extras = _prepare_additional_files(
            specs, destination_prefix, reserved, semantics=semantics
        )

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
