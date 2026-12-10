"""Packaging error types shared by the linux-packages scripts."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path


class PackagingError(RuntimeError):
    """Raised when packaging inputs cannot be processed."""

    @classmethod
    def unsupported_target(cls, target: str) -> PackagingError:
        """Return an error describing an unsupported target triple."""
        return cls(f"unsupported target triple: {target}")

    @classmethod
    def invalid_mode(cls, mode: str, target_desc: str) -> PackagingError:
        """Return an error describing an invalid file mode entry."""
        return cls(f"invalid file mode '{mode}' for {target_desc}")

    @classmethod
    def missing_bin(cls) -> PackagingError:
        """Return an error indicating the binary name input was omitted."""
        return cls("bin-name input is required")

    @classmethod
    def missing_version(cls) -> PackagingError:
        """Return an error indicating the version input was omitted."""
        return cls("version input is required")

    @classmethod
    def missing_formats(cls) -> PackagingError:
        """Return an error describing a missing packaging format list."""
        return cls("no packaging formats provided")

    @classmethod
    def invalid_additional_file(cls, spec: str, reason: str) -> PackagingError:
        """Return an error describing an invalid additional file mapping."""
        return cls(f"invalid additional file '{spec}': {reason}")

    @classmethod
    def missing_additional_source(cls, spec: str, source: Path) -> PackagingError:
        """Return an error when an additional file source cannot be resolved."""
        return cls(f"additional file source not found for '{spec}': {source}")

    @classmethod
    def additional_source_not_file(cls, spec: str, source: Path) -> PackagingError:
        """Return an error when an additional file source is not a regular file."""
        return cls(
            f"additional file source is not a regular file for '{spec}': {source}"
        )

    @classmethod
    def additional_destination_collision(
        cls, spec: str, destination: str
    ) -> PackagingError:
        """Return an error when an additional destination is already used."""
        return cls(
            "additional file destination collides with existing package "
            f"content for '{spec}': {destination}"
        )

    @classmethod
    def missing_man_page(cls, path: Path) -> PackagingError:
        """Return an error when a man page source is missing or not a file."""
        return cls(f"man page not found: {path}")

    @classmethod
    def output_source_collision(cls, path: Path) -> PackagingError:
        """Return an error when a packaged source is a package output path."""
        return cls(f"package output collides with a packaged source: {path}")

    @classmethod
    def config_source_collision(cls, path: Path) -> PackagingError:
        """Return an error when the config path overwrites a packaged source."""
        return cls(f"configuration path is also a packaged source: {path}")

    @classmethod
    def man_stage_collision(cls, path: Path) -> PackagingError:
        """Return an error when man staging would overwrite an additional source."""
        return cls(f"man-page staging output is also an additional source: {path}")

    @classmethod
    def path_inspection_failed(cls, path: Path) -> PackagingError:
        """Return an error when a source path cannot be inspected."""
        return cls(f"could not inspect packaged source: {path}")


__all__ = ["PackagingError"]
