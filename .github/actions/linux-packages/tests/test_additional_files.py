"""Tests for installing caller-supplied files in Linux packages."""

from __future__ import annotations

import io
import os
import shutil
import tarfile
import typing as typ
from pathlib import Path, PurePosixPath

import _packaging_utils as pkg_utils
import pytest
from plumbum import local

from cmd_utils_importer import import_cmd_utils

run_cmd = import_cmd_utils().run_cmd

packaging_script = pkg_utils.packaging_script

TARGET = "x86_64-unknown-linux-gnu"
COMPLETION_DESTINATION = "/usr/share/bash-completion/completions/toy"


class SyntheticProject(typ.NamedTuple):
    """Paths in a minimal packaging project that needs no Rust build."""

    root: Path
    binary: Path
    completion: Path


@pytest.fixture
def synthetic_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SyntheticProject:
    """Create an executable binary and a completion file outside any build system."""
    root = tmp_path / "project"
    release = root / "target" / TARGET / "release"
    release.mkdir(parents=True)
    binary = release / "toy"
    binary.write_text("#!/bin/sh\nprintf 'toy\\n'\n", encoding="utf-8")
    binary.chmod(0o755)
    completion = root / "assets" / "toy.bash"
    completion.parent.mkdir()
    completion.write_text("# bash completion for toy\n", encoding="utf-8")
    monkeypatch.chdir(root)
    return SyntheticProject(root=root, binary=binary, completion=completion)


def _run_main(
    project: SyntheticProject,
    additional_files: list[str] | None,
    *,
    formats: list[str] | None = None,
    man_paths: list[Path] | None = None,
) -> Path:
    """Run the packaging CLI and return the generated nFPM configuration path."""
    config_out = project.root / "dist" / "nfpm.yaml"
    previous = os.environ.get("INPUT_ADDITIONAL_FILES")
    if additional_files is None:
        os.environ.pop("INPUT_ADDITIONAL_FILES", None)
    else:
        os.environ["INPUT_ADDITIONAL_FILES"] = "\n".join(additional_files)
    try:
        packaging_script.main(
            bin_name="toy",
            version="0.1.0",
            target=TARGET,
            formats=formats or ["deb"],
            binary_dir=project.root / "target",
            outdir=project.root / "dist",
            config_out=config_out,
            man_paths=man_paths,
        )
    finally:
        if previous is None:
            os.environ.pop("INPUT_ADDITIONAL_FILES", None)
        else:
            os.environ["INPUT_ADDITIONAL_FILES"] = previous
    return config_out


def _assert_packaging_error(action: typ.Callable[[], object], reason: str) -> None:
    """Assert *action* raises ``PackagingError`` whose message contains *reason*."""
    with pytest.raises(packaging_script.PackagingError) as excinfo:
        action()
    assert reason in str(excinfo.value)


def _read_ar_members(path: Path) -> dict[str, bytes]:
    """Return the members of the ar archive at *path*."""
    data = path.read_bytes()
    magic = b"!<arch>\n"
    if not data.startswith(magic):
        pytest.fail(f"{path} is not an ar archive")
    members: dict[str, bytes] = {}
    offset = len(magic)
    while offset < len(data):
        header = data[offset : offset + 60]
        if len(header) != 60:
            pytest.fail(f"truncated ar header in {path}")
        name = header[:16].decode("ascii").strip().removesuffix("/")
        size = int(header[48:58].decode("ascii").strip())
        body_start = offset + 60
        body_end = body_start + size
        members[name] = data[body_start:body_end]
        offset = body_end + (size % 2)
    return members


def _deb_file_contents(deb_path: Path) -> dict[str, bytes]:
    """Return regular-file contents keyed by absolute path from a .deb package."""
    members = _read_ar_members(deb_path)
    data_name = next((name for name in members if name.startswith("data.tar")), None)
    if data_name is None:
        pytest.fail(f"{deb_path} has no data.tar member")
    with tarfile.open(fileobj=io.BytesIO(members[data_name]), mode="r:*") as archive:
        contents: dict[str, bytes] = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            parts = PurePosixPath(member.name).parts
            contents["/" + "/".join(parts)] = handle.read()
        return contents


