"""Exercise workflow encodings at the adapter and typed Python boundaries.

These tests capture the adapter's runner values without invoking tools. The
recording Cargo child tests separately exercise both executable entrypoints.
"""

from __future__ import annotations

import typing as typ
from unittest import mock

import pytest
from cyclopts import App

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_cargo as runner
from workflow_scripts.mutation_cargo_cli import _CliInvocation, register_cli
from workflow_scripts.mutation_cargo_command import MutantsInvocation, build_arguments
from workflow_scripts.mutation_cargo_outcome import require_allowance


def _adapt(
    external: _CliInvocation, allowance: str
) -> tuple[MutantsInvocation, bool, str]:
    """Capture values after explicit options override all inherited INPUT names."""
    captured: list[tuple[MutantsInvocation, bool, str]] = []

    def record(
        *, invocation: MutantsInvocation, rustflags: str, allow_no_mutants: bool
    ) -> None:
        """Record the resolved domain target and policy without invoking Cargo."""
        captured.append((invocation, allow_no_mutants, rustflags))

    app = App()
    register_cli(app, record)
    _invoke_cyclopts_successfully(
        app,
        [
            f"--files={external.files}",
            f"--shard={external.shard}",
            f"--shard-count={external.shard_count}",
            f"--timeout-multiplier={external.timeout_multiplier}",
            f"--exclude-globs={external.exclude_globs}",
            f"--extra-args={external.extra_args}",
            f"--target-dir={external.target_dir}",
            "--rustflags=-D warnings",
            f"--allow-no-mutants={allowance}",
        ],
    )
    assert len(captured) == 1, "The adapter must invoke the runner exactly once"
    return captured[0]


@pytest.mark.parametrize(
    ("external", "expected"),
    [
        (_CliInvocation(), MutantsInvocation()),
        (
            _CliInvocation(
                files=" src/a.rs\t src/b.rs \n",
                exclude_globs=" , first.rs, , second.rs ,, ",
                extra_args='--message "two words" --empty ""',
            ),
            MutantsInvocation(
                files=("src/a.rs", "src/b.rs"),
                exclude_globs=("first.rs", "second.rs"),
                extra_args=("--message", "two words", "--empty", ""),
            ),
        ),
    ],
    ids=["empty", "separators-and-quoted-arguments"],
)
def test_adapter_decodes_external_argument_strings(
    external: _CliInvocation, expected: MutantsInvocation
) -> None:
    """Workflow separators and quoting become explicit domain tuples."""
    target, allowed, flags = _adapt(external, "false")
    assert target == expected, "The adapter must own all external argument decoding"
    assert allowed is False, "The default empty-run policy must remain fail-closed"
    assert flags == "-D warnings", "Rustflags must pass literally outside the target"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", True), (" TrUe \t", True), ("false", False), ("", False), ("1", False)],
    ids=["true", "padded-case", "false", "empty", "other-truthy-string"],
)
def test_adapter_decodes_only_explicit_true(value: str, *, expected: bool) -> None:
    """Only trimmed case-insensitive true accepts an empty mutation run."""
    _, allowed, _ = _adapt(_CliInvocation(), value)
    assert allowed is expected, "The runner must receive the established Boolean rule"


def test_domain_arguments_remain_literal() -> None:
    """Typed values retain spaces, commas, empty items and unmatched quotes."""
    target = MutantsInvocation(
        files=("source file.rs", "a,b.rs"),
        exclude_globs=(" padded,glob ", ""),
        extra_args=("--message", '"unclosed', ""),
    )
    assert build_arguments(target) == [
        "mutants",
        "--in-place",
        "--timeout-multiplier",
        "3",
        "--file",
        "source file.rs",
        "--file",
        "a,b.rs",
        "--exclude",
        " padded,glob ",
        "--exclude",
        "",
        "--message",
        '"unclosed',
        "",
    ], "The domain builder must append tuple elements without interpreting encodings"


@pytest.mark.parametrize("field", ["files", "exclude_globs", "extra_args"])
@pytest.mark.parametrize("value", ["legacy string", ["mutable"], (1,)])
def test_domain_rejects_untyped_argument_collections(field: str, value: object) -> None:
    """Legacy encodings cannot silently become individual character arguments."""
    values = typ.cast("tuple[str, ...]", value)
    with pytest.raises(TypeError, match=rf"^{field} must be a tuple of strings$"):
        MutantsInvocation(**{field: values})


def test_adapter_rejects_malformed_shell_quoting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed external quoting becomes a usage failure before runner lookup."""
    with pytest.raises(SystemExit) as raised:
        _adapt(_CliInvocation(extra_args='"unfinished'), "false")
    assert raised.value.code == 1, "Malformed shell quoting must fail with status 1"
    captured = capsys.readouterr()
    assert captured.err == (
        "automerge_status=error\nautomerge_error=No closing quotation\n"
    ), "The adapter must emit the parsing diagnostic as a structured usage error"
    assert captured.out == "", "No Cargo command event may precede parsing success"


@pytest.mark.parametrize("value", ["true", "false", None, 1])
def test_python_runner_rejects_string_allowance_before_lookup(
    value: object,
) -> None:
    """Direct callers must supply a Boolean instead of a legacy truthy string."""
    provider = mock.MagicMock(name="command_provider")
    with pytest.raises(TypeError, match=r"^allow_no_mutants must be a bool$"):
        runner.main(allow_no_mutants=typ.cast("bool", value), provider=provider)
    assert provider.mock_calls == [], "Invalid policy must fail before tool lookup"


@pytest.mark.parametrize("allowed", [False, True])
def test_report_outcome_consumes_boolean_allowance(
    capsys: pytest.CaptureFixture[str],
    *,
    allowed: bool,
) -> None:
    """An empty unsharded run preserves its failure or explicit opt-in event."""
    result = runner.MutationResult(code=0, enumerated=0, sharded=False)
    if allowed:
        runner.report_outcome(result=result, output_dir=".", allow_no_mutants=True)
    else:
        with pytest.raises(SystemExit) as raised:
            runner.report_outcome(result=result, output_dir=".", allow_no_mutants=False)
        assert raised.value.code == 1, "Unapproved empty runs must fail closed"
    output = capsys.readouterr().out
    expected = "no mutants found (allowed)" if allowed else "no mutants found"
    assert f"mutation_cargo_outcome={expected}\n" in output, (
        "Typed allowance must preserve the existing empty-run outcome event"
    )


@pytest.mark.parametrize("value", [None, "true", "false", 0, 1])
def test_allowance_guard_reports_its_exact_type_error(value: object) -> None:
    """The pure allowance boundary rejects non-Booleans with its public diagnostic.

    Parameters
    ----------
    value : object
        Legacy strings, absent values and integers that must not act as Booleans.
    """
    with pytest.raises(TypeError, match=r"^allow_no_mutants must be a bool$"):
        require_allowance(value)


@pytest.mark.parametrize("value", [False, True])
def test_allowance_guard_accepts_both_booleans(*, value: bool) -> None:
    """Both explicit Boolean policies satisfy the pure API boundary.

    Parameters
    ----------
    value : bool
        Authored false and true empty-run policies.
    """
    assert require_allowance(value) is None, "Boolean policy needs no conversion"
