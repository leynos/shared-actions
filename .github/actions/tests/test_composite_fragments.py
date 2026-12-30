"""Exercise the composite-action fragment harness itself.

The harness stands between a test and the action it exercises, so a defect here
makes a suite report an outcome no runner would produce. These tests pin the
parts that decide what a fragment sees and what it is recorded as producing.
"""

from __future__ import annotations

import os
import subprocess
import typing as typ

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from composite_fragments import (
    ActionContext,
    CompositeStep,
    FragmentEnvironment,
    LifecycleResult,
    StepResult,
    parse_outputs,
    run_step,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def _context(**overrides: object) -> ActionContext:
    """Return a context with the fields a condition test needs."""
    base: dict[str, object] = {
        "inputs": {"version": "0.5.0"},
        "runner_os": "Linux",
        "runner_arch": "X64",
        "action_path": "/action",
    }
    base.update(overrides)
    return ActionContext(**base)  # ty: ignore[invalid-argument-type]


class TestParseOutputs:
    """Validate how ``$GITHUB_OUTPUT`` lines are read back."""

    def test_requires_a_terminator(self) -> None:
        """Report the field without exposing any of its contents."""
        with pytest.raises(ValueError, match="first") as error:
            parse_outputs(["first<<END", "private", "second=value"])
        assert "private" not in str(error.value)
        assert "second=value" not in str(error.value)

    def test_empty_record_with_equals_in_delimiter(self) -> None:
        """Consume the exact marker and leave the next assignment intact."""
        lines = ["first<<A=B", "A=B", "second=value"]
        assert parse_outputs(lines) == {"first": "", "second": "value"}

    def test_reads_single_line_assignments(self) -> None:
        """Verify the ordinary ``name=value`` form."""
        assert parse_outputs(["a=1", "b=two"]) == {"a": "1", "b": "two"}, (
            "single-line assignments were not read back"
        )

    def test_reads_a_delimited_multiline_value(self) -> None:
        """Verify the ``name<<DELIMITER`` form."""
        lines = ["record<<EOF", "first", "second", "EOF", "after=1"]

        assert parse_outputs(lines) == {
            "record": "first\nsecond",
            "after": "1",
        }, "the heredoc form was not read back"

    def test_keeps_a_value_containing_the_heredoc_marker(self) -> None:
        """Verify ``<<`` inside a value is not read as a heredoc opener.

        A runner treats ``name<<DELIMITER`` as an opener only when the ``<<``
        precedes any ``=``. Reading ``key=a<<b`` as an opener would record the
        wrong key and swallow every later line until one equalled ``b``, so the
        harness would report outputs no runner would produce.
        """
        lines = ["bin-dir=/opt/a<<b", "version=0.5.0", "b", "trailing=1"]

        assert parse_outputs(lines) == {
            "bin-dir": "/opt/a<<b",
            "version": "0.5.0",
            "trailing": "1",
        }, "a value containing << was mistaken for a heredoc opener"

    def test_ignores_a_line_that_is_neither_form(self) -> None:
        """Verify a stray line is skipped rather than misread."""
        assert parse_outputs(["noise", "a=1"]) == {"a": "1"}, (
            "a line with no assignment was not skipped"
        )


class TestResolve:
    """Validate the action-expression subset the harness understands."""

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("runner.os", "Linux"),
            ("runner.arch", "X64"),
            ("runner.temp", "/temp"),
            ("github.action_path", "/action"),
            ("github.repository", "leynos/shared-actions"),
            ("github.event_name", "push"),
            ("github.ref", "refs/heads/main"),
            ("inputs.version", "0.5.0"),
            ("inputs.absent", ""),
            ("steps.probe.outputs.ready", "true"),
            ("steps.probe.outputs.absent", ""),
            ("steps.absent.outputs.ready", ""),
        ],
    )
    def test_resolves_each_supported_expression(self, body: str, expected: str) -> None:
        """Verify every expression form the installer manifests use."""
        context = _context(
            runner_temp="/temp",
            github_repository="leynos/shared-actions",
            github_event_name="push",
            github_ref="refs/heads/main",
            step_outputs={"probe": {"ready": "true"}},
        )

        assert context.resolve(body) == expected, f"{body} resolved unexpectedly"

    def test_an_undeclared_repository_resolves_to_the_empty_string(self) -> None:
        """Verify a manifest reading ``github.repository`` without declaring it.

        A runner substitutes an empty string for a context it does not carry,
        and a fragment that reads one hears nothing rather than failing. The
        harness has to reproduce that, or a manifest whose step omits the
        ``env`` declaration passes here and gets an empty ``REPO`` on CI.
        """
        assert _context().resolve("github.repository") == "", (
            "an undeclared github.repository must resolve empty, as a runner "
            "does, so the harness cannot invent a repository nobody declared"
        )

    def test_refuses_an_unsupported_expression(self) -> None:
        """Verify an unknown expression is a harness error, not a silent empty."""
        with pytest.raises(AssertionError, match="unsupported action expression"):
            _context().resolve("github.event.number")


