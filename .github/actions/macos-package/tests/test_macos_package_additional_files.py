"""Tests for the additional-files input of the payload staging script."""

from __future__ import annotations

import dataclasses
import os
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

    assert destination.read_text(encoding="utf-8") == "existing"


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
    assert (prefix / "mytool.bash").read_text(encoding="utf-8") == "bash"
    assert not (prefix / "bash-output").exists()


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


def _plain_reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create a plain file that the staging reset removes."""
    if kind == "staging-directory":
        source = tmp_path / ".macos-package" / "build" / "completion.bash"
        content = "completion"
    else:
        source = tmp_path / ".macos-package" / "dist.xml"
        content = "distribution"
    source.parent.mkdir(parents=True)
    source.write_text(content, encoding="utf-8")
    return source, content


def _symlink_reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create a symlinked source that the staging reset would break."""
    target = tmp_path / "completions" / "mytool.bash"
    target.parent.mkdir(parents=True)
    target.write_text("completion", encoding="utf-8")
    build = tmp_path / ".macos-package" / "build"
    build.mkdir(parents=True)
    link = build / "mytool.bash"
    link.symlink_to(target)
    if kind == "staging-symlink":
        return link, "completion"

    alias = tmp_path / "build-alias"
    alias.symlink_to(build)
    if kind == "staging-alias":
        return alias / "mytool.bash", "completion"
    if kind == "staging-chain":
        chain_source = tmp_path / "mytool.bash"
        chain_source.symlink_to(link)
        return chain_source, "completion"
    if kind == "staging-chain-alias":
        chain_source = tmp_path / "chained.bash"
        chain_source.symlink_to(alias / "mytool.bash")
        return chain_source, "completion"

    links = tmp_path / "links"
    links.mkdir()
    if kind == "staging-relative":
        source = links / "relative.bash"
        source.symlink_to("../.macos-package/build/mytool.bash")
        return source, "completion"
    if kind == "staging-relative-chain":
        second = links / "second.bash"
        second.symlink_to("../.macos-package/build/mytool.bash")
        source = links / "first.bash"
        source.symlink_to("second.bash")
        return source, "completion"
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.write_text("distribution", encoding="utf-8")
    source = links / "dist.bash"
    source.symlink_to("../.macos-package/dist.xml")
    return source, "distribution"


def _reset_source(tmp_path: Path, kind: str) -> tuple[Path, str]:
    """Create the source named by one reset-source case."""
    if kind in {"staging-directory", "dist-xml"}:
        return _plain_reset_source(tmp_path, kind)
    return _symlink_reset_source(tmp_path, kind)


@pytest.mark.parametrize(
    "kind",
    [
        "staging-directory",
        "dist-xml",
        "staging-symlink",
        "staging-alias",
        "staging-chain",
        "staging-chain-alias",
        "staging-relative",
        "staging-relative-chain",
        "staging-relative-dist-xml",
    ],
)
def test_prepare_payload_rejects_reset_sources(payload_env: object, kind: str) -> None:
    """Reject sources the staging reset would delete before it runs."""
    if kind.startswith("staging-") and sys.platform == "win32":
        pytest.skip("symlinks need extra privileges")
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")
    source, expected = _reset_source(tmp_path, kind)

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    if kind in {
        "staging-symlink",
        "staging-alias",
        "staging-chain",
        "staging-chain-alias",
        "staging-relative",
        "staging-relative-chain",
        "staging-relative-dist-xml",
    }:
        assert source.is_symlink()
    assert source.read_text(encoding="utf-8") == expected


