"""Decisions that need no toolchain: changes, builds, admission and adapters."""

from __future__ import annotations

import io
import os
import sys
import tarfile
import typing as typ
from pathlib import Path, PurePosixPath

import pytest
from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_admission import admission_problems
from fc_archives import Candidate, load_candidates, read_canaries
from fc_changes import Change, Verdict, decide, reaches
from fc_changeset import fetch_base, list_changes
from fc_consumer import Cargos, Cell, Consumer, build, check_selection
from fc_declaration import Declaration, optional_features, parse_declaration
from fc_fakes import FakeCargo, done, metadata
from fc_manifest import CONTROL, Subject, write_consumer
from fc_metadata import graph_record, package_record
from fc_model import FreshConsumerError, Selection, version_tuple
from fc_sources import fetch_published
from fc_toolchain import Git, Toolchain, clean_environment

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    import fc_check

_DEFAULT = Selection("default", (), default_features=True, canary="c.rs", run=False)


def _change(path: str, status: str = "M", **flags: bool) -> Change:
    """Return a change to *path* in a repository at ``/repo``."""
    return Change(status, PurePosixPath(path), Path("/repo") / path, **flags)


@pytest.mark.parametrize(
    ("change", "reached"),
    [
        (_change("docs/guide.md"), False),
        (_change("Cargo.lock", is_lockfile=True), False),
        (_change("data/Cargo.lock"), True),
        (_change(".gitignore"), True),
        (_change("docs/guide.md", "D"), True),
        (_change("vendored", is_directory=True), True),
        (_change("src/lib.rs"), True),
    ],
)
def test_one_change_reaches_the_check_or_not(change: Change, *, reached: bool) -> None:
    """Only what can be ruled out is ruled out.

    Parameters
    ----------
    change:
        The change.
    reached:
        Whether it must force a check.
    """
    packaged = {Path("/repo/src/lib.rs"), Path("/repo/data/Cargo.lock")}

    assert reaches(change, packaged) is reached, change.path


_PATHS = st.sampled_from(
    [
        "a.md",
        "docs/b.md",
        "src/lib.rs",
        "Cargo.toml",
        ".cargo/config.toml",
        ".github/workflows/ci.yml",
        ".github/actions/x/action.yml",
    ]
)


@given(st.lists(st.tuples(_PATHS, st.sampled_from("AMD"), st.booleans()), max_size=6))
def test_a_skip_means_every_change_was_ruled_out(
    changes: list[tuple[str, str, bool]],
) -> None:
    """A skip never covers a deletion, a setting, a directory or a package file.

    Parameters
    ----------
    changes:
        Path, status and whether it is a directory.
    """
    packaged = {Path("/repo/src/lib.rs")}
    listed = [_change(p, s, is_directory=d) for p, s, d in changes]

    skipped = decide(listed, packaged).verdict is Verdict.SKIP

    inert = all(
        s != "D" and not d and p in {"a.md", "docs/b.md"} for p, s, d in changes
    )
    assert skipped is inert, changes


@pytest.mark.parametrize(("changes", "packaged"), [(None, set()), ([], None)])
def test_what_is_unknown_is_not_skipped(
    changes: list[Change] | None, packaged: set[Path] | None
) -> None:
    """Missing knowledge is a verdict of its own.

    Parameters
    ----------
    changes, packaged:
        What is known.
    """
    assert decide(changes, packaged).verdict is Verdict.UNKNOWN, (changes, packaged)


class _Git:
    """A Git that records its commands and has, or lacks, the base commit."""

    def __init__(self, *, has_base: bool) -> None:
        """Say whether the base commit is present."""
        self.has_base = has_base
        self.commands: list[str] = []

    def __call__(self, cwd: Path, *arguments: str) -> str | None:
        """Answer as a checkout with one modified file would."""
        self.commands.append(arguments[0])
        if arguments[0] == "cat-file":
            return "" if self.has_base else None
        if arguments[0] == "diff" and not self.has_base:
            return None
        return {"rev-parse": "/repo\n", "diff": "M\0a.md\0"}.get(arguments[0])


