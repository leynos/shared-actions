"""Pure path selection and validation rules for packaging test targets."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath


def _reject_drive_relative_target(inherited: str) -> None:
    """Reject drive-relative targets whose meaning depends on Windows cwd state."""
    windows_path = PureWindowsPath(inherited)
    if windows_path.drive and not windows_path.root:
        message = f"drive-relative Cargo target is ambiguous: {inherited}"
        raise ValueError(message)


def _effective_target_root(project_dir: Path, inherited: str | None) -> Path:
    """Calculate Cargo's lexical target without filesystem or environment access."""
    if inherited:
        _reject_drive_relative_target(inherited)
        candidate = Path(inherited)
        root = candidate if candidate.is_absolute() else project_dir / candidate
    else:
        root = project_dir / "target"
    return root


def _validate_target_root(root: Path) -> None:
    """Resolve symlinks before rejecting a target inside temporary storage."""
    if root.resolve().is_relative_to(
        Path("/tmp").resolve(),  # noqa: S108 - fixed rejection boundary, no allocation.
    ):
        message = f"integration Cargo target must be outside /tmp: {root}"
        raise ValueError(message)


def _validate_owned_parent(project_dir: Path, owned_parent: Path) -> Path:
    """Reject allocation parents that resolve inside sources or temporary storage."""
    resolved_source = project_dir.resolve()
    validated_parent = _effective_target_root(project_dir, str(owned_parent))
    resolved_parent = validated_parent.resolve()
    if resolved_parent == resolved_source or resolved_source in resolved_parent.parents:
        message = (
            f"owned packaging parent must be outside project sources: {owned_parent}"
        )
        raise ValueError(message)
    _validate_target_root(validated_parent)
    return validated_parent


__all__ = [
    "_effective_target_root",
    "_reject_drive_relative_target",
    "_validate_owned_parent",
    "_validate_target_root",
]