def _rpm_paths(rpm_path: Path) -> set[str]:
    """Return the paths listed in an RPM package."""
    rpm = shutil.which("rpm")
    if rpm is not None:
        output = run_cmd(local[rpm]["-qlp", str(rpm_path)])
        return {line.strip() for line in str(output).splitlines() if line.strip()}
    rpm2cpio = shutil.which("rpm2cpio")
    cpio = shutil.which("cpio")
    if rpm2cpio is not None and cpio is not None:
        _, output, _ = (local[rpm2cpio][str(rpm_path)] | local[cpio]["-it"]).run(
            retcode=(0, 1)
        )
        return {line.strip() for line in output.splitlines() if line.strip()}
    pytest.skip("neither rpm nor rpm2cpio/cpio is available to inspect RPMs")


def _rpm_file_text(rpm_path: Path, member: str) -> str | None:
    """Return *member* contents from an RPM package when extractors exist."""
    rpm2cpio = shutil.which("rpm2cpio")
    cpio = shutil.which("cpio")
    if rpm2cpio is None or cpio is None:
        return None
    _, output, _ = (
        local[rpm2cpio][str(rpm_path)] | local[cpio]["-i", "--to-stdout", member]
    ).run(retcode=(0, 1))
    return output


def test_build_additional_entries_resolves_symlinked_source(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """A symlink to a regular file is packaged as its resolved target."""
    alias = tmp_path / "completion.bash"
    alias.symlink_to(synthetic_project.completion)
    spec = f"{alias}|{COMPLETION_DESTINATION}"

    entries = packaging_script.build_additional_entries([spec])

    assert entries == [
        {
            "src": synthetic_project.completion.resolve().as_posix(),
            "dst": COMPLETION_DESTINATION,
            "file_info": {"mode": "0644"},
        }
    ]


def test_build_additional_entries_normalizes_modes(
    synthetic_project: SyntheticProject,
) -> None:
    """Returned entries pass through the octal-preserving mode normalizer."""
    spec = f"{synthetic_project.completion}|{COMPLETION_DESTINATION}"

    entries = packaging_script.build_additional_entries([spec])
    normalized = packaging_script.normalize_file_modes(entries)

    mode = normalized[0]["file_info"]["mode"]
    assert isinstance(mode, packaging_script.OctalInt)
    assert int(mode) == 0o644


def test_build_additional_entries_ignores_blank_entries(
    synthetic_project: SyntheticProject,
) -> None:
    """Omitted and blank input lines do not create package entries."""
    assert packaging_script.build_additional_entries(None) == []
    assert packaging_script.build_additional_entries(["", "   "]) == []


def test_coerce_additional_files_reads_each_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The environment input keeps each non-blank line as one mapping."""
    monkeypatch.setenv(
        "INPUT_ADDITIONAL_FILES",
        " assets/toy copy.bash|/usr/share/toy \n\n second|/usr/share/other \n",
    )

    assert packaging_script._coerce_additional_files("INPUT_ADDITIONAL_FILES") == [
        "assets/toy copy.bash|/usr/share/toy",
        "second|/usr/share/other",
    ]


def test_coerce_additional_files_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset input produces no additional entries."""
    monkeypatch.delenv("INPUT_ADDITIONAL_FILES", raising=False)

    assert packaging_script._coerce_additional_files("INPUT_ADDITIONAL_FILES") is None


@pytest.mark.parametrize(
    ("destination", "reason"),
    [
        ("usr/share/bash-completion/completions/toy", "must be absolute"),
        ("/", "must name a file"),
        ("//", "must name a file"),
        ("/usr/share/../etc/toy", "must not contain '..'"),
        ("/usr/share/bash-completion/completions/", "must not end with '/'"),
    ],
)
def test_build_additional_entries_rejects_unsafe_destination(
    synthetic_project: SyntheticProject, destination: str, reason: str
) -> None:
    """Relative, root, parent-relative and directory destinations are rejected."""
    spec = f"{synthetic_project.completion}|{destination}"

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries([spec]), reason
    )


@pytest.mark.parametrize(
    "spec",
    ["source-only", "|/usr/share/toy", "source|", "source|/usr/share/toy|extra"],
)
def test_build_additional_entries_rejects_malformed_spec(
    synthetic_project: SyntheticProject, spec: str
) -> None:
    """Mappings must contain exactly one non-empty source and destination."""
    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries([spec]),
        "invalid additional file",
    )


def test_build_additional_entries_rejects_missing_source(
    synthetic_project: SyntheticProject,
) -> None:
    """A source that does not exist is rejected before packaging."""
    missing = synthetic_project.root / "assets" / "missing.bash"

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries(
            [f"{missing}|{COMPLETION_DESTINATION}"]
        ),
        "source not found",
    )