class TestEvaluateCondition:
    """Validate how a step's ``if:`` decides whether it runs."""

    def test_an_absent_condition_carries_an_implicit_success(self) -> None:
        """Verify a step with no condition is skipped after a failure."""
        step: CompositeStep = {"name": "step"}

        assert _context().evaluate_condition(step) is True, (
            "an unconditional step must run while the job is passing"
        )
        assert _context(succeeded=False).evaluate_condition(step) is False, (
            "an unconditional step must be skipped once the job has failed"
        )

    def test_an_equality_condition_reads_a_step_output(self) -> None:
        """Verify the comparison the installer manifests use."""
        step: CompositeStep = {
            "name": "step",
            "if": "${{ steps.probe.outputs.ready == 'true' }}",
        }

        assert _context(step_outputs={"probe": {"ready": "true"}}).evaluate_condition(
            step,
        ), "a matching output must select the step"
        assert not _context(
            step_outputs={"probe": {"ready": "false"}}
        ).evaluate_condition(
            step,
        ), "a differing output must skip the step"

    def test_a_failure_guard_inverts_the_implicit_success(self) -> None:
        """Verify a ``failure()`` step runs only after something has failed."""
        step: CompositeStep = {"name": "step", "if": "${{ failure() }}"}

        assert _context().evaluate_condition(step) is False, (
            "a failure-guarded step must not run while the job is passing"
        )
        assert _context(succeeded=False).evaluate_condition(step) is True, (
            "a failure-guarded step must run once the job has failed"
        )

    def test_a_failure_guard_still_honours_its_conjunct(self) -> None:
        """Verify both halves of ``failure() && <comparison>`` are required."""
        step: CompositeStep = {
            "name": "step",
            "if": "${{ failure() && steps.probe.outputs.ready == 'true' }}",
        }
        outputs = {"probe": {"ready": "true"}}

        assert _context(succeeded=False, step_outputs=outputs).evaluate_condition(
            step
        ), "a failed job with a matching output must select the step"
        assert not _context(
            succeeded=False,
            step_outputs={"probe": {"ready": "false"}},
        ).evaluate_condition(step), "a differing output must skip the step"

    def test_an_always_guard_runs_after_a_failure(self) -> None:
        """Verify ``always()`` overrides the implicit success rule."""
        step: CompositeStep = {"name": "step", "if": "${{ always() }}"}

        assert _context().evaluate_condition(step) is True, (
            "always() must select a step while the job is passing"
        )
        assert _context(succeeded=False).evaluate_condition(step) is True, (
            "always() must select a step after a failure"
        )

    def test_a_conjunction_and_negation_select_the_step(self) -> None:
        """Verify the boolean operators the coverage manifests use."""
        step: CompositeStep = {
            "name": "step",
            "if": (
                "${{ success() && github.event_name == 'push' && "
                "github.event_name != 'pull_request' && "
                "github.ref == 'refs/heads/main' }}"
            ),
        }

        assert _context(
            github_event_name="push", github_ref="refs/heads/main"
        ).evaluate_condition(step), "a true conjunction must select the step"
        assert not _context(
            github_event_name="pull_request", github_ref="refs/heads/main"
        ).evaluate_condition(step), "a false conjunct must skip the step"

    def test_negation_binds_before_comparison(self) -> None:
        """Verify ``!`` applies before ``==``, as it does on a runner.

        GitHub parses ``!inputs.flag == 'false'`` as ``(!inputs.flag) == 'false'``:
        the negation yields a boolean, which is then compared with the string.
        Reading the ``!`` as negating the comparison would select the step
        where a runner skips it.
        """
        ungrouped: CompositeStep = {
            "name": "step",
            "if": "${{ !inputs.flag == 'false' }}",
        }
        grouped: CompositeStep = {
            "name": "step",
            "if": "${{ !(inputs.flag == 'false') }}",
        }
        context = _context(inputs={"flag": "true"})

        assert context.evaluate_condition(ungrouped) is False, (
            "the negation must apply to the operand before the comparison"
        )
        assert context.evaluate_condition(grouped) is True, (
            "grouped negation must still invert the whole comparison"
        )

    def test_refuses_an_unsupported_condition(self) -> None:
        """Verify an unknown condition is a harness error, not a silent skip."""
        step: CompositeStep = {"name": "step", "if": "${{ contains('a', 'b') }}"}

        with pytest.raises(AssertionError, match="unsupported step condition"):
            _context().evaluate_condition(step)


