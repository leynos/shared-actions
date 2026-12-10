"""Contract and property tests for Rust coverage Cargo argument selection."""

from __future__ import annotations

import dataclasses
import shlex
import typing as typ
from pathlib import Path

import pytest
import yaml
from _coverage_test_support import _exit_code
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from script_loader import load_script_module

if typ.TYPE_CHECKING:  # pragma: no cover - type hints only
    import collections.abc as cabc
    from types import ModuleType


@pytest.fixture
def run_rust_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Return a freshly loaded ``run_rust`` module for testing."""
    return load_script_module(monkeypatch, "run_rust")


def _targets(
    run_rust_module: ModuleType,
    *,
    out: Path = Path("cov.lcov"),
    fmt: str = "lcov",
    manifest_path: Path = Path("Cargo.toml"),
) -> object:
    """Return coverage targets for a command-building test."""
    return run_rust_module.CoverageTargets(
        out=out,
        lang="rust",
        fmt=fmt,
        manifest_path=manifest_path,
        github_output=Path("gh.txt"),
        baseline_file=None,
    )


def _selection(run_rust_module: ModuleType, **overrides: object) -> object:
    """Return a feature selection with *overrides* applied to its defaults."""
    defaults: dict[str, object] = {
        "features": "",
        "with_default": True,
        "use_nextest": False,
        "all_features": False,
        "all_targets": False,
        "doctests": False,
        "allow_no_tests": False,
        "extra_cargo_args": (),
    }
    return run_rust_module.FeatureSelection(**{**defaults, **overrides})


_EXTRA_CARGO_ARGS_SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
_CARGO_ARG_TOKEN = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_=./ ",
    min_size=1,
    max_size=24,
).filter(lambda argument: argument != "--")


def test_get_cargo_coverage_cmd_inserts_extra_args_before_report_tail(
    run_rust_module: ModuleType,
) -> None:
    """Extra Cargo arguments are inserted after workspace selection."""
    baseline = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module), _selection(run_rust_module)
    )
    with_extra = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=("--exclude", "rustc-proxy")),
    )
    assert baseline == [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        "--workspace",
        "--lcov",
        "--output-path",
        "cov.lcov",
    ]
    assert with_extra == [
        *baseline[:-3],
        "--exclude",
        "rustc-proxy",
        *baseline[-3:],
    ]


@pytest.mark.parametrize(
    "package_args",
    [
        ["--package", "coverage-helper"],
        ["-p", "coverage-helper"],
        ["-pcoverage-helper"],
        ["--package=coverage-helper"],
    ],
)
def test_get_cargo_coverage_cmd_drops_workspace_for_package_selection(
    run_rust_module: ModuleType,
    package_args: list[str],
) -> None:
    """Explicit package selection replaces the all-workspace default."""
    args = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=tuple(package_args)),
    )
    assert "--workspace" not in args
    assert args[3 : 3 + len(package_args)] == package_args


def test_get_cargo_coverage_cmd_keeps_workspace_for_exclusions(
    run_rust_module: ModuleType,
) -> None:
    """Cargo exclusions retain the workspace selector they refine."""
    args = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=("--exclude", "rustc-proxy")),
    )
    assert args[3:6] == ["--workspace", "--exclude", "rustc-proxy"]


def test_get_cargo_coverage_cmd_does_not_duplicate_an_explicit_workspace(
    run_rust_module: ModuleType,
) -> None:
    """An explicit workspace token replaces the default rather than repeating."""
    args = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=("--workspace",)),
    )

    assert args.count("--workspace") == 1


def test_compatible_cargo_args_forwards_runnable_tokens(
    run_rust_module: ModuleType,
) -> None:
    """The auxiliary runs receive selection and features, not report options."""
    extra = (
        "--config=profile.ci.inherits=dev",
        "--workspace",
        "--exclude",
        "fixture",
        "--lcov",
        "--package=coverage-helper",
        "-p",
        "other-crate",
        "--features",
        "fast,tui",
        "--all-features",
        "--exclude-from-test",
        "dylint-fixture",
        "--exclude-from-report",
        "report-only-crate",
    )

    selected = run_rust_module.compatible_cargo_args(extra)

    assert selected == [
        "--workspace",
        "--exclude",
        "fixture",
        "--package=coverage-helper",
        "-p",
        "other-crate",
        "--features",
        "fast,tui",
        "--all-features",
        "--exclude",
        "dylint-fixture",
    ]


def test_feature_diagnostics_include_extra_cargo_args(
    run_rust_module: ModuleType,
) -> None:
    """All-features supplied through extra arguments still conflicts."""
    selection = _selection(
        run_rust_module,
        features="fast",
        extra_cargo_args=("--all-features",),
    )

    error, warning = run_rust_module.feature_diagnostics(selection)

    assert error is not None
    assert "already enables every feature" in error
    assert warning is None


def test_feature_diagnostics_include_extra_default_suppression(
    run_rust_module: ModuleType,
) -> None:
    """No-default-features supplied through extra arguments still warns."""
    selection = _selection(
        run_rust_module,
        with_default=False,
        extra_cargo_args=("--all-features",),
    )

    error, warning = run_rust_module.feature_diagnostics(selection)

    assert error is None
    assert warning is not None
    assert "supersedes with-default-features" in warning


def test_option_values_are_not_mistaken_for_package_selectors(
    run_rust_module: ModuleType,
) -> None:
    """A regex value beginning with -p does not suppress the workspace."""
    extra = ("--ignore-filename-regex", "-private")
    args = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=extra),
    )

    assert "--workspace" in args
    assert run_rust_module.compatible_cargo_args(extra) == []


def test_omitted_option_values_are_not_forwarded(
    run_rust_module: ModuleType,
) -> None:
    """A report option's value is not mistaken for a feature flag."""
    extra = ("--ignore-filename-regex", "--all-features")

    assert run_rust_module.compatible_cargo_args(extra) == []


