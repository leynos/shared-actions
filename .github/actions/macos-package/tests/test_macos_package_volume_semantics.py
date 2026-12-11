"""Tests for the payload volume's filename-comparison semantics."""

from __future__ import annotations

import dataclasses
import sys
import typing as typ
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from collections import abc as cabc
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)


@dataclasses.dataclass(frozen=True)
class _VolumeCollisionCase:
    """Destinations that a volume may treat as aliases."""

    destinations: tuple[str, ...]
    reserved: tuple[str, ...]
    ignore_case: bool
    normalize_unicode: bool
    error: str
    case_sensitive_only: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _VolumeCollisionCase(
                destinations=("share/Foo", "share/foo"),
                reserved=(),
                ignore_case=True,
                normalize_unicode=False,
                error="Duplicate additional file",
                case_sensitive_only=True,
            ),
            id="case-alias",
        ),
        pytest.param(
            _VolumeCollisionCase(
                destinations=("bin/MYTOOL",),
                reserved=("bin/mytool",),
                ignore_case=True,
                normalize_unicode=False,
                error="collides with the binary",
                case_sensitive_only=True,
            ),
            id="reserved-case-alias",
        ),
        pytest.param(
            _VolumeCollisionCase(
                destinations=("share/caf\u00e9", "share/cafe\u0301"),
                reserved=(),
                ignore_case=False,
                normalize_unicode=True,
                error="Duplicate additional file",
                case_sensitive_only=False,
            ),
            id="unicode-alias",
        ),
    ],
)
def test_validate_additional_conflicts_honours_volume_semantics(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    case: _VolumeCollisionCase,
) -> None:
    """Compare aliases only when the volume treats them as the same file."""
    if case.case_sensitive_only and sys.platform == "win32":
        pytest.skip("WindowsPath compares case-insensitively")
    module = load_module("prepare_payload")
    volumes = load_module("_volume_semantics")
    prefix = tmp_path / "pkgroot"
    extras = [
        module._AdditionalFile(
            source=tmp_path / f"source-{index}",
            destination=prefix / destination,
        )
        for index, destination in enumerate(case.destinations)
    ]
    reserved = {prefix / path: "binary" for path in case.reserved}
    permissive = volumes.VolumeSemantics(ignore_case=False, normalize_unicode=False)
    enforcing = volumes.VolumeSemantics(
        ignore_case=case.ignore_case, normalize_unicode=case.normalize_unicode
    )

    module._validate_additional_conflicts(extras, reserved, semantics=permissive)

    with pytest.raises(module.ActionError, match=case.error):
        module._validate_additional_conflicts(extras, reserved, semantics=enforcing)


def test_volume_semantics_probe_leaves_no_probe_file(
    tmp_path: Path, load_module: cabc.Callable[[str], object]
) -> None:
    """Leave no probe file behind after detecting volume semantics."""
    volumes = load_module("_volume_semantics")

    volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert not any(tmp_path.iterdir())


def test_volume_semantics_probe_keeps_existing_files(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    write_file: cabc.Callable[..., Path],
) -> None:
    """Leave same-named workspace files untouched while probing."""
    volumes = load_module("_volume_semantics")
    existing = write_file(tmp_path / "MacosPackageCafé", "keep me")

    volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert existing.read_text(encoding="utf-8") == "keep me"


def _same_file(first: Path, second: Path) -> bool:
    """Return whether ``second`` resolves to ``first`` on this filesystem."""
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def test_probe_volume_semantics_matches_filesystem_capabilities(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    write_file: cabc.Callable[..., Path],
) -> None:
    """Match observed case, normalization and expansion capabilities."""
    volumes = load_module("_volume_semantics")
    case_probe = write_file(tmp_path / "MacosPackageCaseProbe", "")
    composed = "MacosPackageCafé"
    normalization_probe = write_file(tmp_path / composed, "")
    expansion_probe = write_file(tmp_path / "MacosPackageStraße", "")
    try:
        expected_case = _same_file(case_probe, tmp_path / case_probe.name.lower())
        expected_normalization = _same_file(
            normalization_probe,
            tmp_path / unicodedata.normalize("NFD", composed),
        )
        expected_expansion = _same_file(
            expansion_probe, tmp_path / "MacosPackageStrasse"
        )
    finally:
        case_probe.unlink()
        normalization_probe.unlink()
        expansion_probe.unlink()

    semantics = volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert semantics.ignore_case is expected_case
    assert semantics.normalize_unicode is expected_normalization
    assert semantics.fold_expansions is expected_expansion


@pytest.mark.parametrize(
    ("fold_expansions", "same_key"),
    [(True, True), (False, False)],
    ids=["full-folding", "simple-folding"],
)
def test_comparison_path_handles_case_expansions(
    volume_module: object,
    fold_expansions: bool,  # noqa: FBT001 - boolean literals clarify cases.
    same_key: bool,  # noqa: FBT001 - boolean literals clarify cases.
) -> None:
    """Merge or keep expansion pairs according to the probed rule."""
    module = volume_module
    semantics = module.VolumeSemantics(
        ignore_case=True,
        normalize_unicode=False,
        fold_expansions=fold_expansions,
    )

    first = module.comparison_path(Path("share/Straße"), semantics)
    second = module.comparison_path(Path("share/Strasse"), semantics)

    assert (first == second) is same_key


@pytest.mark.parametrize(
    ("ignore_case", "normalize_unicode"),
    [
        pytest.param(False, True, id="unicode"),
        pytest.param(True, False, id="case"),
        pytest.param(True, True, id="combined"),
    ],
)
@given(text=st.text(min_size=1))
def test_comparison_path_matches_equivalent_names(
    text: str,
    *,
    ignore_case: bool,
    normalize_unicode: bool,
    volume_module: object,
) -> None:
    """Equivalent names share a comparison key under volume semantics."""
    module = volume_module
    semantics = module.VolumeSemantics(
        ignore_case=ignore_case, normalize_unicode=normalize_unicode
    )
    canonical = module.comparison_path(Path(text), semantics)
    variants = [text]
    if normalize_unicode:
        variants.extend(unicodedata.normalize(form, text) for form in ("NFC", "NFD"))
    if ignore_case:
        variants.append(text.lower())

    for variant in variants:
        assert module.comparison_path(Path(variant), semantics) == canonical


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param("\u1fb4", "\u03b1\u0345\u0301", id="ypogegrammeni"),
        pytest.param("\u0390", "\u03aa\u0301", id="iota-dialytika"),
    ],
)
def test_comparison_path_normalizes_around_folding(
    first: str,
    second: str,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Canonical equivalents share a key across case folding."""
    module = load_module("_volume_semantics")
    semantics = module.VolumeSemantics(ignore_case=True, normalize_unicode=True)

    assert module.comparison_path(
        Path(f"share/{first}"), semantics
    ) == module.comparison_path(Path(f"share/{second}"), semantics)