def test_build_additional_entries_rejects_directory_source(
    synthetic_project: SyntheticProject,
) -> None:
    """A directory source is rejected because nFPM would copy it as a file."""
    directory = synthetic_project.completion.parent

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries(
            [f"{directory}|{COMPLETION_DESTINATION}"]
        ),
        "not a regular file",
    )


def test_build_additional_entries_rejects_broken_symlink(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """A symlink whose target is missing is rejected."""
    alias = tmp_path / "broken.bash"
    alias.symlink_to(synthetic_project.root / "assets" / "missing.bash")

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries(
            [f"{alias}|{COMPLETION_DESTINATION}"]
        ),
        "source not found",
    )


def test_build_additional_entries_rejects_duplicate_destination(
    synthetic_project: SyntheticProject,
) -> None:
    """Two mappings may not install to the same destination."""
    spec = f"{synthetic_project.completion}|{COMPLETION_DESTINATION}"

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries([spec, spec]), "collides"
    )


def test_build_additional_entries_rejects_reserved_destination(
    synthetic_project: SyntheticProject,
) -> None:
    """A mapping may not overwrite a destination owned by the action."""
    spec = f"{synthetic_project.completion}|/usr/bin/toy"

    _assert_packaging_error(
        lambda: packaging_script.build_additional_entries(
            [spec], reserved_destinations=["/usr/bin/toy"]
        ),
        "collides",
    )


def test_main_rejects_relative_destination(
    synthetic_project: SyntheticProject,
) -> None:
    """The CLI rejects a relative install destination before invoking nFPM."""
    spec = f"{synthetic_project.completion}|usr/share/toy"

    _assert_packaging_error(
        lambda: _run_main(synthetic_project, [spec]), "must be absolute"
    )


def test_main_rejects_collision_with_binary(
    synthetic_project: SyntheticProject,
) -> None:
    """The CLI rejects an additional file that would replace the binary."""
    spec = f"{synthetic_project.completion}|/usr/bin/toy"

    _assert_packaging_error(lambda: _run_main(synthetic_project, [spec]), "collides")


def test_main_rejects_collision_with_licence(
    synthetic_project: SyntheticProject,
) -> None:
    """The CLI rejects an additional file that would replace the licence."""
    (synthetic_project.root / "LICENSE").write_text("ISC\n", encoding="utf-8")
    spec = f"{synthetic_project.completion}|/usr/share/doc/toy/copyright"

    _assert_packaging_error(lambda: _run_main(synthetic_project, [spec]), "collides")


def test_main_rejects_collision_with_man_page(
    synthetic_project: SyntheticProject,
) -> None:
    """The CLI rejects an additional file that would replace a man page."""
    man_page = synthetic_project.root / "docs" / "toy.1"
    man_page.parent.mkdir()
    man_page.write_text(".TH toy 1\n", encoding="utf-8")
    spec = f"{synthetic_project.completion}|/usr/share/man/man1/toy.1.gz"

    _assert_packaging_error(
        lambda: _run_main(synthetic_project, [spec], man_paths=[man_page]),
        "collides",
    )


@pytest.mark.skipif(shutil.which("nfpm") is None, reason="nfpm is not installed")
def test_additional_file_installs_in_deb_and_rpm(
    synthetic_project: SyntheticProject,
) -> None:
    """An added file reaches its destination in both package formats."""
    completion_text = synthetic_project.completion.read_text(encoding="utf-8")
    spec = f"{synthetic_project.completion}|{COMPLETION_DESTINATION}"

    _run_main(synthetic_project, [spec], formats=["deb", "rpm"])

    dist = synthetic_project.root / "dist"
    debs = list(dist.glob("*.deb"))
    rpms = list(dist.glob("*.rpm"))
    assert len(debs) == 1, f"expected one deb in {dist}, found {debs}"
    assert len(rpms) == 1, f"expected one rpm in {dist}, found {rpms}"

    deb_contents = _deb_file_contents(debs[0])
    assert deb_contents[COMPLETION_DESTINATION].decode("utf-8") == completion_text

    assert COMPLETION_DESTINATION in _rpm_paths(rpms[0])
    rpm_text = _rpm_file_text(rpms[0], COMPLETION_DESTINATION)
    if rpm_text is not None:
        assert rpm_text == completion_text
