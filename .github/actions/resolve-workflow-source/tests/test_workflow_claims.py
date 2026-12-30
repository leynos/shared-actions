"""Check the workflow source fragment with synthetic offline claims."""

import base64
import json
from pathlib import Path

import pytest
import yaml

from composite_fragments import (
    ActionContext,
    FragmentEnvironment,
    ambient_env,
    parse_outputs,
    require_posix_host,
    run_step,
)

ACTION = Path(__file__).resolve().parents[1]
WORKFLOW = "owner/repo/.github/workflows/build.yml@"
SHA = "abcdef0123" * 4


@pytest.mark.parametrize(
    ("ref", "sha", "error"),
    [
        (WORKFLOW + "v1", SHA, None),
        (WORKFLOW + "refs/heads/feature/work", SHA, None),
        ("owner/repo", SHA, "job_workflow_ref"),
        (WORKFLOW, SHA, "job_workflow_ref"),
        (42, SHA, "job_workflow_ref"),
        (WORKFLOW + "v1", 42, "job_workflow_sha"),
        (WORKFLOW + "v1", "main", "job_workflow_sha"),
        (WORKFLOW + "v1", "z" * 40, "job_workflow_sha"),
    ],
)
def test_checkout_claims(
    tmp_path: Path, ref: object, sha: object, error: str | None
) -> None:
    """Only complete workflow claims may publish the four checkout outputs."""
    require_posix_host()
    claims = {"job_workflow_ref": ref, "job_workflow_sha": sha}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    curl = tmp_path / "curl"
    curl.write_text(
        """#!/bin/sh
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o|--output) echo "$RESPONSE" > "$2"; exit ;;
    esac
    shift
done
echo "$RESPONSE"
""",
        encoding="utf-8",
    )
    curl.chmod(0o700)
    env = ambient_env()
    env["ACTIONS_ID_TOKEN_REQUEST_URL"] = (tmp_path / "offline").as_uri()
    env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"] = tmp_path.name
    env.update(
        ACT="false",
        GITHUB_ACTION_PATH=str(ACTION),
        RUNNER_TEMP=str(tmp_path),
        PATH=f"{tmp_path}:{env['PATH']}",
        RESPONSE=json.dumps({"value": f"header.{payload}.signature"}),
        GITHUB_WORKSPACE=str(tmp_path),
    )
    manifest = yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))
    step = manifest["runs"]["steps"][0]
    target = tmp_path / "out"
    target.touch()
    context = ActionContext({}, "Linux", "X64", str(ACTION))
    result = run_step(
        step, context, FragmentEnvironment(env, tmp_path, tmp_path), "out"
    )
    output = target.read_text(encoding="utf-8")
    if error:
        assert result.returncode != 0
        assert error in result.stderr
        assert output == ""
    else:
        assert result.returncode == 0, result.stderr
        assert parse_outputs(output.splitlines()) == {
            "checkout": "true",
            "workflow_dir": str(tmp_path / "workflow-src"),
            "repo": "owner/repo",
            "ref": SHA,
        }
