"""Ways the check could pass, skip or write where it must not."""

from __future__ import annotations

import sys
import typing as typ
from pathlib import Path

import pytest
from plumbum import local

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_admission import admission_problems
from fc_archives import Candidate, commit_repository
from fc_changes import Verdict, reaches
from fc_changeset import list_changes, pull_request_decision
from fc_declaration import parse_declaration
from fc_metadata import package_record
from fc_model import FreshConsumerError
from fc_summary import summary
from fc_toolchain import Git

if typ.TYPE_CHECKING:
    from fc_toolchain import Cargo


def _git(directory: Path, *arguments: str) -> str:
    """Run Git for a test's own set-up, with a throwaway identity."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@invalid"]
    return local["git"][(*identity, "-C", str(directory), *arguments)]()


def _workspace(root: Path) -> str:
    """Commit a lockfile and a canary, returning the commit."""
    (root / "member").mkdir(parents=True)
    (root / "Cargo.lock").write_text(f"# {root.name}\n", encoding="utf-8")
    (root / "member" / "canary.rs").write_text("fn main() {}", encoding="utf-8")
    _git(root, "init", "--quiet")
    _git(root, "add", "--all")
    _git(root, "commit", "--quiet", "--message=base")
    return _git(root, "rev-parse", "HEAD").strip()


def _platform_library(dependencies: list[dict]) -> dict:
    """Return a library whose default names `bridge/derive`."""
    return {
        "name": "lib",
        "version": "1.0.0",
        "metadata": {
            "df12": {"consumer": {"canary": "c.rs", "no-default-features": False}}
        },
        "features": {
            "default": ["bridge/derive"],
            "bridge": ["dep:extra"],
        },
        "dependencies": [*dependencies, {"name": "extra", "optional": True}],
    }


@pytest.mark.parametrize(
    "dependencies",
    [
        [
            {"name": "bridge", "target": "cfg(unix)"},
            {"name": "bridge", "optional": True, "target": "cfg(windows)"},
        ],
        [{"name": "bridge", "optional": True, "target": "cfg(windows)"}],
    ],
    ids=["required-here-optional-elsewhere", "optional-elsewhere-only"],
)
def test_a_platform_limited_optional_dependency_does_not_cover_its_feature(
    dependencies: list[dict],
) -> None:
    """`bridge/derive` may not turn `bridge` on where the check builds.

    Parameters
    ----------
    dependencies:
        How `bridge` is declared.
    """
    package = package_record(_platform_library(dependencies))

    with pytest.raises(FreshConsumerError, match="bridge"):
        parse_declaration(package)


def test_an_unlimited_optional_dependency_still_covers_its_feature() -> None:
    """With an optional declaration everywhere, `bridge/derive` turns it on."""
    package = package_record(_platform_library([{"name": "bridge", "optional": True}]))

    assert parse_declaration(package) is not None, "the default covers bridge"


def test_a_canary_turned_into_a_link_to_the_lockfile_is_checked(
    tmp_path: Path,
) -> None:
    """The changed entry is the canary, whatever it now points at."""
    base = _workspace(tmp_path)
    canary = tmp_path / "member" / "canary.rs"
    canary.unlink()
    canary.symlink_to("../Cargo.lock")

    changes = list_changes(Git(), tmp_path, base)

    packaged = {canary.resolve()}
    assert [(str(c.path), reaches(c, packaged)) for c in changes or []] == [
        ("member/canary.rs", True)
    ], "the link is not the lockfile"


@pytest.mark.parametrize("error", [OSError, RuntimeError])
def test_a_path_that_cannot_be_inspected_leaves_the_changes_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    """A link loop or unreadable path runs the check instead of crashing."""
    base = _workspace(tmp_path)
    (tmp_path / "member" / "canary.rs").write_text("// changed", encoding="utf-8")
    resolve = Path.resolve

    def refusing(path: Path, *, strict: bool = False) -> Path:
        """Fail for the changed file alone."""
        if path.name == "canary.rs":
            raise error(path)
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", refusing)

    decision = pull_request_decision(
        typ.cast("Cargo", None), Git(), tmp_path / "Cargo.toml", base
    )

    assert decision.verdict is Verdict.UNKNOWN, decision


def test_an_inherited_git_directory_does_not_receive_the_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The candidate commit goes into the candidate repository."""
    other = tmp_path / "other"
    base = _workspace(other)
    candidates = tmp_path / "candidates"
    candidates.mkdir()
    (candidates / "Cargo.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))

    commit_repository(candidates)

    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_WORK_TREE")
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert _git(other, "rev-parse", "HEAD").strip() == base, "left alone"
    listed = _git(candidates, "ls-tree", "--name-only", "HEAD")
    assert listed == "Cargo.toml\n", "committed where the archives are"


def test_an_inherited_git_directory_does_not_hide_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The changes are those of the workspace's repository."""
    workspace, other = tmp_path / "workspace", tmp_path / "other"
    base = _workspace(workspace)
    _workspace(other)
    (workspace / "member" / "canary.rs").write_text("// new", encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))

    changes = list_changes(Git(), workspace, base)

    assert [str(c.path) for c in changes or []] == ["member/canary.rs"], changes


@pytest.mark.parametrize("namespace", ["other-tool", ["a"], 3, None])
def test_another_tools_df12_metadata_is_no_declaration(namespace: object) -> None:
    """Cargo leaves metadata free, so it may not be a table."""
    package = package_record(
        {"name": "lib", "version": "1.0.0", "metadata": {"df12": namespace}}
    )

    assert package.consumer is None, "nothing is declared"
    assert parse_declaration(package) is None, "and nothing fails"


def _candidate(name: str, kind: str, sha256: str) -> Candidate:
    """Return a candidate holding one target of *kind*."""
    package = package_record(
        {"name": name, "version": "1.0.0", "targets": [{"kind": [kind]}]}
    )
    return Candidate(name, "1.0.0", sha256, Path(name), package)


@pytest.mark.parametrize(
    "offered",
    [
        {"tool": "sha256:changed"},
        {},
        {"tool": "sha256:b", "added": "sha256:c"},
    ],
    ids=["replaced", "removed", "added"],
)
def test_a_binary_archive_the_report_never_saw_is_refused(
    offered: dict[str, str],
) -> None:
    """Admission covers every archive, not only the libraries.

    Parameters
    ----------
    offered:
        The binary-only archives in the release directory.
    """
    report = {
        "schema_version": 1,
        "source": "candidate",
        "verdict": "pass",
        "libraries": [],
        "archives": [{"name": "tool", "version": "1.0.0", "sha256": "sha256:b"}],
    }
    candidates = {n: _candidate(n, "bin", d) for n, d in offered.items()}

    problems = admission_problems(report, candidates)

    assert len(problems) == 1, problems
    assert "not the same archive" in problems[0], problems


@pytest.mark.parametrize(
    ("failure", "note"),
    [
        (None, " (built, not run: run = false)"),
        ({"stage": "resolve", "message": "no"}, " (run = false)"),
    ],
    ids=["built", "never-built"],
)
def test_the_summary_claims_a_build_only_when_there_was_one(
    failure: dict | None, note: str
) -> None:
    """A selection that stopped at resolution was not built."""
    selection = {
        "name": "default",
        "verdict": "fail" if failure else "pass",
        "run": False,
        "failure": failure,
        "substitutions": [],
    }
    library = {"name": "lib", "verdict": "pass", "selections": [selection]}

    text = summary({"source": "workspace", "verdict": "pass", "libraries": [library]})

    assert f"  - default: {selection['verdict']}{note}\n" in text + "\n", text
