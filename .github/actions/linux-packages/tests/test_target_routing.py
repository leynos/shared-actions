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
    """Every generated relative target follows Cargo's cwd when that project moves.

    Parameters
    ----------
    parts : list[str]
        Generated safe path components appended to a parent-relative target.
    """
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
    """An inherited absolute target remains identical across generated projects.

    Parameters
    ----------
    parts : list[str]
        Generated components below the shared absolute target root.
    """
    root = REPOSITORY / "target" / "property-shared" / Path(*parts)
    assert pkg_utils._effective_target_root(REPOSITORY, str(root)) == root, (
        "Absolute targets must retain their root"
    )
    assert (
        pkg_utils._effective_target_root(REPOSITORY / "elsewhere", str(root)) == root
    ), "Moving Cargo cwd must retain absolute roots"


@pytest.mark.parametrize("inherited", [None, ""], ids=["unset", "empty"])
def test_default_target_is_owned_by_the_fresh_project(inherited: str | None) -> None:
    """Absent overrides select a deterministic child of the fresh owned source.

    Parameters
    ----------
    inherited : str or None
        Empty or absent Cargo target override, both selecting project/target.
    """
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
    """Per-drive relative roots cannot silently inherit Windows drive cwd state.

    Parameters
    ----------
    drive : str
        Generated Windows drive letter with no absolute path separator.
    parts : list[str]
        Safe path components following the drive-relative prefix.
    """
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        pkg_utils._effective_target_root(REPOSITORY, drive + ":" + "/".join(parts))


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_generated_temporary_target_is_rejected(parts: list[str]) -> None:
    """The resolved /tmp boundary applies to all generated descendant spellings.

    Parameters
    ----------
    parts : list[str]
        Generated descendant components beneath the rejected temporary root.
    """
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
    """Explicit path calculation neither resolves symlinks nor creates directories.

    Parameters
    ----------
    tmp_path : Path
        Existing temporary directory used to observe unintended allocations.
    monkeypatch : pytest.MonkeyPatch
        Scoped replacement recording any filesystem path resolution.
    inherited : str or None
        Absent, empty or relative Cargo target input.
    """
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
    """Process controls beat snapshots with explicit child controls applied last.

    Parameters
    ----------
    plumbum_environment : dict[str, str]
        Generated command-provider environment snapshot.
    process_environment : dict[str, str]
        Generated captured process values, winning snapshot collisions.
    engine : str or None
        Optional child-only container selection, overriding both inputs.
    """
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
    """Known collisions retain admission and enforce only explicit target/engine.

    Parameters
    ----------
    engine : str or None
        Explicit Podman override or inherited container-engine selection.
    """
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
    """Permission setup finds real outputs even when the clone has no target dir.

    Parameters
    ----------
    tmp_path : Path
        Temporary source and borrowed target locations containing a fake binary.
    """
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


def test_coerce_optional_path_uses_default_for_blank_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank optional input retains the supplied default without parent mutation.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Scoped module-local environment double for the optional package input.
    """
    monkeypatch.setattr(
        pkg_utils.packaging_script,
        "os",
        types.SimpleNamespace(environ={"INPUT_BINARY_DIR": ""}),
    )
    result = pkg_utils.packaging_script._coerce_optional_path(
        Path("target"), "INPUT_BINARY_DIR", fallback=Path("target")
    )
    assert result == Path("target"), "Blank input must preserve the default target"