@pytest.mark.parametrize(
    ("has_base", "commands"),
    [
        (True, ["cat-file"]),
        (False, ["cat-file", "fetch"]),
    ],
)
def test_the_base_is_fetched_only_when_missing(
    *, has_base: bool, commands: list[str]
) -> None:
    """A checkout that has the base is only read.

    Parameters
    ----------
    has_base:
        Whether the commit is present.
    commands:
        The Git commands expected.
    """
    git = _Git(has_base=has_base)

    fetch_base(typ.cast("Git", git), Path("/repo"), "abc")

    assert git.commands == commands, "no other command runs"


def test_listing_the_changes_never_fetches() -> None:
    """Without the base, the changes are unknown and nothing is fetched."""
    git = _Git(has_base=False)

    changes = list_changes(typ.cast("Git", git), Path("/repo"), "abc")

    assert changes is None, "unknown"
    assert "fetch" not in git.commands, git.commands


def test_only_the_workspace_lockfile_is_a_lockfile(tmp_path: Path) -> None:
    """A packaged `Cargo.lock` beside a fixture's manifest is an input."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "Cargo.toml").write_text("", encoding="utf-8")
    answers = {
        "rev-parse": f"{tmp_path}\n",
        "cat-file": "",
        "diff": "M\0Cargo.lock\0M\0data/Cargo.lock\0",
    }

    changes = list_changes(
        typ.cast("Git", lambda _, *arguments: answers[arguments[0]]), tmp_path, "abc"
    )

    packaged = {(tmp_path / "data" / "Cargo.lock").resolve()}
    assert [(str(c.path), reaches(c, packaged)) for c in changes or []] == [
        ("Cargo.lock", False),
        ("data/Cargo.lock", True),
    ], "only the workspace's own lockfile is excused"


def test_a_git_that_cannot_run_gives_no_answer(tmp_path: Path) -> None:
    """A failure to start Git means unknown, not a crash."""
    assert Git()(tmp_path / "absent", "status") is None, "no answer"


@given(st.lists(st.integers(0, 999), min_size=1, max_size=3))
def test_versions_compare_by_their_numbers(parts: list[int]) -> None:
    """Missing parts are zero.

    Parameters
    ----------
    parts:
        Numeric components.
    """
    expected = tuple([*parts, 0, 0][:3])

    assert version_tuple(".".join(map(str, parts))) == expected, parts


@given(st.from_regex(r"[a-z]+", fullmatch=True))
def test_a_version_that_is_not_numbers_is_refused(text: str) -> None:
    """A word is not a version.

    Parameters
    ----------
    text:
        Letters.
    """
    with pytest.raises(FreshConsumerError, match="not a version number"):
        version_tuple(text)


@given(
    st.dictionaries(
        st.sampled_from(
            [
                "CARGO_HOME",
                "CARGO_BUILD_RUSTC",
                "RUSTC",
                "RUSTDOC",
                "RUSTFLAGS",
                "RUSTUP_TOOLCHAIN",
                "PYTEST_ADDOPTS",
                "RUSTUP_HOME",
                "HOME",
                "LANG",
            ]
        ),
        st.text(max_size=5),
    )
)
def test_only_compiler_settings_are_removed(inherited: dict[str, str]) -> None:
    """Everything else passes through, and the toolchain leads ``PATH``.

    Parameters
    ----------
    inherited:
        The job's environment.
    """
    cargo = Toolchain("1.94.0", Path("/t/bin/cargo"))

    env = clean_environment(inherited, Path("/h"), cargo)

    kept = {k: v for k, v in inherited.items() if k in {"RUSTUP_HOME", "HOME", "LANG"}}
    path = f"{cargo.cargo.parent}{os.pathsep}"
    assert env == {**kept, "CARGO_HOME": str(Path("/h")), "PATH": path}, inherited


@given(st.lists(st.booleans(), min_size=1, max_size=4))
def test_every_optional_dependency_feature_is_checked_or_refused(
    covered: list[bool],
) -> None:
    """Leaving any one out of the sets and exclusions fails.

    Parameters
    ----------
    covered:
        For each feature, whether a set names it.
    """
    names = [f"f{i}" for i in range(len(covered))]
    wanted = [n for n, c in zip(names, covered, strict=True) if c]
    table = {"canary": "c.rs", "no-default-features": False}
    if wanted:
        table["feature-sets"] = [{"name": "s", "features": wanted}]
    package = package_record(
        {
            "name": "lib",
            "version": "1.0.0",
            "metadata": {"df12": {"consumer": table}},
            "features": {n: [f"dep:{n}"] for n in names},
            "dependencies": [{"name": n, "optional": True} for n in names],
        }
    )

    assert optional_features(package) == set(names), "each enables a dependency"
    if all(covered):
        assert parse_declaration(package) is not None, "all are checked"
        return
    with pytest.raises(FreshConsumerError, match="in no checked selection"):
        parse_declaration(package)


def test_a_compile_error_within_the_floor_names_the_crate(tmp_path: Path) -> None:
    """With no newer crate to blame, the compiler's rejection is reported."""
    error = (
        '{"reason":"compiler-message","package_id":"dep 1.0.0",'
        '"message":{"level":"error","message":"boom"}}'
    )
    cargo = FakeCargo({"rustc": done(error, 101, "failed")})
    graph = graph_record(metadata(("dep", "1.0.0", "1.70"), direct=["dep 1.0.0"]))

    failure = build(cargo, Consumer(tmp_path, graph, "1.94"), execute=True)

    assert failure is not None, "the build fails"
    assert (failure["stage"], failure["too_new"]) == ("build", []), "not the floor"
    assert [(c["name"], c["error"]) for c in failure["rejected"]] == [
        ("dep", "boom")
    ], "the rejected crate is named"
    assert cargo.calls == ["rustc"], "nothing is run after a failed build"


