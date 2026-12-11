"""Tests for the payload staging helper script."""

from __future__ import annotations

import dataclasses
import gzip
import importlib.util
import sys
import typing as typ
import unicodedata
from pathlib import Path

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully

if typ.TYPE_CHECKING:
    from collections import abc as cabc
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


@pytest.fixture(scope="module")
def volume_module() -> object:
    """Load the volume-semantics module once for property-based tests."""
    script = SCRIPTS_DIR / "_volume_semantics.py"
    spec = importlib.util.spec_from_file_location("property_volume_semantics", script)
    if spec is None or spec.loader is None:
        msg = "Failed to load _volume_semantics for property tests"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(SCRIPTS_DIR))
        patch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
    return module


def test_prepare_payload_stages_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    assert_permissions: cabc.Callable[[Path, int], None],
) -> None:
    """Stage binaries, manpages, and licences into the pkgroot."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = tmp_path / "dist" / "mytool"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"#!/bin/sh\n")

    manpage = tmp_path / "docs" / "mytool.10"
    manpage.parent.mkdir(parents=True, exist_ok=True)
    manpage.write_text("manpage", encoding="utf-8")

    license_file = tmp_path / "LICENSE"
    license_file.write_text("license text", encoding="utf-8")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        manpage=str(manpage),
        license_file=str(license_file),
    )

    work_dir = tmp_path / ".macos-package"
    root = work_dir / "pkgroot"
    binary_dest = root / "usr/local/bin/mytool"
    manpage_dest = root / "usr/local/share/man/man10/mytool.10.gz"
    license_dest = root / "usr/local/share/doc/mytool/LICENSE"

    assert binary_dest.read_bytes() == b"#!/bin/sh\n"
    assert_permissions(binary_dest, 0o755)

    with gzip.open(manpage_dest, "rt", encoding="utf-8") as handle:
        assert handle.read() == "manpage"
    assert_permissions(manpage_dest, 0o644)

    assert license_dest.read_text(encoding="utf-8") == "license text"
    assert_permissions(license_dest, 0o644)

    build_dir = work_dir / "build"
    resources_dir = work_dir / "Resources"
    assert build_dir.is_dir()
    assert resources_dir.is_dir()
    assert not (work_dir / "dist.xml").exists()


@pytest.mark.parametrize(
    "keyword", ["manpage", "license_file"], ids=["manpage", "licence"]
)
def test_prepare_payload_rejects_optional_file_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    keyword: str,
) -> None:
    """Reject directories supplied as the manpage or licence path."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "bin", "bin")
    directory = tmp_path / "docs" / keyword
    directory.mkdir(parents=True)

    with pytest.raises(module.ActionError):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            **{keyword: str(directory)},
        )


def test_man_section_handles_multi_digit_sections(
    load_module: cabc.Callable[[str], object],
) -> None:
    """Infer the correct man section even when it has multiple digits."""
    module = load_module("prepare_payload")
    assert module._man_section(Path("mytool.10")) == "10"
    assert module._man_section(Path("mytool")) == "1"


def test_normalize_prefix_rejects_escape(
    tmp_path: Path, load_module: cabc.Callable[[str], object]
) -> None:
    """Prevent the install prefix from escaping the pkgroot."""
    module = load_module("prepare_payload")
    root = tmp_path / "pkgroot"
    root.mkdir(parents=True, exist_ok=True)

    with pytest.raises(module.ActionError):
        module._normalize_prefix(root, "../../etc")


