"""Bounded target/environment contracts requiring no build or package tools.

Importing the existing utility may probe Podman availability; no property
requires a successful runtime probe or launches a build/package child.
"""

from __future__ import annotations

import types
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPOSITORY = Path(__file__).resolve().parents[4]
PROPERTY_CASES = settings(max_examples=40, derandomize=True, database=None)
PATH_PARTS = st.lists(
    st.from_regex(r"node-[a-z0-9]{1,8}", fullmatch=True), min_size=1, max_size=3
)
ENVIRONMENT = st.dictionaries(
    st.one_of(
        st.sampled_from(
            [
                "RUSTC_WRAPPER",
                "RUSTDOC",
                "CARGO_HOME",
                "CARGO_TARGET_DIR",
                "CROSS_CONTAINER_ENGINE",
                "COLLIDING_CONTROL",
            ]
        ),
        st.from_regex(r"[A-Z][A-Z0-9_]{0,12}", fullmatch=True),
    ),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 /:._-", max_size=32),
    max_size=12,
)


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_relative_target_resolution_tracks_cargo_project(parts: list[str]) -> None:
    """Every generated relative target follows Cargo's cwd when that project moves."""
    relative = Path("..", "relative-build", *parts)
    project = REPOSITORY / "target" / "property-project"
    first = pkg_utils._effective_target_root(project, str(relative))
    moved_project = project.parent / "moved-project"
    moved = pkg_utils._effective_target_root(moved_project, str(relative))
    assert first == project / relative, "Relative targets must follow Cargo cwd"
    assert moved == moved_project / relative, "Moving Cargo cwd must move its target"


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_absolute_target_resolution_ignores_project_location(parts: list[str]) -> None:
    """An inherited absolute target remains identical across generated projects."""
    root = REPOSITORY / "target" / "property-shared" / Path(*parts)
    assert pkg_utils._effective_target_root(REPOSITORY, str(root)) == root, (
        "Absolute targets must retain their root"
    )
    assert (
        pkg_utils._effective_target_root(REPOSITORY / "elsewhere", str(root)) == root
    ), "Moving Cargo cwd must retain absolute roots"


@pytest.mark.parametrize("inherited", [None, ""], ids=["unset", "empty"])
def test_default_target_is_owned_by_the_fresh_project(inherited: str | None) -> None:
    """Absent overrides select a deterministic child of the fresh owned source."""
    project = REPOSITORY / "target" / "fresh-project"
    assert pkg_utils._effective_target_root(project, inherited) == project / "target", (
        "Default output must be project/target"
    )


@PROPERTY_CASES
@given(
    drive=st.sampled_from("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    parts=PATH_PARTS,
)
def test_generated_drive_relative_target_is_rejected(
    drive: str, parts: list[str]
) -> None:
    """Per-drive relative roots cannot silently inherit Windows drive cwd state."""
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        pkg_utils._effective_target_root(REPOSITORY, drive + ":" + "/".join(parts))


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_generated_temporary_target_is_rejected(parts: list[str]) -> None:
    """The resolved /tmp boundary applies to all generated descendant spellings."""
    root = Path("/") / "tmp" / Path(*parts)
    with pytest.raises(
        ValueError, match="integration Cargo target must be outside /tmp"
    ):
        pkg_utils._validate_target_root(
            pkg_utils._effective_target_root(REPOSITORY, str(root))
        )


@pytest.mark.parametrize("inherited", [None, "", "relative-output"])
def test_lexical_target_calculation_avoids_filesystem_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inherited: str | None
) -> None:
    """Explicit path calculation neither resolves symlinks nor creates directories."""
    project = tmp_path / "not-created"
    before = tuple(tmp_path.iterdir())
    resolved: list[Path] = []

    def record_resolution(path: Path, *_args: object, **_kwargs: object) -> Path:
        """Record forbidden filesystem resolution without consulting the filesystem."""
        resolved.append(path)
        return path

    with monkeypatch.context() as paths:
        paths.setattr(Path, "resolve", record_resolution)
        first = pkg_utils._effective_target_root(project, inherited)
        second = pkg_utils._effective_target_root(project, inherited)
    expected = project / (inherited or "target")
    assert first == second == expected, "Pure calculation must preserve Cargo cwd"
    assert resolved == [], "Pure calculation must avoid filesystem resolution"
    assert tuple(tmp_path.iterdir()) == before, "Path queries must not allocate outputs"