def _subject(**extra: object) -> Subject:
    """Return a subject whose consumer needs no files of its own."""
    return Subject(
        name="lib",
        version="1.0.0",
        floor="1.94",
        declaration=Declaration((_DEFAULT,), (), (), ()),
        canaries={"c.rs": "fn main() {}\n"},
        **extra,
    )


class _Control(FakeCargo):
    """A control Cargo that cannot run."""

    def __init__(self) -> None:
        """Fail at the first resolution."""
        super().__init__({"generate-lockfile": FreshConsumerError("timed out")})


def test_a_control_that_cannot_run_leaves_the_verdict(tmp_path: Path) -> None:
    """The control informs; it never decides."""
    graph = metadata(("lib", "1.0.0", None), direct=["lib 1.0.0"])
    floor = FakeCargo({"metadata": done(graph)})
    cargos = Cargos(floor, _Control())

    report = check_selection(cargos, tmp_path, Cell(_subject(), _DEFAULT))

    assert report["verdict"] == "pass", report["failure"]
    assert report["control"] == {
        "resolved": False,
        "message": "timed out",
        "built": False,
    }, "the control's own error is recorded"


@pytest.mark.parametrize(
    ("floor", "edition"), [("1.55", "2018"), ("1.56", "2021"), ("1.85", "2024")]
)
def test_the_consumer_uses_an_edition_the_floor_reads(
    tmp_path: Path, floor: str, edition: str
) -> None:
    """An older floor gets an older edition.

    Parameters
    ----------
    floor:
        The library's floor.
    edition:
        The consumer's edition.
    """
    subject = Subject(**{**vars(_subject()), "floor": floor})

    write_consumer(tmp_path / "c", subject, _DEFAULT, CONTROL)

    manifest = (tmp_path / "c" / "Cargo.toml").read_text(encoding="utf-8")
    assert f'edition = "{edition}"' in manifest, floor


class _Runtime:
    """A runtime whose every release is the same fake Cargo."""

    packaging = "1.100.1"

    def __init__(self, work: Path, cargo: FakeCargo) -> None:
        """Hold the scratch directory and the fake."""
        self.work = work
        self.fake = cargo

    def install(self, version: str) -> str:
        """Pretend the release is there."""
        return version

    def cargo(self, toolchain: str) -> FakeCargo:
        """Return the fake."""
        return self.fake


