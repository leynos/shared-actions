"""Boundary tests for the package.py CLI and action environment."""

from __future__ import annotations

import shutil
import sys
import typing as typ

import pytest
import yaml
from _package_payload import deb_entries
from _synthetic_project import PACKAGE_SCRIPT, TARGET
from plumbum import local

from cmd_utils_importer import import_cmd_utils

if typ.TYPE_CHECKING:
    from _synthetic_project import SyntheticProject

run_cmd = import_cmd_utils().run_cmd

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux package payloads and POSIX permissions require a POSIX host",
)


def _run_packaging_script(
    project: SyntheticProject,
    *,
    cli_args: list[str],
    extra_env: dict[str, str],
) -> None:
    """Run package.py as a subprocess with *cli_args* and *extra_env*."""
    env = {
        "INPUT_BIN_NAME": "toy",
        "INPUT_VERSION": "0.1.0",
        "INPUT_TARGET": TARGET,
        "INPUT_FORMATS": "deb",
        "INPUT_BINARY_DIR": "target",
        "INPUT_OUTDIR": "dist",
        "INPUT_CONFIG_PATH": "dist/nfpm.yaml",
        **extra_env,
    }
    with local.cwd(project.root), local.env(**env):
        run_cmd(local["uv"]["run", str(PACKAGE_SCRIPT), *cli_args])


@pytest.mark.skipif(
    shutil.which("nfpm") is None or shutil.which("uv") is None,
    reason="nfpm or uv is not installed",
)
@pytest.mark.parametrize("source", ["cli", "env"])
def test_script_accepts_multiline_additional_files(
    synthetic_project: SyntheticProject, source: str
) -> None:
    """The script CLI and action environment accept multiline mappings."""
    first = synthetic_project.root / "assets" / "toy one.bash"
    second = synthetic_project.root / "assets" / "toy two.bash"
    first.write_text("first\n", encoding="utf-8")
    second.write_text("second\n", encoding="utf-8")
    first.chmod(0o640)
    second.chmod(0o640)
    mapping = "\n".join(
        [
            "assets/toy one.bash|/usr/share/bash-completion/completions/toy-one",
            "assets/toy two.bash|/usr/share/bash-completion/completions/toy-two",
        ]
    )
    if source == "cli":
        cli_args = ["--license", "MIT", "--additional-files", mapping]
        extra_env: dict[str, str] = {}
    else:
        cli_args = []
        extra_env = {"INPUT_ADDITIONAL_FILES": mapping, "INPUT_LICENSE": "MIT"}

    _run_packaging_script(synthetic_project, cli_args=cli_args, extra_env=extra_env)

    config = yaml.safe_load(
        (synthetic_project.root / "dist" / "nfpm.yaml").read_text(encoding="utf-8")
    )
    assert config["license"] == "MIT", "licence input should reach the manifest"

    debs = list((synthetic_project.root / "dist").glob("*.deb"))
    assert len(debs) == 1, f"expected one deb, found {debs}"
    entries = deb_entries(debs[0])
    assert entries["/usr/share/bash-completion/completions/toy-one"][0] == b"first\n", (
        "first mapping should be packaged"
    )
    assert (
        entries["/usr/share/bash-completion/completions/toy-two"][0] == b"second\n"
    ), "second mapping should be packaged"


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("nfpm", "uv", "dpkg-deb")),
    reason="inspecting Debian metadata requires nfpm, uv and dpkg-deb",
)
@pytest.mark.parametrize("licence", ["MIT OR Apache-2.0", ""])
def test_debian_licence_field(
    synthetic_project: SyntheticProject, licence: str
) -> None:
    """Expose the supplied licence in the built Debian package."""
    _run_packaging_script(
        synthetic_project, cli_args=[], extra_env={"INPUT_LICENSE": licence}
    )
    (deb,) = (synthetic_project.root / "dist").glob("*.deb")
    assert run_cmd(local["dpkg-deb"]["--field", str(deb), "License"]).strip() == licence
