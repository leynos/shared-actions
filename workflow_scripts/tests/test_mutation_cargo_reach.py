"""Tests for judging a change-scoped run that found no mutant.

The four fixtures are the ways such a run can be empty: a changed file with
nothing to mutate, only test code changed, a member the filters never reach,
and filters that match nothing at all.
"""

from __future__ import annotations

import json
import shutil
import sys
import typing as typ

import pytest
from plumbum import local

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_cargo as run_cargo
from workflow_scripts import mutation_summarize_cargo as summarize
from workflow_scripts.mutation_cargo_reach import unreached_files

if typ.TYPE_CHECKING:
    from pathlib import Path

if sys.platform == "win32":
    pytestmark = pytest.mark.skip(reason="the fake cargo is a shell script")

_ROOT_LISTING = [{"package": "root", "file": "src/lib.rs"}]


def _workspace(tmp_path: Path, listing: list[dict[str, str]]) -> Path:
    """Create a root-package workspace and a cargo that lists *listing*."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "member/src").mkdir(parents=True)
    (root / "Cargo.toml").write_text(
        '[package]\nname = "root"\n\n[workspace]\nmembers = ["member"]\n',
        encoding="utf-8",
    )
    (root / "member/Cargo.toml").write_text(
        '[package]\nname = "member"\n', encoding="utf-8"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "listing.json").write_text(json.dumps(listing), encoding="utf-8")
    cargo = bin_dir / "cargo"
    # A scoped run finds nothing and writes an empty inventory; a listing
    # prints the whole tree's mutants.
    cargo.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        "  *--list*--file*|*--file*--list*|*--list*--shard*) exit 64 ;;\n"
        f'  *--list*) cat "{bin_dir}/listing.json" ;;\n'
        "  *) mkdir -p mutants.out && echo '[]' > mutants.out/mutants.json ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    cargo.chmod(0o755)
    return root


def _run(tmp_path: Path, root: Path, changed: str) -> None:
    """Run a scoped mutation of *changed* against the fake cargo."""
    with local.cwd(root), local.env(PATH=f"{tmp_path / 'bin'}:{local.env['PATH']}"):
        run_cargo.main(invocation=run_cargo.MutantsInvocation(files=(changed,)))


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param("src/types.rs", id="declarations-only"),
        pytest.param("src/tests.rs", id="test-code-only"),
    ],
)
def test_a_reached_package_with_nothing_to_mutate_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changed: str
) -> None:
    """The filters reach the package, so the empty run is only a notice."""
    root = _workspace(tmp_path, _ROOT_LISTING)

    _run(tmp_path, root, changed)

    assert "::notice::" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("listing", "changed"),
    [
        pytest.param(_ROOT_LISTING, "member/src/lib.rs", id="member-not-reached"),
        pytest.param([], "src/lib.rs", id="filters-match-nothing"),
    ],
)
def test_a_package_the_filters_never_reach_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    listing: list[dict[str, str]],
    changed: str,
) -> None:
    """A wrong filter must not stay green."""
    root = _workspace(tmp_path, listing)

    with pytest.raises(SystemExit) as failure:
        _run(tmp_path, root, changed)

    assert failure.value.code == 1
    assert f"never reach the package of {changed}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("listing_script", "reason"),
    [
        pytest.param("exit 1", "could not list the whole tree", id="listing-fails"),
        pytest.param("echo '{}'", "must be a JSON list", id="not-a-list"),
    ],
)
def test_an_unreadable_listing_fails_the_empty_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    listing_script: str,
    reason: str,
) -> None:
    """An empty run that cannot be judged must not pass."""
    root = _workspace(tmp_path, _ROOT_LISTING)
    cargo = tmp_path / "bin" / "cargo"
    cargo.write_text(
        cargo.read_text(encoding="utf-8").replace(
            f'cat "{tmp_path / "bin"}/listing.json"', listing_script
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as failure:
        _run(tmp_path, root, "src/types.rs")

    assert failure.value.code == 1
    assert reason in capsys.readouterr().out


def _summarise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the summary job's entry point over the downloaded reports."""
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("INPUT_REPORT_ROOT", str(tmp_path / "reports"))
    monkeypatch.setenv("INPUT_ALLOW_NO_MUTANTS", "false")
    _invoke_cyclopts_successfully(summarize.app, [])


def _download(tmp_path: Path, report: Path, slug: str) -> None:
    """Copy a shard's ``mutants.out`` as ``download-artifact`` lays it out."""
    shutil.copytree(report, tmp_path / "reports" / f"mutation-report-{slug}-0")


def test_a_confirmed_empty_run_also_passes_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The summary job accepts zero mutants where the run confirmed it."""
    root = _workspace(tmp_path, _ROOT_LISTING)

    _run(tmp_path, root, "src/types.rs")
    _download(tmp_path, root / "mutants.out", "root")

    _summarise(tmp_path, monkeypatch)


@pytest.mark.parametrize("marked", [(), ("root",)], ids=["none", "one-of-two"])
def test_an_unconfirmed_empty_report_fails_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marked: tuple[str, ...]
) -> None:
    """Every shard report must confirm that zero was expected."""
    for slug in ("root", "extra"):
        report = tmp_path / "reports" / f"mutation-report-{slug}-0"
        report.mkdir(parents=True)
        (report / "mutants.json").write_text("[]", encoding="utf-8")
        if slug in marked:
            (report / summarize.NOTHING_TO_MUTATE).touch()

    with pytest.raises(SystemExit) as failure:
        _summarise(tmp_path, monkeypatch)

    assert failure.value.code == 1


@pytest.mark.parametrize(
    ("glob", "excluded"),
    [
        pytest.param("lib.rs", True, id="file-name-at-any-depth"),
        pytest.param("*.rs", True, id="pattern-at-any-depth"),
        pytest.param("member", True, id="directory-and-its-contents"),
        pytest.param("member/src/*.rs", True, id="whole-path"),
        pytest.param("member/**", True, id="any-depth-below"),
        pytest.param("**/lib.rs", True, id="any-depth-above"),
        pytest.param("member/*.rs", False, id="star-stays-in-one-component"),
        pytest.param("src/*.rs", False, id="anchored-at-the-root"),
    ],
)
def test_excluded_files_are_matched_as_cargo_mutants_matches_them(
    tmp_path: Path, glob: str, *, excluded: bool
) -> None:
    """An excluded change is no reason to fail an empty run."""
    root = _workspace(tmp_path, _ROOT_LISTING)
    invocation = run_cargo.MutantsInvocation(
        files=("member/src/lib.rs",), exclude_globs=(glob,)
    )

    unreached = unreached_files(root, invocation, json.dumps(_ROOT_LISTING))

    assert (unreached == []) is excluded
