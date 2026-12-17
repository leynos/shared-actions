"""Environment precedence for child processes in packaging test consumers."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _package_child_environment(
    plumbum_environment: cabc.Mapping[str, str],
    process_environment: cabc.Mapping[str, str],
    frozen_inputs: cabc.Mapping[str, str],
) -> dict[str, str]:
    """Merge Plumbum, process and frozen inputs in that precedence order."""
    return {
        **{key: str(value) for key, value in plumbum_environment.items()},
        **{key: str(value) for key, value in process_environment.items()},
        **{key: str(value) for key, value in frozen_inputs.items()},
    }


__all__ = ["_package_child_environment"]
