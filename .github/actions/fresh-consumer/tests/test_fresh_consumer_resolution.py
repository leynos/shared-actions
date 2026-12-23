"""Real Cargo resolution of a consumer against the synthetic registry.

Nothing here compiles: Cargo resolves, and refuses a too-new dependency before
building. Whole builds run in `e2e_fresh_consumer.py`, outside the timed suite.
"""

from __future__ import annotations

import sys
import typing as typ
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_admission import admit
from fc_archives import (
    commit_repository,
    load_candidates,
    package_workspace,
    read_canaries,
    release_set,
)
from fc_check import Request, check
from fc_consumer import resolve
from fc_declaration import parse_declaration
from fc_fixtures import TOO_NEW, build_fixture, host_toolchain
from fc_graph import check_graph, offenders
from fc_manifest import AS_CONSUMER, CONTROL, Subject, write_consumer
from fc_metadata import workspace_packages
from fc_model import FreshConsumerError
from fc_records import Graph

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_fixtures import Fixture
    from fc_manifest import Mode

HOST = host_toolchain()

pytestmark = pytest.mark.skipif(
    HOST is None or HOST.triple < (1, 90, 0) or sys.platform == "win32",
    reason="needs a rustup Cargo that packages a workspace (1.90 or newer)",
)


class Offered(typ.NamedTuple):
    """A packaged candidate workspace, offered as a Git repository.

    Attributes
    ----------
    fixture:
        The registry and workspace.
    subject:
        The `front` library.
    archives:
        The candidate archives.
    """

    fixture: Fixture
    subject: Subject
    archives: list[Path]


@pytest.fixture
def offered(tmp_path: Path) -> Offered:
    """Package the fixture workspace and describe its `front` library.

    Parameters
    ----------
    tmp_path:
        Where to build it.

    Returns
    -------
    Offered
        The candidates and subject.
    """
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")
    cargo = fixture.runtime.cargo(HOST.version)
    manifest = fixture.workspace / "Cargo.toml"
    members = workspace_packages(cargo, manifest, fixture.runtime.work)
    archives = package_workspace(
        cargo, manifest, release_set(members), fixture.runtime.work
    )
    repository = fixture.runtime.work / "candidates"
    candidates = load_candidates(cargo, archives, repository)
    front = candidates["jm5fx-front"]
    declaration = parse_declaration(front.package)
    assert declaration is not None, "the declaration survives packaging"
    subject = Subject(
        name=front.name,
        version=front.version,
        floor=front.package.rust_version,
        declaration=declaration,
        canaries=read_canaries(
            front.name, front.root, (s.canary for s in declaration.selections)
        ),
        release={name: c.version for name, c in candidates.items()},
        repository=commit_repository(repository),
    )
    return Offered(fixture, subject, archives)


def _resolve(offered: Offered, subject: Subject, mode: Mode) -> Graph:
    """Write a consumer of *subject* and resolve it."""
    directory = offered.fixture.runtime.work / f"consumer-{mode.resolver}"
    write_consumer(directory, subject, subject.declaration.selections[0], mode)
    graph = resolve(offered.fixture.runtime.cargo(HOST.version), directory)
    assert isinstance(graph, Graph), graph
    return graph


def test_resolver_2_picks_the_too_new_dependency(offered: Offered) -> None:
    """The offender is named with its requirement and its path.

    Parameters
    ----------
    offered:
        The packaged candidates.
    """
    graph = _resolve(offered, offered.subject, AS_CONSUMER)

    assert offenders(graph, offered.subject.floor) == [
        {
            "name": "jm5fx-floor",
            "version": "1.1.0",
            "rust_version": TOO_NEW,
            "path": [
                "fresh-consumer-canary 0.0.0",
                "jm5fx-front 0.2.0",
                "jm5fx-core 0.2.0",
                "jm5fx-floor 1.1.0",
            ],
        }
    ], "the offender, its floor and its path"
    assert check_graph(graph, offered.subject) == [], "only candidates substituted"


def test_the_resolver_3_control_avoids_it(offered: Offered) -> None:
    """A rust-version-aware resolution stays within the floor.

    Parameters
    ----------
    offered:
        The packaged candidates.
    """
    graph = _resolve(offered, offered.subject, CONTROL)

    assert offenders(graph, offered.subject.floor) == [], "within the floor"


def test_an_unsubstituted_candidate_is_reported(offered: Offered) -> None:
    """A release-set package that came from anywhere else is a problem.

    Parameters
    ----------
    offered:
        The packaged candidates.
    """
    graph = _resolve(offered, offered.subject, AS_CONSUMER)
    release = {**offered.subject.release, "jm5fx-floor": "1.1.0"}
    subject = Subject(**{**vars(offered.subject), "release": release})

    problems = check_graph(graph, subject)

    assert len(problems) == 1, problems
    assert problems[0].startswith("jm5fx-floor 1.1.0 came from registry+"), problems