def _write_file(path: Path, content: str, *, mode: int | None = None) -> Path:
    """Write ``content`` to ``path`` and optionally set its mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return path


def test_prepare_payload_stages_additional_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    assert_permissions: cabc.Callable[[Path, int], None],
) -> None:
    """Install additional files at their destinations with their modes."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    license_file = _write_file(tmp_path / "LICENSE", "license text")
    bash_completion = _write_file(
        tmp_path / "completions" / "mytool.bash", "bash completion", mode=0o755
    )
    zsh_completion = _write_file(tmp_path / "completions" / "_mytool", "zsh completion")
    fish_completion = _write_file(
        tmp_path / "completions" / "mytool.fish", "fish completion"
    )
    notice = _write_file(tmp_path / "completions" / "NOTICE", "notice")
    sibling = _write_file(tmp_path / "completions" / "EXTRA", "extra doc")

    additional_files = "\n".join(
        [
            f"  {bash_completion} | share/bash-completion/completions/mytool  ",
            "",
            f"{zsh_completion}|share/zsh/site-functions/_mytool",
            f"{fish_completion}|   ",
            str(notice),
            f"{sibling}|share/doc/mytool/EXTRA",
        ]
    )

    module.main(
        name="mytool",
        install_prefix="/opt/mytool",
        binary=str(binary),
        license_file=str(license_file),
        additional_files=additional_files,
    )

    prefix = tmp_path / ".macos-package" / "pkgroot" / "opt" / "mytool"
    bash_dest = prefix / "share/bash-completion/completions/mytool"
    zsh_dest = prefix / "share/zsh/site-functions/_mytool"
    fish_dest = prefix / "mytool.fish"
    notice_dest = prefix / "NOTICE"
    sibling_dest = prefix / "share/doc/mytool/EXTRA"

    assert bash_dest.read_text(encoding="utf-8") == "bash completion"
    assert_permissions(bash_dest, 0o755)
    assert zsh_dest.read_text(encoding="utf-8") == "zsh completion"
    assert_permissions(zsh_dest, zsh_completion.stat().st_mode & 0o777)
    assert fish_dest.read_text(encoding="utf-8") == "fish completion"
    assert notice_dest.read_text(encoding="utf-8") == "notice"
    assert sibling_dest.read_text(encoding="utf-8") == "extra doc"

    assert (prefix / "bin" / "mytool").read_text(encoding="utf-8") == "binary"
    license_dest = prefix / "share/doc/mytool/LICENSE"
    assert license_dest.read_text(encoding="utf-8") == "license text"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_default_destination_keeps_supplied_filename(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Keep the supplied filename when a source-only mapping is a symlink."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    target = _write_file(tmp_path / "generated" / "bash-output", "bash")
    link = tmp_path / "completions" / "mytool.bash"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=str(link),
    )

    prefix = tmp_path / ".macos-package" / "pkgroot" / "usr/local"
    assert (prefix / "mytool.bash").read_text(encoding="utf-8") == "bash"
    assert not (prefix / "bash-output").exists()


def test_prepare_payload_rejects_case_alias_on_case_insensitive_volume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Reject a case-only alias of the binary on a case-insensitive volume."""
    module = load_module("prepare_payload")
    volumes = load_module("_volume_semantics")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        module,
        "probe_volume_semantics_in_scratch",
        lambda _directory: volumes.VolumeSemantics(
            ignore_case=True, normalize_unicode=False
        ),
    )

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    extra = _write_file(tmp_path / "completions" / "notice", "notice")

    with pytest.raises(module.ActionError, match="collides with the binary"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{extra}|bin/MYTOOL",
        )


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
    tmp_path: Path, load_module: cabc.Callable[[str], object]
) -> None:
    """Leave same-named workspace files untouched while probing."""
    volumes = load_module("_volume_semantics")
    existing = _write_file(tmp_path / "MacosPackageCafé", "keep me")

    volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert existing.read_text(encoding="utf-8") == "keep me"


def _same_file(first: Path, second: Path) -> bool:
    """Return whether ``second`` resolves to ``first`` on this filesystem."""
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def test_probe_volume_semantics_matches_filesystem_capabilities(
    tmp_path: Path, load_module: cabc.Callable[[str], object]
) -> None:
    """Match independently observed case and normalization capabilities."""
    volumes = load_module("_volume_semantics")
    case_probe = _write_file(tmp_path / "MacosPackageCaseProbe", "")
    composed = "MacosPackageCafé"
    normalization_probe = _write_file(tmp_path / composed, "")
    try:
        expected_case = _same_file(case_probe, tmp_path / case_probe.name.lower())
        expected_normalization = _same_file(
            normalization_probe,
            tmp_path / unicodedata.normalize("NFD", composed),
        )
    finally:
        case_probe.unlink()
        normalization_probe.unlink()

    semantics = volumes.probe_volume_semantics_in_scratch(tmp_path)

    assert semantics.ignore_case is expected_case
    assert semantics.normalize_unicode is expected_normalization


def _reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create the source named by one reset-source case."""
    if kind == "staging-directory":
        source = _write_file(
            tmp_path / ".macos-package" / "build" / "completion.bash", "completion"
        )
        return source, "completion"
    if kind == "dist-xml":
        source = _write_file(tmp_path / ".macos-package" / "dist.xml", "distribution")
        return source, "distribution"

    target = _write_file(tmp_path / "completions" / "mytool.bash", "completion")
    build = tmp_path / ".macos-package" / "build"
    build.mkdir(parents=True)
    link = build / "mytool.bash"
    link.symlink_to(target)
    if kind == "staging-alias":
        alias = tmp_path / "build-alias"
        alias.symlink_to(build)
        return alias / "mytool.bash", "completion"
    if kind == "staging-chain":
        chain_source = tmp_path / "mytool.bash"
        chain_source.symlink_to(link)
        return chain_source, "completion"
    return link, "completion"