#: The operands the condition properties draw from, as (rendered, value)
#: pairs. A bare ``true`` or ``false`` is a boolean, while a quoted literal or
#: a resolved name is a string.
_CONDITION_OPERANDS = (
    ("'a'", "a"),
    ("'b'", "b"),
    ("''", ""),
    ("inputs.version", "0.5.0"),
    ("github.event_name", "push"),
    ("github.ref", "refs/heads/main"),
    ("true", True),
    ("false", False),
)

#: A generated expression tree, independent of the harness parser.
type _Expression = (
    tuple[str, str, object]
    | tuple[str, "_Expression"]
    | tuple[str, "_Expression", "_Expression"]
    | tuple[str, "_Expression", "_Expression", str]
)


def _render(node: _Expression, parent_precedence: int = 0) -> str:
    """Render an expression tree with only the parentheses it needs."""
    kind = node[0]
    if kind == "atom":
        return typ.cast("tuple[str, str, object]", node)[1]
    if kind == "not":
        inner = typ.cast("_Expression", node[1])
        text = f"!{_render(inner, 4)}"
        return f"({text})" if parent_precedence > 4 else text
    if kind == "compare":
        _, left, right, comparison = typ.cast(
            "tuple[str, _Expression, _Expression, str]", node
        )
        text = f"{_render(left, 4)} {comparison} {_render(right, 4)}"
        return f"({text})" if parent_precedence > 3 else text
    operator, precedence = ("||", 1) if kind == "or" else ("&&", 2)
    _, left, right = typ.cast("tuple[str, _Expression, _Expression]", node)
    text = f"{_render(left, precedence)} {operator} {_render(right, precedence)}"
    return f"({text})" if parent_precedence > precedence else text


def _evaluate(node: _Expression) -> object:
    """Evaluate an expression tree by Python semantics, not the parser."""
    kind = node[0]
    if kind == "atom":
        return typ.cast("tuple[str, str, object]", node)[2]
    if kind == "not":
        inner = typ.cast("_Expression", node[1])
        return not bool(_evaluate(inner))
    if kind == "compare":
        _, left, right, comparison = typ.cast(
            "tuple[str, _Expression, _Expression, str]", node
        )
        left_value = _evaluate(left)
        right_value = _evaluate(right)
        if comparison == "==":
            return left_value == right_value
        return left_value != right_value
    _, left, right = typ.cast("tuple[str, _Expression, _Expression]", node)
    left_value = _evaluate(left)
    if kind == "or":
        return left_value if bool(left_value) else _evaluate(right)
    return _evaluate(right) if bool(left_value) else left_value


_ATOM = st.sampled_from(_CONDITION_OPERANDS).map(lambda pair: ("atom", *pair))
_COMPARISON = st.builds(
    lambda left, right, op: ("compare", left, right, op),
    _ATOM,
    _ATOM,
    st.sampled_from(("==", "!=")),
)
_BOOLEAN_LEAF = st.one_of(
    _COMPARISON, st.builds(lambda inner: ("not", inner), _COMPARISON)
)


