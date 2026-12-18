"""Exercise packaging allocation and root-validation boundaries."""

from __future__ import annotations

import contextlib
import errno
import shutil
import typing as typ
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPOSITORY = Path(__file__).resolve().parents[4]


def _source_project(source: Path) -> pkg_utils.PackagingProject:
    """Create a tiny source description under the supplied path."""
    source.mkdir(parents=True)
    return pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
    )


@pytest.mark.parametrize("parent_kind", ["self", "descendant", "symlink"])
def test_packaging_scope_rejects_allocation_inside_source_before_mkdir(
    tmp_path: Path, parent_kind: str
) -> None:
    """Resolved source aliases cannot become allocation parents.

    Parameters
    ----------
    tmp_path : Path
        Temporary location for the tiny source tree.
    parent_kind : str
        Direct source, missing descendant, or external symlink into source.
    """
    project = _source_project(tmp_path / "sample")
    if parent_kind == "self":
        owned_parent = project.project_dir
        missing_path = None
    elif parent_kind == "descendant":
        owned_parent = project.project_dir / "missing-parent"
        missing_path = owned_parent
    else:
        owned_parent = tmp_path / "source-alias"
        missing_path = project.project_dir / "symlink-target"
        try:
            owned_parent.symlink_to(missing_path, target_is_directory=True)
        except OSError as exc:
            if exc.errno not in {
                errno.EPERM,
                errno.EACCES,
                errno.ENOSYS,
                errno.ENOTSUP,
            }:
                raise
            pytest.skip(f"directory symlinks are unavailable: {exc}")

    with (
        pytest.raises(ValueError, match="owned packaging parent must be outside"),
        pkg_utils.packaging_project_scope(project, owned_parent, inherited_target=None),
    ):
        pytest.fail("An allocation inside source files must be rejected")

    if missing_path is not None:
        assert not missing_path.exists(), "Rejection must precede parent creation"


def test_packaging_scope_accepts_project_relative_sibling_parent(
    tmp_path: Path,
) -> None:
    """A relative sibling scope remains valid and is removed by its owner.

    Parameters
    ----------
    tmp_path : Path
        Unique name used beneath the repository's non-temporary target tree.
    """
    scope_root = (
        REPOSITORY
        / "target"
        / "pytest-integration"
        / "packaging-boundaries"
        / tmp_path.name
    )
    source = _source_project(scope_root / "sample")
    owned_parent = Path("..") / "build-scopes"
    expected_parent = source.project_dir / owned_parent
    try:
        with pkg_utils.packaging_project_scope(
            source, owned_parent, inherited_target=None
        ) as clone:
            assert expected_parent.is_dir(), "Sibling allocation parent must be created"
            assert clone.project_dir.is_dir(), (
                "The scope must yield its owned source clone"
            )
            assert clone.project_dir.parent.parent == expected_parent.resolve(), (
                "Relative sibling allocation must use the source's parent directory"
            )
        assert not clone.project_dir.exists(), "Scope exit must remove its source clone"
    finally:
        shutil.rmtree(scope_root, ignore_errors=True)


def test_package_resolution_fails_before_deletion_or_nfpm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invalid roots fail before old package removal or tool provisioning.

    Parameters
    ----------
    tmp_path : Path
        Tiny project directory containing an existing package to preserve.
    monkeypatch : pytest.MonkeyPatch
        Replaces provisioning and command boundaries with fail-fast observers.
    """
    project = _source_project(tmp_path / "sample")
    dist = project.project_dir / "dist"
    dist.mkdir()
    prior = dist / f"{pkg_utils.DEFAULT_CONFIG.name}_old.deb"
    prior.write_bytes(b"previous result")
    build = pkg_utils.BuildArtefacts(
        target="test-target", man_page=project.project_dir / "manual.1"
    )

    @contextlib.contextmanager
    def forbidden_nfpm(
        _project_dir: Path, _version: str | cabc.Callable[[], str]
    ) -> cabc.Iterator[Path]:
        """Fail if invalid or empty package requests provision a tool."""
        pytest.fail("nFPM must not be provisioned before root validation")
        yield tmp_path / "unreachable"

    monkeypatch.setattr(pkg_utils, "ensure_nfpm", forbidden_nfpm)
    monkeypatch.setattr(
        pkg_utils,
        "_run_package_child",
        lambda *_args, **_kwargs: pytest.fail("No child command is expected"),
    )

    assert (
        pkg_utils.package_project(
            project,
            build,
            environment=pkg_utils.PackagingEnvironment({}, lambda _name: None),
            request=pkg_utils.PackagingRequest(formats=("", "  ")),
        )
        == {}
    ), "An empty format request must remain a no-op without a frozen root"
    with pytest.raises(ValueError, match="before resolving their target root"):
        pkg_utils.package_project(
            project,
            build,
            environment=pkg_utils.PackagingEnvironment({}, lambda _name: None),
            request=pkg_utils.PackagingRequest(formats=("deb",)),
        )
    assert prior.read_bytes() == b"previous result", (
        "Root validation must precede deletion of previous packages"
    )
