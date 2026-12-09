"""Tests for installing caller-supplied files in Linux packages."""

from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import typing as typ
from itertools import combinations
from pathlib import Path, PurePosixPath

import _packaging_utils as pkg_utils
import package_contents as contents_script
import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from plumbum import local

from cmd_utils_importer import import_cmd_utils

if typ.TYPE_CHECKING:
    import collections.abc as cabc

run_cmd = import_cmd_utils().run_cmd

packaging_script = pkg_utils.packaging_script

TARGET = "x86_64-unknown-linux-gnu"
COMPLETION_DESTINATION = "/usr/share/bash-completion/completions/toy"
PACKAGE_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "package.py"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux package payloads and POSIX permissions require a POSIX host",
)


class SyntheticProject(typ.NamedTuple):
    """Paths in a minimal packaging project that needs no Rust build."""

    root: Path
    binary: Path
    completion: Path
    missing: Path
    broken_link: Path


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
    completion.chmod(0o640)
    missing = completion.parent / "missing.bash"
    broken_link = completion.parent / "broken.bash"
    broken_link.symlink_to(missing)
    monkeypatch.chdir(root)
    return SyntheticProject(
        root=root,
        binary=binary,
        completion=completion,
        missing=missing,
        broken_link=broken_link,
    )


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
    assert reason in str(excinfo.value), (
        f"expected {reason!r} in {str(excinfo.value)!r}"
    )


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