@pytest.mark.parametrize(
    "kind",
    [
        "staging-directory",
        "dist-xml",
        "staging-symlink",
        "staging-alias",
        "staging-chain",
    ],
)
def test_prepare_payload_rejects_reset_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    kind: str,
) -> None:
    """Reject sources the staging reset would delete before it runs."""
    if kind.startswith("staging-") and sys.platform == "win32":
        pytest.skip("symlinks need extra privileges")
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)
    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    source, expected = _reset_source(tmp_path, kind)

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    if kind in {"staging-symlink", "staging-alias", "staging-chain"}:
        assert source.is_symlink()
    assert source.read_text(encoding="utf-8") == expected


def test_prepare_payload_skips_volume_probe_without_additional_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Do not probe the volume when no additional files are requested."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    def _unexpected_probe(_directory: Path) -> object:
        """Fail the test if the volume probe runs."""
        pytest.fail("volume probe ran without additional files")

    monkeypatch.setattr(module, "probe_volume_semantics_in_scratch", _unexpected_probe)
    binary = _write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(name="mytool", install_prefix="/usr/local", binary=str(binary))

    staged = tmp_path / ".macos-package" / "pkgroot" / "usr/local/bin/mytool"
    assert staged.read_text(encoding="utf-8") == "binary"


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


@dataclasses.dataclass(frozen=True)
class _UnsafeDestinationCase:
    """One unsafe destination and the error it must produce."""

    destination: str
    message: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _UnsafeDestinationCase("{absolute}", "must be relative"), id="absolute"
        ),
        pytest.param(
            _UnsafeDestinationCase("../../etc/mytool", "escapes the install prefix"),
            id="parent-traversal",
        ),
        pytest.param(
            _UnsafeDestinationCase("share/completions/", "must include a filename"),
            id="trailing-slash",
        ),
        pytest.param(
            _UnsafeDestinationCase("share/completions/.", "must include a filename"),
            id="terminal-dot",
        ),
        pytest.param(
            _UnsafeDestinationCase("share/..", "must include a filename"),
            id="terminal-dotdot",
        ),
        pytest.param(_UnsafeDestinationCase(".", "must include a filename"), id="dot"),
    ],
)
def test_prepare_payload_rejects_unsafe_additional_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    case: _UnsafeDestinationCase,
) -> None:
    """Reject destinations outside the prefix or without a filename."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    completion = _write_file(tmp_path / "completions" / "mytool.bash", "bash")
    unsafe = case.destination.format(absolute=tmp_path / "outside")

    with pytest.raises(module.ActionError, match=case.message):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{completion}|{unsafe}",
        )


@pytest.mark.parametrize("kind", ["missing", "directory"])
def test_prepare_payload_rejects_invalid_additional_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    kind: str,
) -> None:
    """Reject additional sources that are missing or not regular files."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    if kind == "missing":
        source = tmp_path / "completions" / "missing"
    else:
        source = tmp_path / "completions"
        source.mkdir(parents=True)

    with pytest.raises(module.ActionError, match="Additional file source"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{source}|share/completions/mytool",
        )


def test_prepare_payload_rejects_duplicate_additional_destinations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Reject two mappings that resolve to the same destination."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    first = _write_file(tmp_path / "completions" / "first", "first")
    second = _write_file(tmp_path / "completions" / "second", "second")
    additional_files = (
        f"{first}|share/completions/mytool\n{second}|share/completions/./mytool"
    )

    with pytest.raises(module.ActionError, match="Duplicate additional file"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=additional_files,
        )