def test_a_release_is_chosen_by_identity_not_name(tmp_path: Path) -> None:
    """A library may depend on another version of itself."""
    graph = metadata(
        ("bridge", "1.0.0", "1.70"),
        ("bridge", "2.0.0", "1.70"),
        direct=["bridge 1.0.0"],
    )
    cargo = FakeCargo({"metadata": done(graph)})
    runtime = _Runtime(tmp_path, cargo)

    offer = fetch_published(typ.cast("fc_check.Runtime", runtime), "bridge@1.0.0", 0)

    assert offer.package.version == "1.0.0", "the requested release"


@pytest.mark.parametrize(
    "member", ["b-1.0.0/../a-1.0.0/src/lib.rs", "/etc/x", "a-1.0.0/src/lib.rs"]
)
def test_an_archive_cannot_write_outside_its_own_tree(
    tmp_path: Path, member: str
) -> None:
    """One candidate cannot replace another's source.

    Parameters
    ----------
    member:
        A path outside the archive's package directory.
    """
    entry = tarfile.TarInfo(member)
    entry.size = 1

    _refused(tmp_path, entry, b"x")


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_an_archive_cannot_carry_a_link(tmp_path: Path, kind: bytes) -> None:
    """A link inside the tree could still lead a later write out of it.

    Parameters
    ----------
    kind:
        A symbolic or hard link.
    """
    entry = tarfile.TarInfo("b-1.0.0/src")
    entry.type = kind
    entry.linkname = "../a-1.0.0/src"

    _refused(tmp_path, entry, b"")


def _refused(tmp_path: Path, entry: tarfile.TarInfo, data: bytes) -> None:
    """Assert that an archive holding *entry* is refused."""
    archive = tmp_path / "b-1.0.0.crate"
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(entry, io.BytesIO(data))

    with pytest.raises(FreshConsumerError, match=r"not a single b-1\.0\.0/ tree"):
        load_candidates(FakeCargo({}), [archive], tmp_path / "repository")


def test_a_canary_missing_from_the_package_fails(tmp_path: Path) -> None:
    """The canary must travel with the version it exercises."""
    with pytest.raises(FreshConsumerError, match=r"package\.include"):
        read_canaries("lib", tmp_path, ["consumer/canary.rs"])


def _candidate() -> Candidate:
    """Return a candidate whose library declares the default selection only."""
    package = package_record(
        {
            "name": "lib",
            "version": "1.0.0",
            "rust_version": "1.94",
            "targets": [{"kind": ["lib"]}],
            "metadata": {
                "df12": {"consumer": {"canary": "c.rs", "no-default-features": False}}
            },
        }
    )
    return Candidate("lib", "1.0.0", "sha256:a", Path("lib"), package)


def _report() -> dict:
    """Return the passing report that candidate would earn."""
    selection = {
        "name": "default",
        "features": [],
        "default_features": True,
        "verdict": "pass",
        "toolchain": "1.94.0",
    }
    library = {
        "name": "lib",
        "sha256": "sha256:a",
        "verdict": "pass",
        "selections": [selection],
    }
    return {
        "schema_version": 1,
        "source": "candidate",
        "verdict": "pass",
        "libraries": [library],
        "archives": [{"name": "lib", "version": "1.0.0", "sha256": "sha256:a"}],
    }


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda _: None, None),
        (lambda r: r.update(source="workspace"), "not a candidate report"),
        (lambda r: r.update(verdict="fail"), "did not pass"),
        (lambda r: r["libraries"][0].update(sha256="x"), "another digest"),
        (lambda r: r.update(libraries=[]), "not both"),
        (
            lambda r: r["libraries"][0]["selections"][0].update(toolchain="1.0.0"),
            "was not checked on Rust",
        ),
    ],
)
def test_admission_compares_the_report_with_the_archives(
    change: cabc.Callable[[dict], None], problem: str | None
) -> None:
    """The comparison is pure: no Cargo, no files.

    Parameters
    ----------
    change:
        How the report is altered.
    problem:
        What the refusal must say, or ``None`` when admitted.
    """
    report = _report()
    change(report)

    problems = admission_problems(report, {"lib": _candidate()})

    if problem is None:
        assert problems == [], "the report covers the archive"
    else:
        assert len(problems) == 1, problems
        assert problem in problems[0], problems
