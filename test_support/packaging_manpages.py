"""Generated man-page discovery under the frozen Cargo target root."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

    from test_support.packaging_records import PackagingConfig


def _resolve_man_page(
    target_root: Path,
    target: str,
    config: PackagingConfig,
) -> Path:
    """Locate the man page for *config.bin_name*.

    Prefers the stable ``target/generated-man/<target>/release/<bin>.1`` path.
    Falls back to the legacy Cargo build-output glob when the stable path is
    absent.  Raises ``FileNotFoundError`` when no match is found and
    ``RuntimeError`` when multiple legacy matches are found.
    """
    stable = target_root / f"generated-man/{target}/release/{config.bin_name}.1"
    if stable.exists():
        return stable
    matches = list(
        target_root.glob(
            f"{target}/release/build/{config.name}-*/out/{config.bin_name}.1"
        )
    )
    if len(matches) == 0:
        message = (
            f"{config.name} man page not found at {stable} "
            f"or under target/{target}/release/build/*/out/"
        )
        raise FileNotFoundError(message)
    if len(matches) > 1:
        paths = "\n  ".join(str(match) for match in matches)
        message = (
            f"expected exactly one legacy man page for {config.name}, "
            f"found {len(matches)}:\n  {paths}"
        )
        raise RuntimeError(message)
    return matches[0]
