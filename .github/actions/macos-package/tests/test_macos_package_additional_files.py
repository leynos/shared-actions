"""Tests for the additional-files input of the payload staging script."""

from __future__ import annotations

import dataclasses
import sys
import typing as typ

import pytest

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully

if typ.TYPE_CHECKING:
    from collections import abc as cabc
    from pathlib import Path
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)


def test_prepare_payload_stages_additional_files(
    payload_env: object,
    assert_permissions: cabc.Callable[[Path, int], None],
) -> None:
    """Install additional files at their destinations with their modes."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    write_file = payload_env.write_file

    binary = write_file(tmp_path / "dist" / "mytool", "binary")
    license_file = write_file(tmp_path / "LICENSE", "license text")
    bash_completion = write_file(
        tmp_path / "completions" / "mytool.bash", "bash completion", mode=0o755
    )
    zsh_completion = write_file(tmp_path / "completions" / "_mytool", "zsh completion")
    fish_completion = write_file(
        tmp_path / "completions" / "mytool.fish", "fish completion"
    )
    notice = write_file(tmp_path / "completions" / "NOTICE", "notice")
    sibling = write_file(tmp_path / "completions" / "EXTRA", "extra doc")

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

    assert bash_dest.read_text(encoding="utf-8") == "bash completion", (
        f"expected the bash completion at {bash_dest}"
    )
    assert_permissions(bash_dest, 0o755)
    assert zsh_dest.read_text(encoding="utf-8") == "zsh completion", (
        f"expected the zsh completion at {zsh_dest}"
    )
    assert_permissions(zsh_dest, zsh_completion.stat().st_mode & 0o777)
    assert fish_dest.read_text(encoding="utf-8") == "fish completion", (
        f"expected the source-only mapping at {fish_dest}"
    )
    assert notice_dest.read_text(encoding="utf-8") == "notice", (
        f"expected the plain mapping at {notice_dest}"
    )
    assert sibling_dest.read_text(encoding="utf-8") == "extra doc", (
        f"expected the sibling extra at {sibling_dest}"
    )

    binary_dest = prefix / "bin" / "mytool"
    assert binary_dest.read_text(encoding="utf-8") == "binary", (
        f"expected the binary at {binary_dest}"
    )
    license_dest = prefix / "share/doc/mytool/LICENSE"
    assert license_dest.read_text(encoding="utf-8") == "license text", (
        f"expected the licence at {license_dest}"
    )


def test_prepare_payload_refuses_to_overwrite_existing_destination(
    payload_env: object,
) -> None:
    """Refuse to stage an extra onto a payload entry that already exists."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    source = payload_env.write_file(tmp_path / "completions" / "mytool.bash", "new")
    destination = payload_env.write_file(
        tmp_path / "pkgroot" / "usr/local" / "mytool.bash", "existing"
    )

    extra = module._AdditionalFile(source=source, destination=destination)

    with pytest.raises(module.ActionError, match="already exists"):
        module._stage_additional_file(extra)

    assert destination.read_text(encoding="utf-8") == "existing", (
        f"the existing destination {destination} should be untouched"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_default_destination_keeps_supplied_filename(
    payload_env: object,
) -> None:
    """Keep the supplied filename when a source-only mapping is a symlink."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    write_file = payload_env.write_file

    binary = write_file(tmp_path / "dist" / "mytool", "binary")
    target = write_file(tmp_path / "generated" / "bash-output", "bash")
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
    default_dest = prefix / "mytool.bash"
    assert default_dest.read_text(encoding="utf-8") == "bash", (
        f"the supplied filename should be used at {default_dest}"
    )
    resolved_dest = prefix / "bash-output"
    assert not resolved_dest.exists(), (
        f"the resolved target basename must not be used: {resolved_dest}"
    )


def test_prepare_payload_rejects_case_alias_on_case_insensitive_volume(
    payload_env: object,
) -> None:
    """Reject a case-only alias of the binary on a case-insensitive volume."""
    module = payload_env.module
    volumes = payload_env.load_module("_volume_semantics")
    tmp_path = payload_env.tmp_path
    write_file = payload_env.write_file
    payload_env.monkeypatch.setattr(
        module,
        "probe_volume_semantics_in_scratch",
        lambda _directory: volumes.VolumeSemantics(
            ignore_case=True, normalize_unicode=False
        ),
    )

    binary = write_file(tmp_path / "dist" / "mytool", "binary")
    extra = write_file(tmp_path / "completions" / "notice", "notice")

    with pytest.raises(module.ActionError, match="collides with the binary"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{extra}|bin/MYTOOL",
        )


def test_prepare_payload_skips_volume_probe_without_additional_files(
    payload_env: object,
) -> None:
    """Do not probe the volume when no additional files are requested."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path

    def _unexpected_probe(_directory: Path) -> object:
        """Fail the test if the volume probe runs."""
        pytest.fail("volume probe ran without additional files")

    payload_env.monkeypatch.setattr(
        module, "probe_volume_semantics_in_scratch", _unexpected_probe
    )
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(name="mytool", install_prefix="/usr/local", binary=str(binary))

    staged = tmp_path / ".macos-package" / "pkgroot" / "usr/local/bin/mytool"
    assert staged.read_text(encoding="utf-8") == "binary", (
        f"expected the binary at {staged}"
    )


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
    payload_env: object, case: _UnsafeDestinationCase
) -> None:
    """Reject destinations outside the prefix or without a filename."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    completion = payload_env.write_file(
        tmp_path / "completions" / "mytool.bash", "bash"
    )
    unsafe = case.destination.format(absolute=tmp_path / "outside")

    with pytest.raises(module.ActionError, match=case.message):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{completion}|{unsafe}",
        )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
@pytest.mark.parametrize(
    "kind", ["prefix", "nested"], ids=["stale-prefix", "stale-nested"]
)
def test_prepare_payload_ignores_stale_pkgroot_symlinks(
    payload_env: object,
    kind: str,
) -> None:
    """Stage under the requested path, not a stale pkgroot symlink."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    pkgroot = tmp_path / ".macos-package" / "pkgroot"
    if kind == "prefix":
        prefix_dir = pkgroot / "usr/local"
        prefix_dir.mkdir(parents=True)
        alt = prefix_dir / "alt"
        alt.mkdir()
        (prefix_dir / "share").symlink_to(alt, target_is_directory=True)
        stale_target = alt / "completions" / "mytool"
    else:
        external = tmp_path / "external"
        external.mkdir()
        nested_parent = pkgroot / "usr/local" / "share"
        nested_parent.mkdir(parents=True)
        (nested_parent / "completions").symlink_to(external, target_is_directory=True)
        stale_target = external / "mytool"
    completion = payload_env.write_file(tmp_path / "completions" / "mytool", "bash")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{completion}|share/completions/mytool",
    )

    staged = pkgroot / "usr/local/share/completions/mytool"
    assert staged.read_text(encoding="utf-8") == "bash", (
        f"the completion should be staged at {staged}"
    )
    assert not stale_target.exists(), (
        f"the stale symlink target {stale_target} must not receive payload files"
    )


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("missing", "Additional file source not found"),
        ("directory", "Additional file source is a directory"),
    ],
)
def test_prepare_payload_rejects_invalid_additional_source(
    payload_env: object, kind: str, message: str
) -> None:
    """Reject missing or non-regular sources with their own message."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    if kind == "missing":
        source = tmp_path / "completions" / "missing"
    else:
        source = tmp_path / "completions"
        source.mkdir(parents=True)

    with pytest.raises(module.ActionError, match=f"^{message}"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=f"{source}|share/completions/mytool",
        )


def test_additional_source_wraps_unresolvable_error(payload_env: object) -> None:
    """Report an unresolvable source as an action error."""
    module = payload_env.module

    def _raise(_path: Path, _description: str) -> Path:
        """Raise the error an unresolvable link chain produces."""
        msg = "symlink loop"
        raise RuntimeError(msg)

    payload_env.monkeypatch.setattr(module, "ensure_regular_file", _raise)

    with pytest.raises(module.ActionError, match="source could not be resolved"):
        module._additional_source("loop")


def test_prepare_payload_rejects_duplicate_additional_destinations(
    payload_env: object,
) -> None:
    """Reject two mappings that resolve to the same destination."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    first = payload_env.write_file(tmp_path / "completions" / "first", "first")
    second = payload_env.write_file(tmp_path / "completions" / "second", "second")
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
    payload_env: object, case: _CollisionCase
) -> None:
    """Reject destinations that collide with staged files or other extras."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    write_file = payload_env.write_file

    binary = write_file(tmp_path / "dist" / "mytool", "binary")
    extra = write_file(tmp_path / "completions" / "extra", "extra")
    first = write_file(tmp_path / "completions" / "first", "first")
    second = write_file(tmp_path / "completions" / "second", "second")
    manpage = (
        write_file(tmp_path / "docs" / "mytool.1", "manpage")
        if case.with_manpage
        else None
    )
    license_file = tmp_path / "LICENSE" if case.with_license else None
    if license_file is not None:
        write_file(license_file, "license text")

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
    payload_env: object,
) -> None:
    """Read the additional-files input from the Cyclopts environment."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    write_file = payload_env.write_file

    binary = write_file(tmp_path / "dist" / "mytool", "binary")
    bash_completion = write_file(tmp_path / "completions" / "mytool.bash", "bash")
    zsh_completion = write_file(tmp_path / "completions" / "_mytool", "zsh")
    payload_env.monkeypatch.setenv("INPUT_NAME", "mytool")
    payload_env.monkeypatch.setenv("INPUT_INSTALL_PREFIX", "/usr/local")
    payload_env.monkeypatch.setenv("INPUT_BINARY", str(binary))
    payload_env.monkeypatch.setenv(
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
    assert bash_dest.read_text(encoding="utf-8") == "bash", (
        f"expected the env-supplied bash completion at {bash_dest}"
    )
    assert zsh_dest.read_text(encoding="utf-8") == "zsh", (
        f"expected the env-supplied zsh completion at {zsh_dest}"
    )