def test_workspace_alias_is_normalised_for_auxiliary_runs(
    run_rust_module: ModuleType,
) -> None:
    """``--all`` becomes one workspace selector rather than both aliases."""
    assert run_rust_module.compatible_cargo_args(("--all",)) == ["--workspace"]

    primary = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=("--all",)),
    )
    assert "--workspace" not in primary
    assert primary.count("--all") == 1


def _forwarded_tail(
    run_rust_module: ModuleType, extra_cargo_args: tuple[str, ...]
) -> list[str]:
    """Return the tokens the auxiliary command is expected to append."""
    return list(run_rust_module.compatible_cargo_args(extra_cargo_args))


@pytest.mark.parametrize("use_nextest", [True, False], ids=["nextest", "cargo-test"])
@pytest.mark.parametrize(
    ("extra_cargo_args", "expect_workspace"),
    [
        pytest.param(("--exclude", "rustc-proxy"), True, id="exclusion"),
        pytest.param(("--package", "coverage-helper"), False, id="package"),
        pytest.param(("--exclude-from-test", "fixture"), True, id="test-exclusion"),
        pytest.param(("--features", "fast"), True, id="features"),
        pytest.param(("--workspace",), True, id="explicit-workspace"),
        pytest.param(("--all",), True, id="workspace-alias"),
        pytest.param(
            ("--workspace", "-p", "crate", "--exclude-from-test", "fixture"),
            True,
            id="workspace-package-exclusion",
        ),
    ],
)
def test_build_only_applies_compatible_cargo_selection(
    run_rust_module: ModuleType,
    *,
    use_nextest: bool,
    extra_cargo_args: tuple[str, ...],
    expect_workspace: bool,
) -> None:
    """The warm-up compiles the same selection as the coverage run."""
    args = run_rust_module.get_build_only_cmd(
        "",
        manifest_path=Path("Cargo.toml"),
        target_dir=Path("target/llvm-cov-target"),
        selection=_selection(
            run_rust_module,
            use_nextest=use_nextest,
            extra_cargo_args=extra_cargo_args,
        ),
    )

    forwarded = _forwarded_tail(run_rust_module, extra_cargo_args)
    assert ("--workspace" in args) is expect_workspace
    assert args.count("--workspace") <= 1
    assert args[-len(forwarded) :] == forwarded