def _boolean_strategy(depth: int) -> st.SearchStrategy[_Expression]:
    """Return a strategy for a bounded boolean expression tree."""
    if depth == 0:
        return _BOOLEAN_LEAF
    inner = _boolean_strategy(depth - 1)
    return st.one_of(
        _BOOLEAN_LEAF,
        st.builds(lambda value: ("not", value), inner),
        st.builds(lambda left, right: ("and", left, right), inner, inner),
        st.builds(lambda left, right: ("or", left, right), inner, inner),
    )


class TestConditionProperties:
    """Validate the condition grammar over generated expression trees."""

    @given(_boolean_strategy(3))
    @settings(max_examples=200, deadline=None, derandomize=True)
    def test_generated_expressions_match_a_reference_evaluation(
        self, node: _Expression
    ) -> None:
        """The parser agrees with a direct tree evaluation of the same input."""
        expression = _render(node)
        step: CompositeStep = {"name": "step", "if": f"${{{{ {expression} }}}}"}
        context = _context(
            inputs={"version": "0.5.0"},
            github_event_name="push",
            github_ref="refs/heads/main",
        )

        assert context.evaluate_condition(step) is bool(_evaluate(node)), (
            f"{expression} evaluated differently from its reference tree"
        )

    @given(
        st.text(
            alphabet=st.characters(
                exclude_characters="}", min_codepoint=32, max_codepoint=126
            ),
            max_size=20,
        )
    )
    @settings(max_examples=100, deadline=None, derandomize=True)
    def test_single_quoted_literals_round_trip(self, value: str) -> None:
        """A literal's doubled quotes decode back to the original string."""
        encoded = value.replace("'", "''")
        step: CompositeStep = {
            "name": "step",
            "if": f"${{{{ inputs.value == '{encoded}' }}}}",
        }
        context = _context(inputs={"value": value})

        assert context.evaluate_condition(step) is True, (
            f"literal {value!r}, encoded as {encoded!r}, did not round-trip"
        )

    @given(st.lists(_BOOLEAN_LEAF, min_size=1, max_size=5))
    @settings(max_examples=100, deadline=None, derandomize=True)
    def test_a_disjunction_matches_any_over_its_operands(
        self, operands: list[_Expression]
    ) -> None:
        """A ``||`` chain is true exactly when one operand is true."""
        expression = " || ".join(_render(operand) for operand in operands)
        step: CompositeStep = {"name": "step", "if": f"${{{{ {expression} }}}}"}
        context = _context(
            inputs={"version": "0.5.0"},
            github_event_name="push",
            github_ref="refs/heads/main",
        )

        assert context.evaluate_condition(step) is any(
            bool(_evaluate(operand)) for operand in operands
        ), f"{expression} did not evaluate as any() over its operands"

    @given(
        st.lists(_BOOLEAN_LEAF, min_size=1, max_size=3),
        st.lists(_BOOLEAN_LEAF, min_size=1, max_size=3),
    )
    @settings(max_examples=100, deadline=None, derandomize=True)
    def test_conjunction_binds_tighter_than_disjunction(
        self, left: list[_Expression], right: list[_Expression]
    ) -> None:
        """``a || b && c`` groups as ``a || (b && c)``, not ``(a || b) && c``."""
        left_text = " && ".join(_render(operand) for operand in left)
        right_text = " && ".join(_render(operand) for operand in right)
        expression = f"{left_text} || {right_text}"
        step: CompositeStep = {"name": "step", "if": f"${{{{ {expression} }}}}"}
        context = _context(
            inputs={"version": "0.5.0"},
            github_event_name="push",
            github_ref="refs/heads/main",
        )

        expected = all(bool(_evaluate(o)) for o in left) or all(
            bool(_evaluate(o)) for o in right
        )
        assert context.evaluate_condition(step) is expected, (
            f"{expression} did not bind && tighter than ||"
        )

    @given(
        st.text(
            alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=10
        )
    )
    @settings(max_examples=50, deadline=None, derandomize=True)
    def test_unsupported_tokens_raise_the_harness_error(self, noise: str) -> None:
        """An expression with an unparseable token is rejected, not skipped."""
        expression = f"inputs.version == '0.5.0' @ {noise}"
        step: CompositeStep = {"name": "step", "if": f"${{{{ {expression} }}}}"}

        with pytest.raises(AssertionError, match="unsupported step condition"):
            _context().evaluate_condition(step)