@dataclasses.dataclass(frozen=True)
class _CollisionCase:
    """One additional-files mapping and its expected collision error."""

    additional: str
    with_manpage: bool
    with_license: bool
    message: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _CollisionCase(
                additional="{extra}|bin/mytool",
                with_manpage=False,
                with_license=False,
                message="collides with the binary",
            ),
            id="binary",
        ),
        pytest.param(
            _CollisionCase(
                additional="{extra}|bin",
                with_manpage=False,
                with_license=False,
                message="collides with the binary",
            ),
            id="binary-parent",
        ),
        pytest.param(
            _CollisionCase(
                additional="{extra}|bin/mytool/nested",
                with_manpage=False,
                with_license=False,
                message="collides with the binary",
            ),
            id="binary-child",
        ),
        pytest.param(
            _CollisionCase(
                additional="{extra}|share/man/man1/mytool.1.gz",
                with_manpage=True,
                with_license=False,
                message="collides with the manpage",
            ),
            id="manpage",
        ),
        pytest.param(
            _CollisionCase(
                additional="{extra}|share/doc/mytool/LICENSE",
                with_manpage=False,
                with_license=True,
                message="collides with the licence",
            ),
            id="licence",
        ),
        pytest.param(
            _CollisionCase(
                additional=(
                    "{first}|share/completions\n{second}|share/completions/mytool"
                ),
                with_manpage=False,
                with_license=False,
                message="another additional file",
            ),
            id="extras-parent",
        ),
    ],
)
def test_prepare_payload_rejects_additional_collisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    case: _CollisionCase,
) -> None:
    """Reject destinations that collide with staged files or other extras."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    extra = _write_file(tmp_path / "completions" / "extra", "extra")
    first = _write_file(tmp_path / "completions" / "first", "first")
    second = _write_file(tmp_path / "completions" / "second", "second")
    manpage = (
        _write_file(tmp_path / "docs" / "mytool.1", "manpage")
        if case.with_manpage
        else None
    )
    license_file = tmp_path / "LICENSE" if case.with_license else None
    if license_file is not None:
        _write_file(license_file, "license text")

    with pytest.raises(module.ActionError, match=case.message):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            manpage=str(manpage) if manpage is not None else None,
            license_file=str(license_file) if license_file is not None else None,
            additional_files=case.additional.format(
                extra=extra, first=first, second=second
            ),
        )


def test_prepare_payload_reads_additional_files_from_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
) -> None:
    """Read the additional-files input from the Cyclopts environment."""
    module = load_module("prepare_payload")
    monkeypatch.chdir(tmp_path)

    binary = _write_file(tmp_path / "dist" / "mytool", "binary")
    bash_completion = _write_file(tmp_path / "completions" / "mytool.bash", "bash")
    zsh_completion = _write_file(tmp_path / "completions" / "_mytool", "zsh")
    monkeypatch.setenv("INPUT_NAME", "mytool")
    monkeypatch.setenv("INPUT_INSTALL_PREFIX", "/usr/local")
    monkeypatch.setenv("INPUT_BINARY", str(binary))
    monkeypatch.setenv(
        "INPUT_ADDITIONAL_FILES",
        "\n".join(
            [
                f"{bash_completion}|share/bash-completion/completions/mytool",
                "",
                f"{zsh_completion}|share/zsh/site-functions/_mytool",
            ]
        ),
    )

    _invoke_cyclopts_successfully(module.run_app, module.app)

    root = tmp_path / ".macos-package" / "pkgroot"
    bash_dest = root / "usr/local/share/bash-completion/completions/mytool"
    zsh_dest = root / "usr/local/share/zsh/site-functions/_mytool"
    assert bash_dest.read_text(encoding="utf-8") == "bash"
    assert zsh_dest.read_text(encoding="utf-8") == "zsh"


def test_action_manifest_wires_additional_files() -> None:
    """Expose additional-files and pass it to payload preparation."""
    action_path = Path(__file__).resolve().parents[1] / "action.yml"
    manifest = yaml.safe_load(action_path.read_text(encoding="utf-8"))

    assert manifest["inputs"]["additional-files"]["required"] is False
    step = next(
        item
        for item in manifest["runs"]["steps"]
        if item.get("name") == "Prepare payload root"
    )
    assert step["env"]["INPUT_ADDITIONAL_FILES"] == (
        "${{ inputs['additional-files'] }}"
    )
