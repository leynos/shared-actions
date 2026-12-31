"""Compare the release checker and metadata exporter on workspace fixtures."""

from pathlib import Path

import pytest
from plumbum import local
from shared_actions_conftest import REQUIRES_UV

from test_support.plumbum_helpers import run_plumbum_command

pytestmark = REQUIRES_UV
_ACTIONS = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("workspace_version", "tag", "statuses"),
    [
        (" 1.2.3 ", "v1.2.3", (0, 0)),
        (" 1.2.3 ", "v1.2.4", (1, 0)),
        ("   ", "v1.2.3", (1, 1)),
        (None, "v1.2.3", (1, 1)),
    ],
)
def test_inherited_version_consumers(
    tmp_path: Path,
    workspace_version: str | None,
    tag: str,
    statuses: tuple[int, int],
) -> None:
    """Only the checker compares a valid resolved version with the tag."""
    checker_status, export_status = statuses
    if workspace_version is not None:
        (tmp_path / "Cargo.toml").write_text(
            f"[workspace.package]\nversion = {workspace_version!r}\n", encoding="utf-8"
        )
    member = tmp_path / "member"
    member.mkdir()
    (member / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nversion.workspace = true\n', encoding="utf-8"
    )
    for script, expected, key in (
        (
            "ensure-cargo-version/scripts/ensure_cargo_version.py",
            checker_status,
            "crate-version",
        ),
        ("export-cargo-metadata/scripts/read_manifest.py", export_status, "version"),
    ):
        output = tmp_path / key
        result = run_plumbum_command(
            local["uv"]["run", "--script", str(_ACTIONS / script)],
            cwd=member,
            env={
                "GITHUB_WORKSPACE": str(member),
                "GITHUB_REF_NAME": tag,
                "GITHUB_OUTPUT": str(output),
                "INPUT_MANIFESTS": "Cargo.toml",
                "INPUT_FIELDS": "version",
                "INPUT_EXPORT_TO_ENV": "false",
            },
        )
        assert result.returncode == expected, (result.stdout, result.stderr)
        if expected == 0:
            assert f"{key}=1.2.3" in output.read_text(encoding="utf-8").splitlines()
        else:
            assert not output.exists() or not output.read_bytes()
