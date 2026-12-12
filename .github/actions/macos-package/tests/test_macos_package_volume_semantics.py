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


class _EquatingInspection:
    """Inspection stub that reports every destination pair as equivalent."""

    def probe_paths_equivalent(
        self, first: Path, second: Path, *, prefix: Path
    ) -> bool:
        """Return whether the pair is equivalent; always true here."""
        return True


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
    inspection = _EquatingInspection()
    permissive_context = module._ConflictContext(
        semantics=permissive, prefix=prefix, inspection=inspection
    )
    enforcing_context = module._ConflictContext(
        semantics=enforcing, prefix=prefix, inspection=inspection
    )

    permissive = module._confirm_conflicts(
        extras, reserved, permissive_context, inspection
    )
    module._validate_additional_conflicts(extras, reserved, permissive)

    enforcing = module._confirm_conflicts(
        extras, reserved, enforcing_context, inspection
    )
    with pytest.raises(module.ActionError, match=case.error):
        module._validate_additional_conflicts(extras, reserved, enforcing)


@pytest.mark.parametrize(
    ("equivalent", "rejected"),
    [
        pytest.param(True, True, id="same-ancestor"),
        pytest.param(False, False, id="distinct-ancestor"),
    ],
)
def test_validate_additional_conflicts_confirms_nested_ancestors(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    equivalent: bool,  # noqa: FBT001 - parametrized flag.
    rejected: bool,  # noqa: FBT001 - parametrized flag.
) -> None:
    """Reject a nested pair only when the volume equates the ancestor."""
    module = load_module("prepare_payload")
    volumes = load_module("_volume_semantics")
    prefix = tmp_path / "pkgroot"

    class _NestedInspection:
        """Inspection stub reporting one ancestor-equivalence answer."""

        def probe_paths_equivalent(
            self, first: Path, second: Path, *, prefix: Path
        ) -> bool:
            """Return the parametrized ancestor-equivalence answer."""
            return equivalent

    extras = [
        module._AdditionalFile(
            source=tmp_path / "first",
            destination=prefix / "share" / "Foo",
        ),
        module._AdditionalFile(
            source=tmp_path / "second",
            destination=prefix / "share" / "foo" / "file",
        ),
    ]
    semantics = volumes.VolumeSemantics(ignore_case=True, normalize_unicode=True)
    context = module._ConflictContext(
        semantics=semantics,
        prefix=prefix,
        inspection=_NestedInspection(),
    )

    decisions = module._confirm_conflicts(extras, {}, context, context.inspection)
    if rejected:
        with pytest.raises(module.ActionError, match="conflicts with another"):
            module._validate_additional_conflicts(extras, {}, decisions)
    else:
        module._validate_additional_conflicts(extras, {}, decisions)


def test_probe_paths_equivalent_confirms_entries(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Confirm a duplicate only when the volume equates the destinations."""
    inspection_module = load_module("_filesystem_inspection")
    inspection = inspection_module.ScratchProber(
        scratch=tmp_path, inspector=inspection_module.VolumeInspector()
    )
    prefix = tmp_path / "pkgroot"
    first = prefix / "share" / "first"
    second = prefix / "share" / "second"

    assert inspection.probe_paths_equivalent(first, first, prefix=prefix), (
        "a destination should be equivalent to itself"
    )
    assert not inspection.probe_paths_equivalent(first, second, prefix=prefix), (
        "distinct destinations should not be equivalent on this volume"
    )


def test_volume_semantics_probe_leaves_no_probe_file(
    tmp_path: Path, load_module: cabc.Callable[[str], object]
) -> None:
    """Leave no probe file behind after detecting volume semantics."""
    volumes = load_module("_volume_semantics")

    volumes.probe_volume_semantics_in_scratch(tmp_path)

    leftovers = sorted(tmp_path.iterdir())
    assert not leftovers, f"the probe left entries behind: {leftovers}"


def test_volume_semantics_probe_keeps_existing_files(
    tmp_path: Path,
    load_module: cabc.Callable[[str], object],
    write_file: cabc.Callable[..., Path],
) -> None:
    """Leave same-named workspace files untouched while probing."""
    volumes = load_module("_volume_semantics")
    existing = write_file(tmp_path / "MacosPackageCafé", "keep me")

    volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert existing.read_text(encoding="utf-8") == "keep me", (
        f"the probe changed the existing file {existing}"
    )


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

    assert semantics.ignore_case is expected_case, (
        "the probed case rule disagrees with the independent observation"
    )
    assert semantics.normalize_unicode is expected_normalization, (
        "the probed normalization rule disagrees with the independent observation"
    )
    assert semantics.fold_expansions is expected_expansion, (
        "the probed expansion rule disagrees with the independent observation"
    )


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

    relationship = "match" if same_key else "differ"
    assert (first == second) is same_key, (
        f"comparison paths for Straße and Strasse should {relationship}: "
        f"{first} vs {second}"
    )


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
        key = module.comparison_path(Path(variant), semantics)
        assert key == canonical, (
            f"{variant!r} should compare equal to {text!r}: {key} vs {canonical}"
        )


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

    first_key = module.comparison_path(Path(f"share/{first}"), semantics)
    second_key = module.comparison_path(Path(f"share/{second}"), semantics)
    assert first_key == second_key, (
        f"canonical equivalents {first!r} and {second!r} should share a key: "
        f"{first_key} vs {second_key}"
    )