def _report(offered: Offered) -> dict:
    """Return the passing candidate report the offered archives would earn."""
    cargo = offered.fixture.runtime.cargo(HOST.version)
    candidates = load_candidates(
        cargo, offered.archives, offered.fixture.runtime.work / "evidence"
    )
    return {
        "schema_version": 1,
        "source": "candidate",
        "verdict": "pass",
        "libraries": [
            {
                "name": name,
                "sha256": candidate.sha256,
                "verdict": "pass",
                "selections": [
                    {
                        "name": "default",
                        "features": [],
                        "default_features": True,
                        "verdict": "pass",
                        "toolchain": HOST.version,
                    }
                ],
            }
            for name, candidate in sorted(candidates.items())
        ],
        "archives": [
            {"name": n, "version": c.version, "sha256": c.sha256}
            for n, c in sorted(candidates.items())
        ],
    }


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda _: None, None),
        (lambda lib: lib.update(sha256="sha256:0"), "another digest"),
        (
            lambda lib: lib["selections"][0].update(features=["x"]),
            "other feature selections",
        ),
        (
            lambda lib: lib["selections"][0].update(toolchain="1.0.0"),
            "was not checked on Rust",
        ),
        (lambda lib: lib.update(verdict="fail"), "did not pass"),
    ],
    ids=["matching", "digest", "features", "toolchain", "failed"],
)
def test_admission_binds_the_evidence_to_the_bytes(
    offered: Offered, change: cabc.Callable[[dict], None], problem: str | None
) -> None:
    """A replay from another archive, feature set or toolchain is refused.

    Parameters
    ----------
    offered:
        The packaged candidates.
    change:
        How the report is altered.
    problem:
        What the refusal must say.
    """
    report = _report(offered)
    change(report["libraries"][0])

    problems = admit(
        report,
        offered.archives[0].parent,
        offered.fixture.runtime.cargo(HOST.version),
        offered.fixture.runtime.work,
    )

    if problem is None:
        assert problems == [], "the report covers the archives"
    else:
        assert len(problems) == 1, problems
        assert problem in problems[0], problems


def test_a_published_release_without_a_declaration_is_a_warning(
    tmp_path: Path,
) -> None:
    """The weekly registry check reports it without failing.

    Parameters
    ----------
    tmp_path:
        Holds the fixture.
    """
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")

    report = check(
        Request(
            "registry",
            fixture.workspace / "Cargo.toml",
            packages=("jm5fx-floor@1.0.0",),
        ),
        fixture.runtime,
    )

    assert report["verdict"] == "pass", report
    assert [(e["version"], e["verdict"]) for e in report["libraries"]] == [
        ("1.0.0", "warning")
    ], "undeclared is a warning"


def test_an_unknown_source_is_refused(tmp_path: Path) -> None:
    """The source selects where packages come from and nothing else.

    Parameters
    ----------
    tmp_path:
        Holds the fixture.
    """
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")

    with pytest.raises(FreshConsumerError, match="source must be one of"):
        check(Request("local", fixture.workspace / "Cargo.toml"), fixture.runtime)


def test_a_sibling_is_named_directly_and_substituted(offered: Offered) -> None:
    """The consumer requires the sibling's exact candidate, from the archives.

    Parameters
    ----------
    offered:
        The packaged candidates.
    """
    release = offered.subject.release
    subject = Subject(
        **{
            **vars(offered.subject),
            "siblings": (("jm5fx-core", f"={release['jm5fx-core']}"),),
        }
    )

    graph = _resolve(offered, subject, AS_CONSUMER)

    direct = sorted(graph.packages[i].name for i in graph.nodes[graph.root].direct)
    assert direct == ["jm5fx-core", "jm5fx-front"], "both are named directly"
    assert check_graph(graph, subject) == [], "both come from the candidates"


def test_a_library_published_elsewhere_is_never_looked_up(tmp_path: Path) -> None:
    """A private-registry name is not resolved against crates.io.

    Parameters
    ----------
    tmp_path:
        Holds the fixture.
    """
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")
    for member in ("core", "front"):
        manifest = fixture.workspace / member / "Cargo.toml"
        text = manifest.read_text(encoding="utf-8")
        manifest.write_text(
            text.replace("[package]\n", '[package]\npublish = ["private"]\n'),
            encoding="utf-8",
        )

    report = check(
        Request("registry", fixture.workspace / "Cargo.toml"), fixture.runtime
    )

    assert report["verdict"] == "pass", report
    assert [(e["name"], e["verdict"]) for e in report["libraries"]] == [
        ("jm5fx-core", "warning"),
        ("jm5fx-front", "warning"),
    ], "neither is looked up"
