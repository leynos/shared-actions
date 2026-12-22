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

from fc_archives import (
    commit_repository,
    load_candidates,
    package_workspace,
    release_set,
    workspace_packages,
)
from fc_check import Request, check
from fc_consumer import Subject, check_graph, offenders, resolve, write_consumer
from fc_declaration import parse_declaration
from fc_fixtures import TOO_NEW, build_fixture, host_toolchain
from fc_model import FreshConsumerError
from fc_report import admit

if typ.TYPE_CHECKING:
    from fc_fixtures import Fixture

HOST = host_toolchain()

pytestmark = pytest.mark.skipif(
    HOST is None or HOST.triple < (1, 90, 0) or sys.platform == "win32",
    reason="needs a rustup Cargo that packages a workspace (1.90 or newer)",
)


class Offered(typ.NamedTuple):
    """A packaged candidate workspace, offered as a Git repository."""

    fixture: Fixture
    subject: Subject
    archives: list[Path]


@pytest.fixture
def offered(tmp_path: Path) -> Offered:
    """Package the fixture workspace and describe its `front` library."""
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
        floor=front.package["rust_version"],
        root=front.root,
        declaration=declaration,
        release={name: c.version for name, c in candidates.items()},
        repository=commit_repository(cargo, repository),
    )
    return Offered(fixture, subject, archives)


def _resolve(offered: Offered, subject: Subject, resolver: str, policy: str) -> dict:
    """Write a consumer of *subject* and resolve it."""
    directory = offered.fixture.runtime.work / f"consumer-{resolver}-{policy}"
    write_consumer(
        directory,
        subject,
        subject.declaration.selections[0],
        resolver=resolver,
        policy=policy,
    )
    graph = resolve(offered.fixture.runtime.cargo(HOST.version), directory)
    assert isinstance(graph, dict), graph
    return graph


def test_resolver_2_picks_the_too_new_dependency(offered: Offered) -> None:
    """The offender is named with its requirement and its path."""
    graph = _resolve(offered, offered.subject, "2", "allow")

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
    ]
    assert check_graph(graph, offered.subject) == [], "only candidates substituted"


def test_the_resolver_3_control_avoids_it(offered: Offered) -> None:
    """A rust-version-aware resolution stays within the floor."""
    graph = _resolve(offered, offered.subject, "3", "fallback")

    assert offenders(graph, offered.subject.floor) == []


def test_an_unsubstituted_candidate_is_reported(offered: Offered) -> None:
    """A release-set package that came from anywhere else is a problem."""
    graph = _resolve(offered, offered.subject, "2", "allow")
    release = {**offered.subject.release, "jm5fx-floor": "1.1.0"}
    subject = Subject(**{**vars(offered.subject), "release": release})

    problems = check_graph(graph, subject)

    assert len(problems) == 1, problems
    assert problems[0].startswith("jm5fx-floor 1.1.0 came from registry+")


def test_a_canary_missing_from_the_package_fails(offered: Offered) -> None:
    """The canary must travel with the version it exercises."""
    (offered.subject.root / "consumer" / "canary.rs").unlink()

    with pytest.raises(FreshConsumerError, match=r"package\.include"):
        _resolve(offered, offered.subject, "2", "allow")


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
    offered: Offered, change: typ.Callable[[dict], None], problem: str | None
) -> None:
    """A replay from another archive, feature set or toolchain is refused."""
    report = _report(offered)
    change(report["libraries"][0])

    problems = admit(
        report,
        offered.archives[0].parent,
        offered.fixture.runtime.cargo(HOST.version),
        offered.fixture.runtime.work,
    )

    if problem is None:
        assert problems == []
    else:
        assert len(problems) == 1, problems
        assert problem in problems[0]


def test_a_published_release_without_a_declaration_is_a_warning(
    tmp_path: Path,
) -> None:
    """The weekly registry check reports it without failing."""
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

    assert report["verdict"] == "pass"
    assert [(e["version"], e["verdict"]) for e in report["libraries"]] == [
        ("1.0.0", "warning")
    ]


def test_an_unknown_source_is_refused(tmp_path: Path) -> None:
    """The source selects where packages come from and nothing else."""
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")

    with pytest.raises(FreshConsumerError, match="source must be one of"):
        check(Request("local", fixture.workspace / "Cargo.toml"), fixture.runtime)


def test_a_sibling_is_named_directly_and_substituted(offered: Offered) -> None:
    """The consumer requires the sibling's exact candidate, from the archives."""
    release = offered.subject.release
    subject = Subject(
        **{
            **vars(offered.subject),
            "siblings": (("jm5fx-core", f"={release['jm5fx-core']}"),),
        }
    )

    graph = _resolve(offered, subject, "2", "allow")

    root = graph["resolve"]["root"]
    (node,) = [n for n in graph["resolve"]["nodes"] if n["id"] == root]
    assert sorted(d["name"] for d in node["deps"]) == ["jm5fx_core", "jm5fx_front"]
    assert check_graph(graph, subject) == []


def test_a_library_published_elsewhere_is_never_looked_up(tmp_path: Path) -> None:
    """A private-registry name is not resolved against crates.io."""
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

    assert report["verdict"] == "pass"
    assert [(e["name"], e["verdict"]) for e in report["libraries"]] == [
        ("jm5fx-core", "warning"),
        ("jm5fx-front", "warning"),
    ]