@pytest.mark.parametrize(
    ("extra_cargo_args", "expect_workspace"),
    [
        pytest.param(("--exclude", "fixture"), True, id="exclusion"),
        pytest.param(("--package", "coverage-helper"), False, id="package"),
        pytest.param(("--exclude-from-test", "fixture"), True, id="test-exclusion"),
        pytest.param(("--features", "fast"), True, id="features"),
        pytest.param(("--workspace",), True, id="explicit-workspace"),
        pytest.param(("--all",), True, id="workspace-alias"),
        pytest.param(
            ("--workspace", "-p", "crate", "--exclude-from-test", "fixture"),
            True,
            id="workspace-package-exclusion",
        ),
    ],
)
def test_doctests_apply_compatible_cargo_selection(
    run_rust_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    extra_cargo_args: tuple[str, ...],
    expect_workspace: bool,
) -> None:
    """Doc tests use the same selection and features as the coverage run."""
    calls: list[list[str]] = []

    def fake_run_cargo(args: list[str], **_kwargs: object) -> str:
        """Record the doctest command arguments."""
        calls.append(args)
        return ""

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    run_rust_module.run_doctests(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=extra_cargo_args),
        cargo_env={},
    )

    assert len(calls) == 1
    args = calls[0]
    forwarded = _forwarded_tail(run_rust_module, extra_cargo_args)
    assert args[:4] == ["test", "--doc", "--manifest-path", "Cargo.toml"]
    assert ("--workspace" in args) is expect_workspace
    assert args.count("--workspace") <= 1
    assert args[-len(forwarded) :] == forwarded


