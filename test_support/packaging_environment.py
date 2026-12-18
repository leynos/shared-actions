"""Environment precedence for child processes in packaging test consumers."""

from __future__ import annotations

import dataclasses as dc
import typing as typ
from types import MappingProxyType

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from test_support.packaging_records import BuildArtefacts, PackagingRequest


@dc.dataclass(frozen=True, slots=True)
class PackagingEnvironment:
    """Captured process controls and executable lookup for package execution.

    Parameters
    ----------
    process_environment : Mapping[str, str]
        Process controls copied into an immutable snapshot.
    find_executable : Callable[[str], str or None]
        Resolve nFPM from the composition root's captured PATH.
    """

    process_environment: cabc.Mapping[str, str]
    find_executable: cabc.Callable[[str], str | None]

    def __post_init__(self) -> None:
        """Freeze a copy so callers cannot change the captured process controls."""
        object.__setattr__(
            self,
            "process_environment",
            MappingProxyType(dict(self.process_environment)),
        )


def _package_input_variables(
    target_root: Path, build: BuildArtefacts, request: PackagingRequest
) -> dict[str, str]:
    """Describe the package child inputs from frozen metadata and build outputs."""
    config = request.config
    return {
        "INPUT_PACKAGE_NAME": config.name,
        "INPUT_BIN_NAME": config.bin_name,
        "INPUT_TARGET": build.target,
        "INPUT_VERSION": config.version,
        "INPUT_RELEASE": config.release,
        "INPUT_FORMATS": "\n".join(request.formats),
        "INPUT_MAN_PATHS": build.man_page.as_posix(),
        "INPUT_MAN_SECTION": "1",
        "INPUT_BINARY_DIR": str(target_root),
        "INPUT_OUTDIR": "dist",
        "INPUT_CONFIG_PATH": "dist/nfpm.yaml",
    }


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


__all__ = [
    "PackagingEnvironment",
    "_package_child_environment",
    "_package_input_variables",
]
