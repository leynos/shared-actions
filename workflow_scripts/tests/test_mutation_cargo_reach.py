"""Tests for judging a change-scoped run that found no mutant.

The four fixtures are the ways such a run can be empty: a changed file with
nothing to mutate, only test code changed, a member the filters never reach,
and filters that match nothing at all.
"""

from __future__ import annotations

import json
import sys
import typing as typ

import pytest
from plumbum import local

from workflow_scripts import mutation_run_cargo as run_cargo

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