def _extracted_entries(root: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits below *root* by absolute path."""
    entries: dict[str, tuple[bytes, int]] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        entries["/" + relative] = (path.read_bytes(), path.stat().st_mode & 0o777)
    return entries


def _deb_entries(deb_path: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits from a .deb package."""
    dpkg_deb = shutil.which("dpkg-deb")
    if dpkg_deb is not None:
        with tempfile.TemporaryDirectory() as td:
            run_cmd(local[dpkg_deb]["-x", str(deb_path), td])
            return _extracted_entries(Path(td))

    members = _read_ar_members(deb_path)
    data_name = next((name for name in members if name.startswith("data.tar")), None)
    if data_name is None:
        pytest.fail(f"{deb_path} has no data.tar member")
    with tarfile.open(fileobj=io.BytesIO(members[data_name]), mode="r:*") as archive:
        entries: dict[str, tuple[bytes, int]] = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            parts = PurePosixPath(member.name).parts
            entries["/" + "/".join(parts)] = (
                handle.read(),
                member.mode & 0o777,
            )
        return entries


def _rpm_entries(rpm_path: Path) -> dict[str, tuple[bytes, int]]:
    """Return file contents and permission bits from an RPM package."""
    rpm2cpio = shutil.which("rpm2cpio")
    cpio = shutil.which("cpio")
    if rpm2cpio is None or cpio is None:
        pytest.skip("rpm2cpio and cpio are required to inspect RPM payloads")
    with tempfile.TemporaryDirectory() as td:
        with local.cwd(td):
            (
                local[rpm2cpio][str(rpm_path)]
                | local[cpio]["-idm", "--quiet", "--no-absolute-filenames"]
            ).run(retcode=(0, 1))
        return _extracted_entries(Path(td))


def test_build_additional_entries_resolves_symlinked_source(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """A symlink to a regular file is packaged as its resolved target."""
    alias = tmp_path / "completion.bash"
    alias.symlink_to(synthetic_project.completion)
    spec = f"{alias}|{COMPLETION_DESTINATION}"

    entries = contents_script.build_additional_entries([spec])

    assert entries == [
        {
            "src": synthetic_project.completion.resolve().as_posix(),
            "dst": COMPLETION_DESTINATION,
            "file_info": {"mode": "0640"},
        }
    ], "symlinked source should resolve to the target file"


def test_build_additional_entries_normalizes_dot_segments(
    synthetic_project: SyntheticProject,
) -> None:
    """Parent segments are folded lexically before collision checks."""
    spec = f"{synthetic_project.completion}|/usr/share/man/../toy"

    entries = contents_script.build_additional_entries([spec])

    assert entries[0]["dst"] == "/usr/share/toy", (
        "destination should be lexically normalized"
    )


def test_build_additional_entries_accepts_source_outside_project(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """Absolute sources outside the project directory are packaged."""
    outside = tmp_path / "outside.bash"
    outside.write_text("outside\n", encoding="utf-8")

    entries = contents_script.build_additional_entries(
        [f"{outside}|/usr/share/toy.bash"]
    )

    assert entries[0]["src"] == outside.resolve().as_posix(), (
        "outside source should be resolved and accepted"
    )


def test_build_additional_entries_normalizes_modes(
    synthetic_project: SyntheticProject,
) -> None:
    """Returned entries pass through the octal-preserving mode normalizer."""
    spec = f"{synthetic_project.completion}|{COMPLETION_DESTINATION}"

    entries = contents_script.build_additional_entries([spec])
    normalized = packaging_script.normalize_file_modes(entries)

    mode = normalized[0]["file_info"]["mode"]
    assert isinstance(mode, packaging_script.OctalInt), (
        "normalized mode should be an OctalInt"
    )
    assert int(mode) == 0o640, f"expected 0o640 mode, found {oct(int(mode))}"


def test_build_additional_entries_ignores_blank_entries(
    synthetic_project: SyntheticProject,
) -> None:
    """Omitted and blank input lines do not create package entries."""
    assert contents_script.build_additional_entries(None) == [], (
        "None should produce no entries"
    )
    assert contents_script.build_additional_entries(["", "   "]) == [], (
        "blank lines should produce no entries"
    )


def test_coerce_additional_files_reads_each_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The environment input keeps each non-blank line as one mapping."""
    monkeypatch.setenv(
        "INPUT_ADDITIONAL_FILES",
        " assets/toy copy.bash|/usr/share/toy \n\n second|/usr/share/other \n",
    )

    assert contents_script.coerce_additional_files("INPUT_ADDITIONAL_FILES") == [
        "assets/toy copy.bash|/usr/share/toy",
        "second|/usr/share/other",
    ], "each non-blank line should become one mapping"


def test_coerce_additional_files_prefers_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scalar CLI value takes precedence over the environment."""
    monkeypatch.setenv("INPUT_ADDITIONAL_FILES", "env|/usr/share/env")

    assert contents_script.coerce_additional_files(
        "INPUT_ADDITIONAL_FILES", override="cli|/usr/share/cli"
    ) == ["cli|/usr/share/cli"], "CLI value should win over the environment"


def test_coerce_additional_files_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset input produces no additional entries."""
    monkeypatch.delenv("INPUT_ADDITIONAL_FILES", raising=False)

    assert contents_script.coerce_additional_files("INPUT_ADDITIONAL_FILES") is None, (
        "unset input should produce None"
    )


@pytest.mark.parametrize(
    ("destination", "reason"),
    [
        ("usr/share/bash-completion/completions/toy", "must be absolute"),
        ("/", "must name a file"),
        ("//", "must name a file"),
        ("/..", "must name a file"),
        ("//usr/bin/toy", "must not start with '//'"),
        ("/usr/share/bash-completion/completions/", "must not end with '/'"),
    ],
)
def test_build_additional_entries_rejects_unsafe_destination(
    synthetic_project: SyntheticProject, destination: str, reason: str
) -> None:
    """Relative, root, parent-relative and directory destinations are rejected."""
    spec = f"{synthetic_project.completion}|{destination}"

    _assert_packaging_error(
        lambda: contents_script.build_additional_entries([spec]), reason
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
        lambda: contents_script.build_additional_entries([spec]),
        "invalid additional file",
    )


@pytest.mark.parametrize(
    ("make_spec", "reason", "reserved"),
    [
        (
            lambda project: f"{project.missing}|{COMPLETION_DESTINATION}",
            "source not found",
            (),
        ),
        (
            lambda project: f"{project.broken_link}|{COMPLETION_DESTINATION}",
            "source not found",
            (),
        ),
        (
            lambda project: f"{project.completion.parent}|{COMPLETION_DESTINATION}",
            "not a regular file",
            (),
        ),
        (
            lambda project: f"{project.completion}|/usr/bin/toy",
            "collides",
            ("/usr/bin/toy",),
        ),
        (
            lambda project: f"{project.completion}|/usr/bin",
            "collides",
            ("/usr/bin/toy",),
        ),
        (
            lambda project: f"{project.completion}|//usr/bin/toy",
            "must not start with '//'",
            ("/usr/bin/toy",),
        ),
        (
            lambda project: f"{project.completion}|/usr/bin/./toy",
            "collides",
            ("/usr/bin/toy",),
        ),
        (
            lambda project: f"{project.completion}|/usr/bin/../bin/toy",
            "collides",
            ("/usr/bin/toy",),
        ),
        (
            lambda project: f"{project.completion}|/usr/share/doc/toy/./copyright",
            "collides",
            ("/usr/share/doc/toy/copyright",),
        ),
        (
            lambda project: f"{project.completion}|/usr/share/man/man1/./toy.1.gz",
            "collides",
            ("/usr/share/man/man1/toy.1.gz",),
        ),
    ],
)
def test_build_additional_entries_rejects_invalid_mappings(
    synthetic_project: SyntheticProject,
    make_spec: cabc.Callable[[SyntheticProject], str],
    reason: str,
    reserved: tuple[str, ...],
) -> None:
    """Missing sources and exact or ancestral collisions are rejected."""
    spec = make_spec(synthetic_project)

    _assert_packaging_error(
        lambda: contents_script.build_additional_entries(
            [spec], reserved_destinations=reserved
        ),
        reason,
    )


def test_build_additional_entries_rejects_duplicate_destination(
    synthetic_project: SyntheticProject,
) -> None:
    """Two mappings may not install to the same destination."""
    spec = f"{synthetic_project.completion}|{COMPLETION_DESTINATION}"

    _assert_packaging_error(
        lambda: contents_script.build_additional_entries([spec, spec]), "collides"
    )


def test_build_additional_entries_rejects_child_of_additional(
    synthetic_project: SyntheticProject,
) -> None:
    """A mapping may not nest below another additional file."""
    parent = f"{synthetic_project.completion}|/usr/share/toy"
    child = f"{synthetic_project.completion}|/usr/share/toy/nested"

    _assert_packaging_error(
        lambda: contents_script.build_additional_entries([parent, child]),
        "collides",
    )


def test_build_additional_entries_allows_sibling_paths(
    synthetic_project: SyntheticProject,
) -> None:
    """Destinations that merely share a prefix are not conflicts."""
    first = f"{synthetic_project.completion}|/usr/share/toy"
    second = f"{synthetic_project.completion}|/usr/share/toy-extra"

    entries = contents_script.build_additional_entries([first, second])

    assert [entry["dst"] for entry in entries] == [
        "/usr/share/toy",
        "/usr/share/toy-extra",
    ], "prefix-sharing siblings should both be accepted"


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
    """Added files reach their destinations literally in both formats."""
    glob_source = synthetic_project.root / "assets" / "toy[12].bash"
    glob_source.write_text("# glob-named completion\n", encoding="utf-8")
    glob_source.chmod(0o640)
    glob_destination = "/usr/share/bash-completion/completions/toy-glob"
    executable = synthetic_project.root / "assets" / "toy-helper"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    executable_destination = "/usr/libexec/toy-helper"
    specs = [
        f"{synthetic_project.completion}|{COMPLETION_DESTINATION}",
        f"{glob_source}|{glob_destination}",
        f"{executable}|{executable_destination}",
    ]
    expected = {
        COMPLETION_DESTINATION: (
            synthetic_project.completion.read_text(encoding="utf-8"),
            0o640,
        ),
        glob_destination: (glob_source.read_text(encoding="utf-8"), 0o640),
        executable_destination: (executable.read_text(encoding="utf-8"), 0o755),
    }

    _run_main(synthetic_project, specs, formats=["deb", "rpm"])

    dist = synthetic_project.root / "dist"
    debs = list(dist.glob("*.deb"))
    rpms = list(dist.glob("*.rpm"))
    assert len(debs) == 1, f"expected one deb in {dist}, found {debs}"
    assert len(rpms) == 1, f"expected one rpm in {dist}, found {rpms}"

    deb_entries = _deb_entries(debs[0])
    rpm_entries = _rpm_entries(rpms[0])
    for destination, (text, mode) in expected.items():
        deb_bytes, deb_mode = deb_entries[destination]
        assert deb_bytes.decode("utf-8") == text, (
            f"unexpected deb contents for {destination}"
        )
        assert deb_mode == mode, (
            f"expected mode {oct(mode)} for {destination}, found {oct(deb_mode)}"
        )

        rpm_bytes, rpm_mode = rpm_entries[destination]
        assert rpm_bytes.decode("utf-8") == text, (
            f"unexpected rpm contents for {destination}"
        )
        assert rpm_mode == mode, (
            f"expected mode {oct(mode)} for {destination}, found {oct(rpm_mode)}"
        )


def _run_packaging_script(
    project: SyntheticProject,
    *,
    cli_args: list[str],
    extra_env: dict[str, str],
) -> None:
    """Run package.py as a subprocess with *cli_args* and *extra_env*."""
    env = {
        "INPUT_BIN_NAME": "toy",
        "INPUT_VERSION": "0.1.0",
        "INPUT_TARGET": TARGET,
        "INPUT_FORMATS": "deb",
        "INPUT_BINARY_DIR": "target",
        "INPUT_OUTDIR": "dist",
        "INPUT_CONFIG_PATH": "dist/nfpm.yaml",
        **extra_env,
    }
    with local.cwd(project.root), local.env(**env):
        run_cmd(local["uv"]["run", str(PACKAGE_SCRIPT), *cli_args])


@pytest.mark.skipif(
    shutil.which("nfpm") is None or shutil.which("uv") is None,
    reason="nfpm or uv is not installed",
)
@pytest.mark.parametrize("source", ["cli", "env"])
def test_script_accepts_multiline_additional_files(
    synthetic_project: SyntheticProject, source: str
) -> None:
    """The script CLI and action environment accept multiline mappings."""
    first = synthetic_project.root / "assets" / "toy one.bash"
    second = synthetic_project.root / "assets" / "toy two.bash"
    first.write_text("first\n", encoding="utf-8")
    second.write_text("second\n", encoding="utf-8")
    first.chmod(0o640)
    second.chmod(0o640)
    mapping = "\n".join(
        [
            "assets/toy one.bash|/usr/share/bash-completion/completions/toy-one",
            "assets/toy two.bash|/usr/share/bash-completion/completions/toy-two",
        ]
    )
    if source == "cli":
        cli_args = ["--license", "MIT", "--additional-files", mapping]
        extra_env: dict[str, str] = {}
    else:
        cli_args = []
        extra_env = {"INPUT_ADDITIONAL_FILES": mapping, "INPUT_LICENSE": "MIT"}

    _run_packaging_script(synthetic_project, cli_args=cli_args, extra_env=extra_env)

    config = yaml.safe_load(
        (synthetic_project.root / "dist" / "nfpm.yaml").read_text(encoding="utf-8")
    )
    assert config["license"] == "MIT", "licence input should reach the manifest"

    debs = list((synthetic_project.root / "dist").glob("*.deb"))
    assert len(debs) == 1, f"expected one deb, found {debs}"
    entries = _deb_entries(debs[0])
    assert entries["/usr/share/bash-completion/completions/toy-one"][0] == b"first\n", (
        "first mapping should be packaged"
    )
    assert (
        entries["/usr/share/bash-completion/completions/toy-two"][0] == b"second\n"
    ), "second mapping should be packaged"


_COMPONENTS = st.sampled_from(["bin", "share", "toy", "doc", "man", "extra"])
_PROPERTY = settings(
    max_examples=60,
    deadline=None,
    # The fixture only provides read-only paths; it does not need resetting.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


def _destinations(parts: list[list[str]]) -> list[str]:
    """Return unique absolute destinations from generated path components."""
    destinations: list[str] = []
    for components in parts:
        destination = "/" + "/".join(components)
        if destination not in destinations:
            destinations.append(destination)
    return destinations


def _nesting_pairs(paths: list[str]) -> list[tuple[str, str]]:
    """Return pairs where one destination is an ancestor of the other."""
    pairs: list[tuple[str, str]] = []
    for first, second in combinations(paths, 2):
        first_path = PurePosixPath(first)
        second_path = PurePosixPath(second)
        nested = (
            first_path == second_path
            or first_path in second_path.parents
            or second_path in first_path.parents
        )
        if nested:
            pairs.append((first, second))
    return pairs


@given(
    st.lists(
        st.lists(_COMPONENTS, min_size=1, max_size=4),
        min_size=1,
        max_size=4,
    )
)
@_PROPERTY
def test_generated_destinations_are_pairwise_disjoint(
    synthetic_project: SyntheticProject, parts: list[list[str]]
) -> None:
    """Accepted destinations never nest; colliding sets are rejected."""
    destinations = _destinations(parts)
    specs = [
        f"{synthetic_project.completion}|{destination}" for destination in destinations
    ]

    if _nesting_pairs(destinations):
        _assert_packaging_error(
            lambda: contents_script.build_additional_entries(specs), "collides"
        )
        return

    entries = contents_script.build_additional_entries(specs)
    accepted = [str(entry["dst"]) for entry in entries]
    assert accepted == destinations, "accepted destinations should preserve input order"
    assert _nesting_pairs(accepted) == [], (
        "accepted destinations should be pairwise non-nesting"
    )

    reversed_entries = contents_script.build_additional_entries(list(reversed(specs)))
    assert {str(entry["dst"]) for entry in reversed_entries} == set(accepted), (
        "acceptance should not depend on entry order"
    )


@given(st.lists(_COMPONENTS, min_size=1, max_size=3))
@_PROPERTY
def test_generated_destination_below_reserved_is_rejected(
    synthetic_project: SyntheticProject, parts: list[str]
) -> None:
    """A destination below a reserved file path is rejected."""
    child = "/usr/bin/toy/" + "/".join(parts)
    spec = f"{synthetic_project.completion}|{child}"

    _assert_packaging_error(
        lambda: contents_script.build_additional_entries(
            [spec], reserved_destinations=["/usr/bin/toy"]
        ),
        "collides",
    )


@given(st.lists(_COMPONENTS, min_size=1, max_size=4))
@_PROPERTY
def test_generated_prefix_sharing_siblings_are_accepted(
    synthetic_project: SyntheticProject, parts: list[str]
) -> None:
    """A destination and its ``-extra`` sibling never collide."""
    base = "/" + "/".join(parts)
    sibling = f"{base}-extra"

    entries = contents_script.build_additional_entries(
        [
            f"{synthetic_project.completion}|{base}",
            f"{synthetic_project.completion}|{sibling}",
        ]
    )

    assert [entry["dst"] for entry in entries] == [base, sibling], (
        "prefix-sharing siblings should both be accepted"
    )
