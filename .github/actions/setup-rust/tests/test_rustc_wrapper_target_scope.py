"""Exercise Cargo target path selection and fixture cleanup boundaries."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from _rustc_wrapper_scoping_test_support import (
    ENVIRONMENT,
    PATH_PARTS,
    PROPERTY_CASES,
    REPOSITORY,
    _build,
    _build_target_scope,
    _host_target,
    _relative_path_from,
    _resolve_target_root,
    _simulate_failed_borrowed_build,
    _simulate_partial_build_failure,
    _workspace_environment,
)
from _rustc_wrapper_scoping_test_support import (
    project as project,
)
from hypothesis import given
from hypothesis import strategies as st


@pytest.mark.parametrize("inherited", [None, ""], ids=["unset", "empty"])
def test_owned_target_is_removed_after_build_scope(
    project: Path, inherited: str | None
) -> None:
    """Only a target root allocated by this fixture is removed on scope exit.

    Parameters
    ----------
    project : pathlib.Path
        Minimal crate whose parent owns temporary target directories.
    inherited : str or None
        Empty or absent values select an owned per-build target directory.
    """
    with _build_target_scope(project, inherited) as first:
        (first / "built-output").write_text("first", encoding="utf-8")
    assert not first.exists(), "an owned target directory must be cleaned on exit"
    with _build_target_scope(project, inherited) as second:
        assert second != first, "a later scope must allocate a fresh target root"
        (second / "built-output").write_text("second", encoding="utf-8")
    assert not second.exists(), "the second owned target directory must be cleaned"


@pytest.mark.parametrize(
    "relative", [False, True], ids=["absolute", "escaping-relative"]
)
def test_build_failure_preserves_borrowed_and_sibling_outputs(
    project: Path, *, relative: bool
) -> None:
    """An unwound failed build leaves borrowed data and removes owned partial data.

    Parameters
    ----------
    project : pathlib.Path
        Temporary crate used to resolve owned and borrowed target roots.
    relative : bool
        Whether the borrowed target is selected with a crate-relative path.
    """
    owner_project = project.parent / "borrowed-owner-project"
    with _build_target_scope(owner_project, None) as sibling:
        marker = sibling / "another-build"
        marker.write_text("preserve", encoding="utf-8")
        inherited = _relative_path_from(project, sibling) if relative else sibling
        with (
            pytest.raises(RuntimeError, match="simulated build failure") as failure,
            _build_target_scope(project, str(inherited)) as borrowed,
        ):
            _simulate_failed_borrowed_build(borrowed, sibling)
        assert str(failure.value) == "simulated build failure", (
            "borrowed failure should preserve the simulated build error"
        )
        assert marker.read_text(encoding="utf-8") == "preserve", (
            "failed borrowing must retain the sibling build's output"
        )
        with (
            pytest.raises(RuntimeError, match="simulated build failure") as failure,
            _build_target_scope(project, None) as owned,
        ):
            _simulate_partial_build_failure(owned)
        assert str(failure.value) == "simulated build failure", (
            "owned failure should preserve the simulated build error"
        )
        assert not owned.exists(), (
            "failed owned builds must remove their partial target directory"
        )
        assert marker.read_text(encoding="utf-8") == "preserve", (
            "owned cleanup must not remove a sibling build's output"
        )


@pytest.mark.parametrize("target", ["D:build", "C:", "z:relative/path"])
def test_drive_relative_target_is_rejected(target: str) -> None:
    """The shared resolver rejects paths tied to a Windows per-drive cwd.

    Parameters
    ----------
    target : str
        Drive-relative spelling to reject.
    """
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        _resolve_target_root(
            Path("/workspace/crate"), target, Path("/workspace/target")
        )


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (None, Path("/workspace/fallback")),
        ("", Path("/workspace/fallback")),
        ("build", Path("/workspace/crate/build")),
        ("../build", Path("/workspace/crate/../build")),
        ("D:/build", Path("/workspace/crate") / Path("D:/build")),
        ("/build", Path("/build")),
    ],
    ids=[
        "unset",
        "empty",
        "relative",
        "escaping-relative",
        "non-rooted-drive",
        "absolute",
    ],
)
def test_ordinary_target_shapes_are_preserved(
    target: str | None, expected: Path
) -> None:
    """Ordinary, unset and empty values return the expected target root.

    Parameters
    ----------
    target : str or None
        Optional inherited target value. Empty and missing values use fallback.
    expected : pathlib.Path
        Root resolved from the inherited value or fallback.
    """
    project = Path("/workspace/crate")
    fallback = Path("/workspace/fallback")
    assert _resolve_target_root(project, target, fallback) == expected, (
        "The resolver must return the selected ordinary target path"
    )


def test_target_resolver_rejects_symlink_into_tmp(project: Path) -> None:
    """The shared resolved-path check rejects a target linked into /tmp.

    Parameters
    ----------
    project : pathlib.Path
        Temporary crate directory in which to create the symlink.
    """
    link = project / "temporary-link"
    link.symlink_to(Path("/") / "tmp", target_is_directory=True)
    with pytest.raises(
        ValueError, match="integration Cargo target must be outside /tmp"
    ):
        _resolve_target_root(project, "temporary-link/output", project / "fallback")


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_relative_target_property_uses_project_not_pytest_cwd(parts: list[str]) -> None:
    """A relative inherited target follows Cargo's project when it moves.

    Parameters
    ----------
    parts : list of str
        Generated path components appended to a relative target.
    """
    project = REPOSITORY / "target" / "property-project"
    relative = Path("..", "relative-build", *parts)
    first = _resolve_target_root(project, str(relative), project / "unused")
    moved_project = project.parent / "moved-project"
    moved = _resolve_target_root(moved_project, str(relative), project / "unused")
    assert first == project / relative, "relative targets must begin at Cargo's cwd"
    assert moved == moved_project / relative, (
        "moving the crate must move its relative target"
    )


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_absolute_target_property_is_independent_of_project(parts: list[str]) -> None:
    """An absolute target is unchanged when the Cargo project moves.

    Parameters
    ----------
    parts : list of str
        Generated suffix components beneath a shared absolute target root.
    """
    root = REPOSITORY / "target" / "property-shared" / Path(*parts)
    project = REPOSITORY / "property-project"
    assert _resolve_target_root(project, str(root), project / "unused") == root, (
        "absolute target must remain selected at the original project"
    )
    assert (
        _resolve_target_root(project / "moved", str(root), project / "unused") == root
    ), "absolute target must remain independent of a moved project"


@PROPERTY_CASES
@given(
    drive=st.sampled_from("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    parts=PATH_PARTS,
)
def test_generated_drive_relative_targets_are_rejected(
    drive: str, parts: list[str]
) -> None:
    """Generated Windows drive-relative spellings are rejected on every host.

    Parameters
    ----------
    drive : str
        Generated drive letter without a root separator.
    parts : list of str
        Generated path components following the drive prefix.
    """
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        _resolve_target_root(
            REPOSITORY,
            drive + ":" + "/".join(parts),
            REPOSITORY,
        )


@PROPERTY_CASES
@given(parts=PATH_PARTS)
def test_generated_temporary_targets_are_rejected(parts: list[str]) -> None:
    """Every generated descendant of /tmp is rejected as a build target.

    Parameters
    ----------
    parts : list of str
        Generated path components beneath the temporary directory.
    """
    root = Path("/") / "tmp" / Path(*parts)
    with pytest.raises(
        ValueError, match="integration Cargo target must be outside /tmp"
    ):
        _resolve_target_root(
            REPOSITORY,
            str(root),
            REPOSITORY,
        )


@PROPERTY_CASES
@given(inherited=ENVIRONMENT)
def test_workspace_environment_property_preserves_borrowed_mapping(
    inherited: dict[str, str],
) -> None:
    """Generated child mappings alter only workspace observation controls.

    Parameters
    ----------
    inherited : dict of str to str
        Generated environment settings, including arbitrary collisions with
        the two workspace wrapper controls.
    """
    before = inherited.copy()
    spy = Path("workspace-spy.sh")
    child = _workspace_environment(inherited, spy)

    assert child["INHERITED_WORKSPACE_WRAPPER"] == before.get(
        "RUSTC_WORKSPACE_WRAPPER", ""
    ), "an inherited workspace wrapper must remain the delegate"
    assert child["RUSTC_WORKSPACE_WRAPPER"] == str(spy), (
        "the child workspace wrapper must be the observer"
    )
    retained = set(before) - {"INHERITED_WORKSPACE_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"}
    assert {key: child[key] for key in retained} == {
        key: before[key] for key in retained
    }, "unrelated Cargo environment settings must retain their values"
    assert set(child) == set(before) | {
        "INHERITED_WORKSPACE_WRAPPER",
        "RUSTC_WORKSPACE_WRAPPER",
    }, "only the workspace observation controls may be added"
    assert inherited == before, (
        "building child settings must not mutate the caller mapping"
    )


@pytest.mark.parametrize(
    "target_kind",
    ["absolute", "relative", "default", "host-target"],
    ids=["absolute", "relative", "default", "host-target"],
)
def test_cargo_build_uses_the_selected_target(
    project: Path, *, target_kind: str
) -> None:
    """Cargo's artifact report locates outputs under inherited target selection.

    Parameters
    ----------
    project : pathlib.Path
        Minimal crate used for the real Cargo compilation.
    target_kind : str
        Absolute, crate-relative, default or explicit host-triple layout to test.
    """
    selected = _selected_target(project, target_kind)
    inherited = {
        **os.environ,
        "CARGO_TARGET_DIR": str(selected),
    }
    if target_kind == "host-target":
        inherited["CARGO_BUILD_TARGET"] = _host_target()
    elif target_kind == "default":
        inherited.pop("CARGO_BUILD_TARGET", None)
    observation = _build(project, scoped=False, inherited=inherited)

    expected_root = selected if selected.is_absolute() else project / selected
    expected_artifact_root = expected_root
    if target_kind == "host-target":
        expected_artifact_root /= _host_target()
        expected_artifact_root /= "debug"
    elif target_kind == "default":
        expected_artifact_root /= "debug"
    elif observation.cargo_build_target is not None:
        expected_artifact_root /= observation.cargo_build_target
    assert observation.target_root == expected_root, (
        "Cargo target root must be resolved from its invocation directory"
    )
    if target_kind in {"default", "host-target"}:
        assert observation.executable.parent == expected_artifact_root, (
            "Cargo artifact must use the exact default or host-specific debug layout"
        )
    else:
        assert observation.executable.is_relative_to(expected_artifact_root), (
            "Cargo artifact must remain beneath its inherited target root"
        )
    assert observation.executable_was_file, (
        f"Cargo must produce its reported executable at {observation.executable}"
    )
    assert inherited["CARGO_TARGET_DIR"] == str(selected), (
        "using a build target must not rewrite the inherited selection"
    )


def _selected_target(project: Path, target_kind: str) -> Path:
    """Select an absolute, crate-relative or host-triple target root."""
    if target_kind in {"absolute", "default", "host-target"}:
        return project.parent / f"selected-{target_kind}-target"
    if target_kind == "relative":
        return Path("relative-build")
    return project.parent / "selected-host-target"