def _completed(returncode: int) -> subprocess.CompletedProcess[str]:
    """Return a finished process with ``returncode`` and no output."""
    return subprocess.CompletedProcess(
        args=[],
        returncode=returncode,
        stdout="",
        stderr="",
    )


class TestLifecycleResult:
    """Validate which exit code a run is judged by."""

    def test_reports_zero_when_every_step_passed(self) -> None:
        """Verify a passing run reports zero."""
        result = LifecycleResult(
            steps=(StepResult(name="a", process=_completed(0)),),
        )

        assert result.returncode == 0, "a passing run must report zero"

    def test_reports_the_code_that_decided_the_run(self) -> None:
        """Verify a later reporting step does not mask the failure.

        A step guarded by ``failure()`` runs after the failure it reports and
        exits zero itself, so the last exit code is not the deciding one.
        """
        result = LifecycleResult(
            steps=(
                StepResult(name="install", process=_completed(94)),
                StepResult(name="report", process=_completed(0)),
            ),
        )

        assert result.returncode == 94, (
            "the reporting step masked the exit code that decided the run"
        )


def test_the_environment_creates_its_output_directory(tmp_path: Path) -> None:
    """Verify the output directory exists before any fragment asks for a file."""
    output_dir = tmp_path / "outputs"
    environment = FragmentEnvironment(
        base_env={},
        cwd=tmp_path,
        output_dir=output_dir,
    )

    assert output_dir.is_dir(), "the output directory was not created"
    assert environment.output_file("00-output").parent == output_dir, (
        "the output file was not placed in the output directory"
    )


def test_asking_for_an_output_file_changes_nothing(tmp_path: Path) -> None:
    """Verify the path query has no effect on the filesystem."""
    output_dir = tmp_path / "outputs"
    environment = FragmentEnvironment(base_env={}, cwd=tmp_path, output_dir=output_dir)
    before = sorted(path.name for path in output_dir.iterdir())

    requested = environment.output_file("00-output")

    assert not requested.exists(), "the query created the file it named"
    assert sorted(path.name for path in output_dir.iterdir()) == before, (
        "the query changed the output directory's contents"
    )


def _run_fragment(tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    """Run ``script`` through the harness and return its process result."""
    environment = FragmentEnvironment(
        base_env=dict(os.environ),
        cwd=tmp_path,
        output_dir=tmp_path / "outputs",
    )
    step: CompositeStep = {"name": "fragment", "shell": "bash", "run": script}
    return run_step(step, _context(), environment, "00-output")


def test_a_fragment_runs_from_a_file(tmp_path: Path) -> None:
    """Verify the harness runs a fragment the way a runner runs it.

    A runner writes a composite ``run:`` fragment to a file and executes that
    file. Passing the same text to ``bash -c`` is a different invocation, and
    the difference is observable: see the sibling test below.
    """
    process = _run_fragment(tmp_path, 'printf "%s\n" "$0"')

    assert process.returncode == 0, process.stderr
    assert process.stdout.strip().endswith(".sh"), (
        f"the fragment was not run from a file; $0 was {process.stdout.strip()!r}"
    )


def test_an_err_trap_in_a_fragment_still_fires(tmp_path: Path) -> None:
    """Verify a fragment's ``ERR`` trap runs when its last command fails.

    This is a regression guard for a harness defect, not for a shell feature.
    Bash 3.2, which macOS runners ship, replaces itself with the last command
    of a ``bash -c`` string when that command is external, which discards the
    trap along with the shell. Bash 5 suppresses that optimisation when a trap
    is set, so the harness ran green on Linux and reported a failure with no
    annotation and no metric on macOS. Running the fragment from a file, as a
    runner does, is not subject to it.
    """
    process = _run_fragment(
        tmp_path,
        "set -Eeuo pipefail\ntrap 'echo trap-fired' ERR\n/usr/bin/false\n",
    )

    assert process.returncode != 0, "the failing fragment reported success"
    assert "trap-fired" in process.stdout, (
        f"the fragment's ERR trap did not run; stdout was {process.stdout!r}"
    )