@_EXTRA_CARGO_ARGS_SETTINGS
@given(tokens=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_parse_extra_cargo_args_round_trips_shell_quoted_tokens(
    run_rust_module: ModuleType,
    tokens: list[str],
) -> None:
    """Shell-quoted argument sequences retain every token and its order."""
    assert run_rust_module._parse_extra_cargo_args(shlex.join(tokens)) == tokens


@_EXTRA_CARGO_ARGS_SETTINGS
@given(values=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_extra_cargo_args_retain_order_in_primary_command(
    run_rust_module: ModuleType,
    values: list[str],
) -> None:
    """Every parsed token reaches the primary Cargo command in order."""
    tokens = [f"--config={value}" for value in values]
    parsed = run_rust_module._parse_extra_cargo_args(shlex.join(tokens))
    args = run_rust_module.get_cargo_coverage_cmd(
        _targets(run_rust_module),
        _selection(run_rust_module, extra_cargo_args=tuple(parsed)),
    )
    workspace_index = args.index("--workspace")
    format_index = args.index("--lcov")
    assert args[workspace_index + 1 : format_index] == tokens


@_EXTRA_CARGO_ARGS_SETTINGS
@given(fragment=st.text(alphabet="abcdefghijklmnopqrstuvwxyz -_", max_size=40))
def test_parse_extra_cargo_args_rejects_unterminated_quotes(
    run_rust_module: ModuleType,
    fragment: str,
) -> None:
    """Every unmatched double quote is rejected with the canonical diagnostic."""
    with pytest.raises(ValueError, match="Invalid extra-cargo-args value"):
        run_rust_module._parse_extra_cargo_args(f'--package "{fragment}')


def test_parse_extra_cargo_args_rejects_malformed_quoting(
    run_rust_module: ModuleType,
) -> None:
    """Malformed shell quoting is reported as an input validation error."""
    with pytest.raises(ValueError, match="Invalid extra-cargo-args value"):
        run_rust_module._parse_extra_cargo_args('--exclude "unterminated')


def test_parse_extra_cargo_args_allows_separator_inside_an_argument(
    run_rust_module: ModuleType,
) -> None:
    """Only a bare action-separator token is reserved."""
    assert run_rust_module._parse_extra_cargo_args("--config=--") == ["--config=--"]


@pytest.mark.parametrize(
    "raw_args",
    ['--exclude "unterminated', "--"],
    ids=["malformed-quoting", "reserved-separator"],
)
def test_main_translates_invalid_extra_cargo_args_into_typer_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    raw_args: str,
) -> None:
    """Malformed Cargo arguments exit cleanly before Cargo can run."""
    output = tmp_path / "cov.lcov"
    github_output = tmp_path / "gh.txt"
    messages: list[str] = []

    def fail_if_cargo_runs(*_args: object, **_kwargs: object) -> None:
        """Fail the test if argument validation ever reaches Cargo."""
        pytest.fail("cargo must not run when argument validation fails")

    monkeypatch.setattr(run_rust_module, "_run_cargo", fail_if_cargo_runs)
    monkeypatch.setattr(
        run_rust_module.typer,
        "echo",
        lambda message="", **_kwargs: messages.append(str(message)),
    )
    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module.main(
            output,
            "",
            with_default=True,
            use_nextest=False,
            lang="rust",
            fmt="lcov",
            manifest_path=Path("Cargo.toml"),
            github_output=github_output,
            extra_cargo_args=raw_args,
            with_cucumber_rs=False,
        )
    assert _exit_code(excinfo.value) == 2
    assert "Invalid extra-cargo-args value" in "".join(messages)


@dataclasses.dataclass(frozen=True, slots=True)
class _ExtraCargoArgsPrecedenceCase:
    """CLI value and the Cargo arguments it should produce."""

    cli_value: str | None
    expected: tuple[str, ...]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _ExtraCargoArgsPrecedenceCase(cli_value="", expected=()),
            id="explicit-empty-suppresses-env",
        ),
        pytest.param(
            _ExtraCargoArgsPrecedenceCase(
                cli_value="--package cli-crate", expected=("--package", "cli-crate")
            ),
            id="explicit-value-wins",
        ),
        pytest.param(
            _ExtraCargoArgsPrecedenceCase(
                cli_value=None, expected=("--exclude", "env-crate")
            ),
            id="omitted-uses-env",
        ),
    ],
)
def test_main_extra_cargo_args_cli_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    case: _ExtraCargoArgsPrecedenceCase,
) -> None:
    """An explicit CLI value, including an empty one, overrides the environment."""
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "cov.lcov"
    output.write_text("LF:10\nLH:10\n", encoding="utf-8")
    github_output = tmp_path / "gh.txt"
    monkeypatch.setenv("INPUT_EXTRA_CARGO_ARGS", "--exclude env-crate")
    recorded: dict[str, object] = {}

    def fake_run_cargo(args: list[str], **_kwargs: object) -> str:
        """Record the primary command arguments and report full coverage."""
        recorded["args"] = args
        return "Coverage: 100%"

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    run_rust_module.main(
        output,
        "",
        with_default=True,
        use_nextest=False,
        lang="rust",
        fmt="lcov",
        manifest_path=Path("Cargo.toml"),
        github_output=github_output,
        extra_cargo_args=case.cli_value,
        with_cucumber_rs=False,
        baseline_file=None,
    )

    args = typ.cast("list[str]", recorded["args"])
    extra = list(case.expected)
    selects_package = "--package" in extra
    assert args == [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        *([] if selects_package else ["--workspace"]),
        *extra,
        "--lcov",
        "--output-path",
        str(output),
    ]
    assert ("--workspace" in args) is not selects_package


def test_resolve_run_translates_value_error_into_typer_exit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    run_rust_module: ModuleType,
) -> None:
    """The command boundary emits stderr and exits with status 2."""
    raw = run_rust_module._RawInputs(
        output_path=tmp_path / "cov.lcov",
        features="",
        with_default=True,
        use_nextest=False,
        lang="rust",
        fmt="lcov",
        manifest_path=Path("Cargo.toml"),
        github_output=tmp_path / "gh.txt",
        cucumber_rs_features="",
        cucumber_rs_args="",
        extra_cargo_args='--exclude "unterminated',
        with_cucumber_rs=False,
        all_features=False,
        all_targets=False,
        doctests=False,
        allow_no_tests=False,
        baseline_file=None,
    )

    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module._resolve_run(raw, {})

    assert _exit_code(excinfo.value) == 2
    assert "Invalid extra-cargo-args value" in capsys.readouterr().err


