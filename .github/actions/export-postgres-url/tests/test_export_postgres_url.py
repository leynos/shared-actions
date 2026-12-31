"""Exercise the actual Postgres environment export step."""

from pathlib import Path

import pytest
import yaml

from composite_fragments import (
    ActionContext,
    FragmentEnvironment,
    ambient_env,
    bash_file_path,
    run_step,
)

ACTION = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("url", "valid"),
    [
        ("""postgres://user:$HOME'"/db?x=1&y=%25""", True),
        ("", False),
        ("private\rvalue", False),
        ("private\nvalue", False),
    ],
)
def test_export_url(tmp_path: Path, url: str, *, valid: bool) -> None:
    """Append one literal record or fail without writing or printing the URL."""
    manifest = yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))
    step = manifest["runs"]["steps"][0]
    target = tmp_path / "github env"
    previous = "EARLIER=1\n"
    target.write_text(previous, encoding="utf-8")
    env = {**ambient_env(), "GITHUB_ENV": bash_file_path(target)}
    context = ActionContext({"url": url}, "Linux", "X64", str(ACTION))
    result = run_step(
        step, context, FragmentEnvironment(env, tmp_path, tmp_path), "out"
    )
    assert (result.returncode == 0) is valid
    record = f"POSTGRES_TEST_URL={url}\n" if valid else ""
    assert target.read_text(encoding="utf-8") == previous + record
    assert result.stdout == ""
    expected_error = "" if valid else "::error::url must be a non-empty single line\n"
    assert result.stderr == expected_error