@PROPERTY_CASES
@given(
    plumbum_environment=ENVIRONMENT,
    process_environment=ENVIRONMENT,
    engine=st.sampled_from([None, "podman", "docker"]),
)
def test_child_environment_precedence_preserves_both_inputs(
    plumbum_environment: dict[str, str],
    process_environment: dict[str, str],
    engine: str | None,
) -> None:
    """Process controls beat snapshots; only explicit child controls override them."""
    plumbum_before = plumbum_environment.copy()
    process_before = process_environment.copy()
    root = REPOSITORY / "target" / "frozen-target"
    child = pkg_utils._build_child_environment(
        root, plumbum_environment, process_environment, container_engine=engine
    )
    inherited_keys = set(plumbum_before) | set(process_before)
    overridden = {"CARGO_TARGET_DIR"}
    if engine is not None:
        overridden.add("CROSS_CONTAINER_ENGINE")
        assert child["CROSS_CONTAINER_ENGINE"] == engine, (
            "Explicit engine override must reach child"
        )
    for key in inherited_keys - overridden:
        expected = process_before[key] if key in process_before else plumbum_before[key]
        assert child[key] == expected, (
            f"Process control {key} must win snapshot conflicts"
        )
    assert child["CARGO_TARGET_DIR"] == str(root), "Frozen target must reach the child"
    assert set(child) == inherited_keys | overridden, (
        "Child keys must preserve captured controls"
    )
    assert plumbum_environment == plumbum_before, "Plumbum input must remain unchanged"
    assert process_environment == process_before, "Process input must remain unchanged"


@pytest.mark.parametrize("engine", [None, "podman"])
def test_child_overrides_have_priority_over_colliding_inherited_controls(
    engine: str | None,
) -> None:
    """Known collisions retain admission and enforce only explicit target/engine."""
    snapshot = {
        "CARGO_TARGET_DIR": "snapshot-target",
        "CROSS_CONTAINER_ENGINE": "snapshot-engine",
        "RUSTC_WRAPPER": "snapshot-wrapper",
    }
    process = {
        "CARGO_TARGET_DIR": "process-target",
        "CROSS_CONTAINER_ENGINE": "process-engine",
        "RUSTC_WRAPPER": "managed-admission",
        "RUSTDOC": "managed-docs",
    }
    before = snapshot.copy(), process.copy()
    root = REPOSITORY / "target" / "frozen-target"
    child = pkg_utils._build_child_environment(
        root, snapshot, process, container_engine=engine
    )
    assert child["CARGO_TARGET_DIR"] == str(root), (
        "Frozen root must override inherited targets"
    )
    assert child["CROSS_CONTAINER_ENGINE"] == (
        "process-engine" if engine is None else engine
    ), "Engine must follow explicit-override precedence"
    assert child["RUSTC_WRAPPER"] == "managed-admission", (
        "Managed rustc wrapper must be retained"
    )
    assert child["RUSTDOC"] == "managed-docs", (
        "Managed rustdoc wrapper must be retained"
    )
    assert (snapshot, process) == before, "Both captured inputs must remain unchanged"


def test_permission_setup_uses_the_frozen_external_binary(tmp_path: Path) -> None:
    """Permission setup finds real outputs even when the clone has no target dir."""
    project_dir = tmp_path / "cloned-project"
    project_dir.mkdir()
    target_root = tmp_path / "external-target"
    config = pkg_utils.DEFAULT_CONFIG
    build = pkg_utils.BuildArtefacts(
        target=pkg_utils.DEFAULT_TARGET, man_page=target_root / "generated-man.1"
    )
    project = pkg_utils.PackagingProject(
        project_dir=project_dir,
        build_script=project_dir / "build.py",
        package_script=project_dir / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
        target_root=target_root,
    )
    binary = target_root / build.target / "release" / config.bin_name
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"built executable")

    selected = pkg_utils._built_binary_path(project, build, config)

    assert selected == binary, "Binary lookup must use the frozen root"
    assert selected.read_bytes() == b"built executable", (
        "Lookup must retain the built executable"
    )
    assert not (project_dir / "target").exists(), (
        "Lookup must not create clone-local targets"
    )


@pytest.fixture
def source_project(tmp_path: Path) -> pkg_utils.PackagingProject:
    """Describe tiny source files; no compiler ever consumes this unit fixture."""
    source = tmp_path / "sample"
    source.mkdir()
    (source / "Cargo.toml").write_text('[package]\nname = "sample"\n', encoding="utf-8")
    return pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
    )