def _require_case_insensitive_volume(
    tmp_path: Path,
    write_file: cabc.Callable[..., Path],
) -> None:
    """Skip the test unless the temporary volume ignores filename case."""
    probe = write_file(tmp_path / "CaseProbe", "")
    if not (tmp_path / "caseprobe").exists():
        pytest.skip("requires a case-insensitive volume")
    probe.unlink()


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("BUILD/completion.bash", "completion"),
        ("DIST.XML", "distribution"),
    ],
    ids=["staging-directory", "dist-xml"],
)
def test_prepare_payload_rejects_reset_path_case_alias(
    payload_env: object,
    relative: str,
    content: str,
) -> None:
    """Reject a case-only alias of a reset path on a case-insensitive volume."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    _require_case_insensitive_volume(tmp_path, payload_env.write_file)

    source = tmp_path / ".macos-package" / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(content, encoding="utf-8")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    assert source.read_text(encoding="utf-8") == content


def test_prepare_payload_accepts_external_hard_link(payload_env: object) -> None:
    """Accept an external hard link to dist.xml as a source."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(tmp_path / "external" / "dist.xml", "external")
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.parent.mkdir(parents=True)
    try:
        os.link(external, dist_xml)
    except OSError:
        pytest.skip("hard links are unavailable on this filesystem")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{external}|share/doc/mytool/dist.xml",
    )

    staged = (
        tmp_path / ".macos-package" / "pkgroot" / "usr/local/share/doc/mytool/dist.xml"
    )
    assert staged.read_text(encoding="utf-8") == "external"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_accepts_dist_xml_symlink_target(payload_env: object) -> None:
    """Accept the target of a dist.xml symlink; the reset removes the link."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(
        tmp_path / "external" / "distribution.xml", "distribution"
    )
    dist_xml = tmp_path / ".macos-package" / "dist.xml"
    dist_xml.parent.mkdir(parents=True)
    dist_xml.symlink_to(external)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    module.main(
        name="mytool",
        install_prefix="/usr/local",
        binary=str(binary),
        additional_files=f"{external}|share/doc/mytool/distribution.xml",
    )

    staged = (
        tmp_path
        / ".macos-package"
        / "pkgroot"
        / "usr/local/share/doc/mytool/distribution.xml"
    )
    assert staged.read_text(encoding="utf-8") == "distribution"
    assert not dist_xml.exists()
    assert external.read_text(encoding="utf-8") == "distribution"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_dist_xml_through_dir_alias(
    payload_env: object,
) -> None:
    """Reject the dist.xml entry reached through a work-directory alias."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(
        tmp_path / "external" / "distribution.xml", "distribution"
    )
    work = tmp_path / ".macos-package"
    work.mkdir()
    dist_xml = work / "dist.xml"
    dist_xml.symlink_to(external)
    alias = tmp_path / "work-alias"
    alias.symlink_to(work, target_is_directory=True)
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(alias / "dist.xml"),
        )

    assert dist_xml.is_symlink()
    assert external.read_text(encoding="utf-8") == "distribution"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_hop_through_dir_alias(payload_env: object) -> None:
    """Reject a link whose parent reaches staging through a directory alias."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    external = payload_env.write_file(tmp_path / "external" / "source", "external")
    build = tmp_path / ".macos-package" / "build"
    (build / "sub").mkdir(parents=True)
    staged_source = build / "source"
    staged_source.symlink_to(external)
    alias = tmp_path / "alias"
    alias.symlink_to(build / "sub", target_is_directory=True)
    source = tmp_path / "source"
    source.symlink_to("alias/../source")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="outside the action staging"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(source),
        )

    assert staged_source.is_symlink()
    assert external.read_text(encoding="utf-8") == "external"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_relative_symlink_cycle(payload_env: object) -> None:
    """Terminate on a cycle that spells the same link through ``..``."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    links = tmp_path / "links"
    links.mkdir()
    cycle = links / "cycle"
    cycle.symlink_to("../links/cycle")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="Additional file source"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(cycle),
        )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges")
def test_prepare_payload_rejects_symlink_loop_source(payload_env: object) -> None:
    """Reject a cyclic source with an actionable error, including on 3.12."""
    module = payload_env.module
    tmp_path = payload_env.tmp_path
    loop_a = tmp_path / "loop-a"
    loop_b = tmp_path / "loop-b"
    loop_a.symlink_to("loop-b")
    loop_b.symlink_to("loop-a")
    binary = payload_env.write_file(tmp_path / "dist" / "mytool", "binary")

    with pytest.raises(module.ActionError, match="Additional file source"):
        module.main(
            name="mytool",
            install_prefix="/usr/local",
            binary=str(binary),
            additional_files=str(loop_a),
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
    assert staged.read_text(encoding="utf-8") == "binary"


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
    assert bash_dest.read_text(encoding="utf-8") == "bash"
    assert zsh_dest.read_text(encoding="utf-8") == "zsh"