@_EXTRA_CARGO_ARGS_SETTINGS
@given(values=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_extra_cargo_args_retain_order_in_cucumber_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    values: list[str],
) -> None:
    """Every parsed token reaches the cucumber Cargo command in order."""
    tokens = [f"--config={value}" for value in values]
    out = tmp_path / "cov.lcov"
    cucumber_file = tmp_path / "cov.cucumber.lcov"
    out.write_text("TN:primary\nend_of_record\n", encoding="utf-8")
    cucumber_file.write_text("TN:cucumber\nend_of_record\n", encoding="utf-8")
    cargo_calls: list[list[str]] = []

    def fake_run_cargo(
        args: list[str],
        *,
        env_overrides: cabc.Mapping[str, str] | None = None,
        env_unsets: cabc.Iterable[str] = (),
    ) -> str:
        """Record each Cargo invocation and report full coverage."""
        _ = (env_overrides, env_unsets)
        cargo_calls.append(args)
        return "Coverage: 100%"

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    run_rust_module.run_cucumber_rs_coverage(
        _targets(run_rust_module, out=out),
        _selection(run_rust_module, extra_cargo_args=tuple(tokens)),
        run_rust_module.CucumberSelection(
            enabled=True, features="tests/features", args=""
        ),
        cargo_env={},
    )
    assert len(cargo_calls) == 1
    args = cargo_calls[0]
    workspace_index = args.index("--workspace")
    format_index = args.index("--lcov")
    assert args[workspace_index + 1 : format_index] == tokens


@dataclasses.dataclass(frozen=True, slots=True)
class OptionalCucumberCoverageCase:
    """Inputs and expectation for optional cucumber coverage gating."""

    enabled: bool
    features_path: str
    expected_calls: int


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=False, features_path="tests/features", expected_calls=0
            ),
            id="disabled",
        ),
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=True, features_path="", expected_calls=0
            ),
            id="missing-features",
        ),
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=True, features_path="tests/features", expected_calls=1
            ),
            id="enabled-with-features",
        ),
    ],
)
def test_run_optional_cucumber_coverage_requires_both_inputs(
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    case: OptionalCucumberCoverageCase,
) -> None:
    """Optional cucumber coverage runs only when enabled and configured."""
    calls: list[tuple[object, ...]] = []

    def record_cucumber(*args: object, **kwargs: object) -> None:
        """Record one cucumber coverage invocation."""
        calls.append((*args, kwargs))

    monkeypatch.setattr(run_rust_module, "run_cucumber_rs_coverage", record_cucumber)
    targets = run_rust_module.CoverageTargets(
        out=Path("cov.lcov"),
        lang="rust",
        fmt="lcov",
        manifest_path=Path("Cargo.toml"),
        github_output=Path("gh.txt"),
        baseline_file=None,
    )
    selection = run_rust_module.FeatureSelection(
        features="",
        with_default=True,
        use_nextest=False,
        all_features=False,
        all_targets=False,
        doctests=False,
        allow_no_tests=False,
        extra_cargo_args=("--exclude", "rustc-proxy"),
    )
    cucumber = run_rust_module.CucumberSelection(
        enabled=case.enabled,
        features=case.features_path,
        args="--tag fast",
    )
    run_rust_module._run_optional_cucumber_coverage(
        targets, selection, cucumber, {"CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm"}
    )
    assert len(calls) == case.expected_calls


def test_generate_coverage_extra_cargo_args_action_contract() -> None:
    """The action declares and forwards the extra Cargo argument input."""
    action_path = Path(__file__).resolve().parents[1] / "action.yml"
    with action_path.open(encoding="utf-8") as stream:
        action = yaml.safe_load(stream)
    assert isinstance(action, dict)
    inputs = action.get("inputs")
    assert isinstance(inputs, dict)
    assert "extra-cargo-args" in inputs
    assert inputs["extra-cargo-args"]["required"] is False

    runs = action.get("runs")
    assert isinstance(runs, dict)
    steps = runs.get("steps")
    assert isinstance(steps, list)
    rust_step = next(
        (step for step in steps if isinstance(step, dict) and step.get("id") == "rust"),
        None,
    )
    assert rust_step is not None, "Missing generate-coverage Rust step"
    env = rust_step.get("env")
    assert isinstance(env, dict)
    assert env["INPUT_EXTRA_CARGO_ARGS"] == "${{ inputs.extra-cargo-args }}"
