"""Filename-comparison semantics for the macOS installer payload.

The payload is staged on the runner's filesystem, so collision checks must
follow that volume's filename rules. APFS is case-insensitive and Unicode
normalization-insensitive by default, while other volumes may not be. This
module probes the filesystem with temporary entries and turns destination
paths into comparison keys that reflect what the volume treats as the same
file.

``prepare_payload`` calls :func:`probe_volume_semantics_in_scratch` once per run
when additional files are requested, and passes the result to
:func:`comparison_path` while validating built-in and additional payload
destinations.
"""

from __future__ import annotations

import dataclasses
import tempfile
import unicodedata
from pathlib import Path

from _utils import ActionError

__all__ = [
    "VolumeSemantics",
    "comparison_path",
    "probe_volume_semantics_in_scratch",
]


@dataclasses.dataclass(frozen=True)
class VolumeSemantics:
    """Filename comparison rules reported by a filesystem.

    Attributes
    ----------
    ignore_case : bool
        Whether names that differ only by case identify the same file.
    normalize_unicode : bool
        Whether canonically equivalent Unicode spellings identify the same
        file.
    fold_expansions : bool
        Whether case folding expands a character to several characters, as
        full Unicode case folding does for ``ß``. Filesystems that compare
        name code points individually report ``False``.
    """

    ignore_case: bool
    normalize_unicode: bool
    fold_expansions: bool = True


def probe_volume_semantics_in_scratch(directory: Path) -> VolumeSemantics:
    """Probe ``directory``'s filesystem for its filename comparison rules.

    The probe writes temporary entries inside an isolated
    ``TemporaryDirectory`` beneath ``directory`` and removes it before
    returning, leaving existing files untouched.

    Parameters
    ----------
    directory : pathlib.Path
        Existing directory on the filesystem to test.

    Returns
    -------
    VolumeSemantics
        The case, Unicode normalization and case-expansion rules observed on
        that filesystem.

    Raises
    ------
    ActionError
        If the probe cannot be created or removed.
    """
    try:
        with tempfile.TemporaryDirectory(
            dir=directory, prefix="MacosPackageProbe"
        ) as probe_text:
            probe_dir = Path(probe_text)
            case_probe = probe_dir / "MacosPackageCaseProbe"
            case_probe.write_text("", encoding="utf-8")
            composed = "MacosPackageCafé"
            normalization_probe = probe_dir / composed
            normalization_probe.write_text("", encoding="utf-8")
            expansion_probe = probe_dir / "MacosPackageStraße"
            expansion_probe.write_text("", encoding="utf-8")
            return VolumeSemantics(
                ignore_case=(probe_dir / case_probe.name.lower()).exists(),
                normalize_unicode=(
                    probe_dir / unicodedata.normalize("NFD", composed)
                ).exists(),
                fold_expansions=(probe_dir / "MacosPackageStrasse").exists(),
            )
    except OSError as exc:
        msg = f"Could not probe volume semantics in {directory}: {exc}"
        raise ActionError(msg) from exc


def _simple_fold(text: str) -> str:
    """Lower each character without expanding it to several characters."""
    folded: list[str] = []
    for character in text:
        lowered = character.lower()
        folded.append(lowered if len(lowered) == 1 else character)
    return "".join(folded)


def comparison_path(path: Path, semantics: VolumeSemantics) -> Path:
    """Return ``path`` normalized for destination collision checks.

    Canonical caseless matching normalizes to NFD before case folding and to
    NFC afterwards, so canonically equivalent spellings share a key when the
    volume reports both rules. When the volume compares code points
    individually, case folding preserves characters that full folding would
    expand, so distinct names such as ``Straße`` and ``Strasse`` keep separate
    keys.

    Parameters
    ----------
    path : pathlib.Path
        Absolute destination path.
    semantics : VolumeSemantics
        Filename comparison rules of the target filesystem.

    Returns
    -------
    pathlib.Path
        A comparison key; it is not a path to copy to.
    """
    text = str(path)
    if semantics.normalize_unicode:
        text = unicodedata.normalize("NFD", text)
    if semantics.ignore_case:
        text = text.casefold() if semantics.fold_expansions else _simple_fold(text)
    if semantics.normalize_unicode:
        text = unicodedata.normalize("NFC", text)
    return Path(text)