def test_packaging_scope_owns_sources_and_project_relative_outputs(
    source_project: pkg_utils.PackagingProject,
) -> None:
    """Relative targets stay with the clone and only that fresh scope is removed."""
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target="../relative-target"
    ) as cloned:
        root = pkg_utils._project_target_root(cloned)
        assert root == cloned.project_dir / ".." / "relative-target", (
            "Relative output must follow cloned Cargo cwd"
        )
        assert not root.resolve().is_relative_to(Path("/") / "tmp"), (
            "Owned build output must remain outside /tmp"
        )
        root.mkdir()
        marker = root / "build-output"
        marker.write_text("owned", encoding="utf-8")
        assert (cloned.project_dir / "Cargo.toml").is_file(), (
            "The owned clone must retain source files"
        )
    assert not cloned.project_dir.exists(), "Scope exit must remove owned clone sources"
    assert not marker.exists(), "Scope exit must remove owned build outputs"
    assert source_project.project_dir.is_dir(), (
        "Scope exit must retain the borrowed source"
    )


def _simulate_failed_borrowed_build(actual: Path, expected: Path) -> None:
    """Check the borrowed target before simulating a build failure inside its scope."""
    assert actual.resolve() == expected.resolve(), (
        "Failure must occur with the borrowed target"
    )
    message = "simulated build failure"
    raise RuntimeError(message)


@pytest.mark.parametrize(
    "relative", [False, True], ids=["absolute", "escaping-relative"]
)
def test_packaging_scope_keeps_borrowed_external_target_on_failure(
    source_project: pkg_utils.PackagingProject, *, relative: bool
) -> None:
    """Failure cleanup removes fresh sources while borrowed target outputs survive."""
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target=None
    ) as sibling:
        borrowed = pkg_utils._project_target_root(sibling)
        borrowed.mkdir()
        marker = borrowed / "keep-output"
        marker.write_text("borrowed", encoding="utf-8")
        inherited = (
            "../../"
            + sibling.project_dir.parent.name
            + "/"
            + sibling.project_dir.name
            + "/target"
            if relative
            else str(borrowed)
        )
        with (
            pytest.raises(RuntimeError, match="simulated build failure"),
            pkg_utils.packaging_project_scope(
                source_project, parent, inherited_target=inherited
            ) as cloned,
        ):
            _simulate_failed_borrowed_build(
                pkg_utils._project_target_root(cloned), borrowed
            )
        assert not cloned.project_dir.exists(), "Failure unwind must remove fresh clone"
        assert marker.read_text(encoding="utf-8") == "borrowed", (
            "Failure unwind must retain borrowed output"
        )


def test_packaging_scope_anchors_relative_parent_to_project(
    source_project: pkg_utils.PackagingProject,
) -> None:
    """Relative allocation uses the validated project path without changing cwd."""
    cwd = Path.cwd()
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target=None
    ) as owner:
        relative_parent = Path("..") / (
            "relative-parent-" + owner.project_dir.parent.name
        )
        expected_parent = owner.project_dir / relative_parent
        assert expected_parent.resolve() != (cwd / relative_parent).resolve(), (
            "Project-relative parent must differ from process cwd"
        )
        with pkg_utils.packaging_project_scope(
            owner, relative_parent, inherited_target=None
        ) as cloned:
            assert (
                cloned.project_dir.parent.parent.resolve() == expected_parent.resolve()
            ), "Allocation must use its validated project parent"
            assert (cloned.project_dir / "Cargo.toml").is_file(), (
                "The nested clone must retain source files"
            )
            assert (
                pkg_utils._project_target_root(cloned) == cloned.project_dir / "target"
            ), "Default output must be clone/target"
        assert not cloned.project_dir.exists(), (
            "Inner scope exit must remove nested clone"
        )
        assert (owner.project_dir / "Cargo.toml").is_file(), (
            "Inner cleanup must retain outer-owned source"
        )
    assert not expected_parent.exists(), (
        "Outer cleanup must remove its nested allocation"
    )
    assert Path.cwd() == cwd, "Allocation must preserve process cwd"


def test_coerce_optional_path_uses_default_for_blank_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank optional input retains the supplied default without parent mutation."""
    monkeypatch.setattr(
        pkg_utils.packaging_script,
        "os",
        types.SimpleNamespace(environ={"INPUT_BINARY_DIR": ""}),
    )
    result = pkg_utils.packaging_script._coerce_optional_path(
        Path("target"), "INPUT_BINARY_DIR", fallback=Path("target")
    )
    assert result == Path("target"), "Blank input must preserve the default target"
