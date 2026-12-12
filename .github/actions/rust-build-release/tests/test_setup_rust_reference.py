"""Contract tests for the nested setup-rust reference in rust-build-release.

The nested step is pinned to a full commit SHA of this repository. These tests
hold that pin, the two cache inputs forwarded to it, and the referenced
revision's own input surface together, so a bump that drops ``cache-provider``
or ``use-sccache`` fails here rather than in a downstream workflow.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from rust_build_release_test_helpers import find_step, load_action_manifest

ACTION_PATH = Path(__file__).resolve().parents[1] / "action.yml"
REPO_ROOT = Path(__file__).resolve().parents[4]
SETUP_RUST_MANIFEST = ".github/actions/setup-rust/action.yml"

#: Revision of this repository that the nested setup-rust step must reference.
#: Keep in sync with the ``uses`` value in ``action.yml``; both change together.
#: This revision carries the uv cache lifecycle: `prune-cache: true` on its
#: setup-uv step and a restore-time prune before its first `uv run --script`.
#: It also carries the `unzip` shim in install_binstall.sh, which the Windows
#: gnullvm job needs; this is a bootstrap pin that moves to the merge commit.
EXPECTED_SETUP_RUST_SHA = "8d48fa1174ff66089c7d3ea5f954e296a8e6b554"

#: Inputs rust-build-release forwards, mapped to the default it declares for
#: each. The referenced setup-rust revision must declare every name.
FORWARDED_CACHE_INPUTS = {"cache-provider": "github", "use-sccache": "true"}

_USES_PATTERN = re.compile(
    r"leynos/shared-actions/\.github/actions/setup-rust@([0-9a-f]{40})"
)


def _load_setup_rust_step() -> dict[str, object]:
    """Return the ``Setup Rust toolchain`` step from the loaded action manifest."""
    steps: list[dict[str, object]] = load_action_manifest()["runs"]["steps"]
    return find_step(steps, "Setup Rust toolchain")


def _pinned_sha() -> str:
    """Return the commit SHA the nested setup-rust step is pinned to."""
    uses = _load_setup_rust_step().get("uses")
    assert isinstance(uses, str)
    match = _USES_PATTERN.fullmatch(uses)
    assert match is not None, f"Expected SHA-pinned reference, got: {uses}"
    return match.group(1)


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run git in the repository root and return the completed process."""
    git = shutil.which("git")
    if git is None:  # pragma: no cover - environment guard
        pytest.skip("git not found on PATH")
    return subprocess.run(  # noqa: S603,TID251 - read a pinned blob.
        [git, *args],
        capture_output=True,
        check=False,
        cwd=REPO_ROOT,
        text=True,
    )


def _is_shallow_checkout() -> bool:
    """Return whether the working checkout lacks full history."""
    completed = _git("rev-parse", "--is-shallow-repository")
    return completed.returncode == 0 and completed.stdout.strip() == "true"


def _setup_rust_manifest_at(sha: str) -> dict[str, object]:
    """Return the setup-rust manifest at *sha*.

    A shallow checkout genuinely cannot resolve an arbitrary revision, so that
    case skips. Every other failure fails the test: a typo in the expected SHA,
    or a revision that no longer exists, must not quietly disable the contract
    these tests exist to hold.
    """
    completed = _git("show", f"{sha}:{SETUP_RUST_MANIFEST}")
    if completed.returncode != 0:
        if _is_shallow_checkout():  # pragma: no cover - shallow clone guard
            pytest.skip(f"revision {sha} unavailable in a shallow checkout")
        message = f"revision {sha} could not be read: {completed.stderr.strip()}"
        raise AssertionError(message)
    return yaml.safe_load(completed.stdout)


def test_setup_rust_step_uses_tagged_reference() -> None:
    """The setup-rust action should be pinned to a full commit SHA."""
    sha = _pinned_sha()
    assert len(sha) == 40, f"SHA must be exactly 40 hex characters, got: {sha}"


def test_setup_rust_step_includes_tag_comment() -> None:
    """The manifest should name the release tag the pin is measured against."""
    manifest_text = ACTION_PATH.read_text(encoding="utf-8")
    assert "setup-rust-v1" in manifest_text


def test_setup_rust_pin_matches_expected_revision() -> None:
    """The pin should be the revision these tests were written against."""
    assert _pinned_sha() == EXPECTED_SETUP_RUST_SHA


def test_pinned_revision_declares_forwarded_cache_inputs() -> None:
    """The referenced revision must accept the inputs the step forwards."""
    inputs = _setup_rust_manifest_at(EXPECTED_SETUP_RUST_SHA)["inputs"]
    missing = sorted(set(FORWARDED_CACHE_INPUTS) - set(inputs))
    assert not missing, f"setup-rust revision lacks inputs: {missing}"


def _cargo_cache_paths(manifest: dict[str, object]) -> list[str]:
    """Return the paths the setup-rust Cargo cache step archives."""
    steps: list[dict[str, object]] = manifest["runs"]["steps"]
    cache_step = find_step(steps, "Cache cargo registry")
    paths = cache_step["with"]["path"]
    assert isinstance(paths, str)
    return [line.strip() for line in paths.splitlines() if line.strip()]


def test_pinned_revision_does_not_archive_the_target_tree() -> None:
    """The pin must be a revision that stopped archiving the build tree.

    That archive is what the bump exists to shed: it captures one build shape,
    invalidates on almost any change, and a caller owning its own target
    directory pays for the upload regardless.
    """
    paths = _cargo_cache_paths(_setup_rust_manifest_at(EXPECTED_SETUP_RUST_SHA))

    assert paths, "setup-rust revision declares no Cargo cache paths"
    assert not [path for path in paths if path.startswith("target")], (
        f"pinned setup-rust revision still archives a target tree: {paths}"
    )


def test_working_tree_setup_rust_declares_forwarded_cache_inputs() -> None:
    """The checked-in setup-rust manifest must keep those inputs too."""
    manifest = yaml.safe_load(
        (REPO_ROOT / SETUP_RUST_MANIFEST).read_text(encoding="utf-8")
    )
    missing = sorted(set(FORWARDED_CACHE_INPUTS) - set(manifest["inputs"]))
    assert not missing, f"setup-rust working tree lacks inputs: {missing}"


@pytest.mark.parametrize(("name", "default"), sorted(FORWARDED_CACHE_INPUTS.items()))
def test_cache_inputs_declared_with_documented_defaults(
    name: str, default: str
) -> None:
    """rust-build-release must expose both inputs with the documented defaults."""
    declared = load_action_manifest()["inputs"]
    assert name in declared, f"input '{name}' missing from rust-build-release"
    assert declared[name].get("required", False) is False
    assert declared[name].get("default") == default


@pytest.mark.parametrize("name", sorted(FORWARDED_CACHE_INPUTS))
def test_cache_inputs_forwarded_to_nested_setup_rust(name: str) -> None:
    """Both inputs must reach the nested step verbatim."""
    with_block = _load_setup_rust_step().get("with")
    assert isinstance(with_block, dict)
    assert with_block.get(name) == f"${{{{ inputs.{name} }}}}"


def test_cache_provider_validated_before_toolchain_setup() -> None:
    """An unrecognized provider must fail before the nested step runs."""
    steps: list[dict[str, object]] = load_action_manifest()["runs"]["steps"]
    names = [step.get("name") for step in steps]
    assert names.index("Validate cache provider") < names.index("Setup Rust toolchain")
    validate_step = find_step(steps, "Validate cache provider")
    assert validate_step.get("env", {}).get("RBR_CACHE_PROVIDER") == (
        "${{ inputs.cache-provider }}"
    )
    run_script = validate_step.get("run")
    assert isinstance(run_script, str)
    assert "github|external" in run_script


def test_unknown_revision_fails_rather_than_skipping() -> None:
    """A bad expected SHA must fail loudly, not disable the contract.

    Skipping on any git failure would let a typo in the pinned SHA silently
    switch off both revision contracts, which is exactly the regression they
    exist to catch.
    """
    if _is_shallow_checkout():  # pragma: no cover - shallow clone guard
        pytest.skip("a shallow checkout cannot distinguish the two cases")

    with pytest.raises(AssertionError, match="could not be read"):
        _setup_rust_manifest_at("0" * 40)


def _server_start_script(manifest: dict[str, object]) -> str:
    """Return the run body of the pinned revision's sccache server start."""
    steps: list[dict[str, object]] = manifest["runs"]["steps"]
    script = find_step(steps, "Start the sccache server")["run"]
    assert isinstance(script, str)
    return script


def test_pinned_revision_starts_sccache_fail_open() -> None:
    """The pinned revision must start sccache with a timeout and fail open.

    This is what the bump exists for: a server that is slow to start on
    Ubicloud used to fail the build. The pinned start step must write the 60 s
    timeout into the config, and on a failed start emit the fallback warning,
    report ``status=fallback`` and clear the wrapper, then exit successfully so
    the caller's build continues uncached.
    """
    script = _server_start_script(_setup_rust_manifest_at(EXPECTED_SETUP_RUST_SHA))

    assert "server_startup_timeout_ms = 60000" in script
    failed_start = script.split("--start-server", 1)[1].split("fi\n", 1)[0]
    assert "::warning title=sccache-fallback::" in failed_start
    assert "status=fallback" in failed_start
    assert 'echo "RUSTC_WRAPPER=" >> "$GITHUB_ENV"' in failed_start
    assert "exit 0" in failed_start


def test_pre_fail_open_revision_is_refused() -> None:
    """Prove the check above bites: the previous pin has no start timeout."""
    manifest = _setup_rust_manifest_at("7c9d66030879b504365202df90f439ea419e72bd")

    assert "server_startup_timeout_ms" not in yaml.safe_dump(manifest)


#: The scanner line that skips the inside of a multi-line TOML string, added in
#: shared-actions #574. Without it a caller's string that merely resembles the
#: timeout key suppresses the 60 s timeout.
MULTILINE_STRING_GUARD = 'ml != "" { scan($0); next }'


def test_pinned_revision_scanner_skips_multiline_strings() -> None:
    """The pin must carry the SCCACHE_CONF scanner fix from #574."""
    script = _server_start_script(_setup_rust_manifest_at(EXPECTED_SETUP_RUST_SHA))

    assert MULTILINE_STRING_GUARD in script


def test_revision_without_the_scanner_fix_is_refused() -> None:
    """Prove the check above bites: the #546 revision lacks the guard."""
    script = _server_start_script(
        _setup_rust_manifest_at("6cec89bac47a21cf756d68d638a9a510998e57f8")
    )

    assert MULTILINE_STRING_GUARD not in script


#: The step name of setup-rust's restore-time uv cache prune.
UV_PRUNE_STEP = "Prune restored uv cache"


def _pinned_steps() -> list[dict[str, object]]:
    """Return the pinned revision's composite steps."""
    manifest = _setup_rust_manifest_at(EXPECTED_SETUP_RUST_SHA)
    return manifest["runs"]["steps"]


def test_pinned_revision_never_saves_a_script_environment() -> None:
    """The pinned setup-uv must declare `prune-cache: true`.

    `uv run --script` builds an `environments-v2` entry bound to the
    interpreter that built it. Saving one and restoring it on a runner with a
    different Python patch version is what exits 103 through the Windows
    launcher, so the revision this action calls must not be able to save one.
    """
    setup_uv = find_step(_pinned_steps(), "Install uv")
    given = setup_uv.get("with", {}).get("prune-cache")

    assert str(given).strip().lower() == "true", (
        f"pinned setup-rust may save a script environment; prune-cache is {given!r}"
    )


#: A shell command that executes the shared prune script. The command word
#: must start the line or follow a shell separator, so merely printing the
#: script's name (`echo prune_uv_cache.sh`) is not evidence of delegation.
_PRUNE_DELEGATION = re.compile(
    r"(?:^|[;&|]\s*)(?:bash|sh|source|\.)\s+[^\n]*\bprune_uv_cache\.sh\b"
)

#: The prune command as a word sequence. A line that only prints it, such as
#: `echo "uv cache prune"`, contains the words but does not run the command.
_UV_PRUNE_COMMAND = re.compile(r"\buv\s+cache\s+prune\b")

#: Words that can immediately precede a command they run. A match whose
#: prefix ends in one of these is a call site rather than a mention.
_COMMAND_KEYWORDS = frozenset(
    {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "("}
)


def _executable_lines(text: str) -> list[str]:
    """Return non-blank lines of *text* that are not comments."""
    return [
        stripped
        for line in text.splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    ]


def _delegates_to_prune_script(run: str) -> bool:
    """Return whether *run* executes the shared prune script."""
    return any(_PRUNE_DELEGATION.search(line) for line in _executable_lines(run))


#: The lexer mode a quote character enters.
_QUOTE_MODES = {"'": "single", '"': "double"}

#: Characters after which a `#` starts a comment rather than a word.
_COMMENT_PRECEDERS = frozenset(" \t;|&(")

#: Each mode is ("code", closing token or None), ("single", "'") or
#: ("double", '"'). A command substitution inside double quotes pushes a
#: nested "code" mode so its contents count as code until the closer.
_ModeStack = list[tuple[str, str | None]]


def _starts_comment(line: str, index: int) -> bool:
    """Return whether the `#` at *index* starts a shell comment."""
    if line[index] != "#":
        return False
    if index == 0:
        return True
    return line[index - 1] in _COMMENT_PRECEDERS


def _scan_single(
    line: str, index: int, _terminator: str | None, modes: _ModeStack
) -> int:
    """Consume one character of single-quoted text."""
    if line[index] == "'":
        modes.pop()
    return index + 1


def _scan_substitution(line: str, index: int, modes: _ModeStack) -> int | None:
    """Enter a command substitution at *index*, or return None."""
    if line.startswith("$(", index):
        modes.append(("code", ")"))
        return index + 2
    if line[index] == "`":
        modes.append(("code", "`"))
        return index + 1
    return None


def _closes_substitution(char: str, terminator: str | None) -> bool:
    """Return whether *char* closes the current code mode."""
    return terminator is not None and char == terminator


def _opens_nested_group(char: str, terminator: str | None) -> bool:
    """Return whether *char* opens a parenthesized group in a substitution."""
    return terminator == ")" and char == "("


def _scan_double(
    line: str, index: int, _terminator: str | None, modes: _ModeStack
) -> int:
    """Consume one token of double-quoted text."""
    char = line[index]
    if char == "\\":
        return index + 2
    if char == '"':
        modes.pop()
        return index + 1
    entered = _scan_substitution(line, index, modes)
    if entered is not None:
        return entered
    return index + 1


def _scan_code(line: str, index: int, terminator: str | None, modes: _ModeStack) -> int:
    """Consume one token of shell code, or return -1 at a comment."""
    char = line[index]
    if _closes_substitution(char, terminator):
        modes.pop()
        return index + 1
    if char in _QUOTE_MODES:
        modes.append((_QUOTE_MODES[char], char))
        return index + 1
    entered = _scan_substitution(line, index, modes)
    if entered is not None:
        return entered
    if _opens_nested_group(char, terminator):
        modes.append(("code", ")"))
        return index + 1
    if char == "\\":
        return index + 2
    if _starts_comment(line, index):
        return -1
    return index + 1


_SCANNERS = {
    "single": _scan_single,
    "double": _scan_double,
    "code": _scan_code,
}


def _is_shell_code(line: str, offset: int) -> bool:
    """Return whether *offset* in *line* is shell code rather than quoted text.

    Single-quoted text is never code. Inside double quotes only a command
    substitution still runs, so `$(...)` and backticks there are code while
    the surrounding literal is not. A `#` at a word boundary starts a comment,
    so nothing after it is code.
    """
    modes: _ModeStack = [("code", None)]
    index = 0
    while index < offset:
        mode, terminator = modes[-1]
        index = _SCANNERS[mode](line, index, terminator, modes)
        if index < 0:
            return False
    return modes[-1][0] == "code"


#: Characters that end a command and begin the next one.
_SEPARATOR_ENDINGS = (";", "&", "|", "{", "$(", "`")


def _is_escaped(line: str, index: int) -> bool:
    """Return whether the character at *index* is escaped by a backslash."""
    backslashes = 0
    probe = index - 1
    while probe >= 0 and line[probe] == "\\":
        backslashes += 1
        probe -= 1
    return backslashes % 2 == 1


def _separator_ends(prefix: str) -> bool:
    """Return whether *prefix* ends where a command may begin."""
    if not prefix:
        return True
    if not prefix.endswith(_SEPARATOR_ENDINGS):
        return False
    return not _is_escaped(prefix, len(prefix) - 1)


def _trailing_keyword_begins_command(prefix: str) -> bool:
    """Return whether the words ending *prefix* put a command after them.

    A keyword such as `if` only introduces a command when it is itself in
    command position. `echo then` ends with a keyword, but that keyword is an
    argument, so the following word is an argument too. Walk back over the
    trailing keyword chain until a separator or a non-keyword word decides it.
    """
    words = prefix.split()
    end = len(prefix)
    for word in reversed(words):
        index = prefix.rfind(word, 0, end)
        if word not in _COMMAND_KEYWORDS:
            return False
        if _separator_ends(prefix[:index].rstrip()):
            return True
        end = index
    return False


def _line_runs_prune_command(line: str) -> bool:
    """Return whether *line* runs `uv cache prune` at command position.

    A mention in an argument list is not a call, whether unquoted
    (`echo uv cache prune`), double-quoted (`echo "uv cache prune"`) or
    single-quoted. A match that is shell code counts when it starts the line,
    follows a shell separator or a command substitution opener, or follows a
    keyword that is itself in command position; a separator inside quotes does
    not count.
    """
    for match in _UV_PRUNE_COMMAND.finditer(line):
        if not _is_shell_code(line, match.start()):
            continue
        prefix = line[: match.start()].rstrip()
        if _separator_ends(prefix):
            return True
        if _trailing_keyword_begins_command(prefix):
            return True
    return False


def _script_runs_prune(script: str) -> bool:
    """Return whether *script* executes `uv cache prune` somewhere."""
    return any(_line_runs_prune_command(line) for line in _executable_lines(script))


def _prune_script_at_pin() -> str:
    """Return the shared prune script's content at the pinned revision."""
    blob = _git("show", f"{_pinned_sha()}:.github/scripts/prune_uv_cache.sh")
    assert blob.returncode == 0, blob.stderr
    return blob.stdout


def _runs_uv_cache_prune(step_script: str, script: str) -> bool:
    """Return whether a prune step runs `uv cache prune`, inline or via its script.

    Later revisions move the command into `.github/scripts/prune_uv_cache.sh`,
    so a step that only calls that script is judged by *script*, the shared
    script's content at the pinned revision. Comments and `echo` lines do not
    count: an executable call site is the evidence.
    """
    if _script_runs_prune(step_script):
        return True
    return _delegates_to_prune_script(step_script) and _script_runs_prune(script)


def test_a_run_that_only_echoes_the_prune_script_is_refused() -> None:
    """Printing the script's name must not pass the delegation contract."""
    assert not _runs_uv_cache_prune("echo prune_uv_cache.sh", "uv cache prune")


def test_a_run_that_only_prints_uv_cache_prune_is_refused() -> None:
    """A printed command is not an inline call site."""
    assert not _runs_uv_cache_prune('echo "uv cache prune"', "echo 'none'")
    assert not _runs_uv_cache_prune("echo 'uv cache prune'", "echo 'none'")
    assert not _runs_uv_cache_prune("echo uv cache prune", "echo 'none'")


def test_a_quoted_separator_does_not_make_a_printed_command_a_call() -> None:
    """A separator inside quotes is literal text, not a command boundary."""
    printed = 'echo "Pruning; uv cache prune"'

    assert not _runs_uv_cache_prune(printed, "echo 'none'")


def test_a_keyword_argument_does_not_make_a_printed_command_a_call() -> None:
    """A keyword used as an argument does not introduce a command."""
    assert not _runs_uv_cache_prune("echo then uv cache prune", "echo 'none'")
    assert not _runs_uv_cache_prune("echo if uv cache prune", "echo 'none'")


def test_an_escaped_separator_does_not_make_a_printed_command_a_call() -> None:
    """An escaped separator is literal text, not a command boundary."""
    assert not _runs_uv_cache_prune(r"echo \; uv cache prune", "echo 'none'")
    assert not _runs_uv_cache_prune(r"echo \; then uv cache prune", "echo 'none'")


def test_a_delegated_script_that_only_prints_uv_cache_prune_is_refused() -> None:
    """A delegated script that only prints the command prunes nothing."""
    step = 'bash "${{ github.action_path }}/../../scripts/prune_uv_cache.sh"'
    assert not _runs_uv_cache_prune(step, 'echo "uv cache prune"')
    assert not _runs_uv_cache_prune(step, 'echo "Pruning; uv cache prune"')
    assert not _runs_uv_cache_prune(step, "echo then uv cache prune")
    assert not _runs_uv_cache_prune(step, r"echo \; uv cache prune")


def test_a_commented_out_prune_command_is_refused() -> None:
    """Text after a word-boundary `#` is a comment, not a call."""
    assert not _runs_uv_cache_prune("echo done # uv cache prune", "echo 'none'")


def test_inline_and_delegated_prune_commands_are_accepted() -> None:
    """Genuine inline and delegated call sites still pass."""
    script = "if uv cache prune; then :; fi"
    delegated = "bash .github/scripts/prune_uv_cache.sh"

    assert _runs_uv_cache_prune("uv cache prune --ci", "echo 'none'")
    assert _runs_uv_cache_prune('output="$(uv cache prune 2>&1)"', "echo 'none'")
    assert _runs_uv_cache_prune('echo "$(uv cache prune)"', "echo 'none'")
    assert _runs_uv_cache_prune('echo "done"; uv cache prune', "echo 'none'")
    assert _runs_uv_cache_prune(r"echo \;; uv cache prune", "echo 'none'")
    assert _runs_uv_cache_prune("if ! uv cache prune; then :; fi", "echo 'none'")
    assert _runs_uv_cache_prune(delegated, script)


def test_pinned_revision_prunes_before_its_first_script() -> None:
    """The pinned revision must prune after setup-uv and before `uv run`.

    This is the later-restore boundary: when the calling workflow restored a
    cache under its own setup-uv, the nested setup-uv can miss its key and
    inherit that directory. A prune placed after the first script, or one
    before setup-uv, would leave the mold and OpenBSD scripts exposed.
    """
    steps = _pinned_steps()
    names = [step.get("name") for step in steps]

    setup_uv_index = names.index("Install uv")
    prune_index = names.index(UV_PRUNE_STEP)
    prune_script = steps[prune_index].get("run")
    assert isinstance(prune_script, str)
    assert _runs_uv_cache_prune(prune_script, _prune_script_at_pin()), (
        f"pinned prune step does not run `uv cache prune`: {prune_script!r}"
    )
    first_script = next(
        index
        for index, step in enumerate(steps)
        if isinstance(step.get("run"), str)
        and "uv run" in step["run"]
        and index != prune_index
    )

    assert setup_uv_index < prune_index < first_script, (
        f"pinned setup-rust order is setup-uv={setup_uv_index}, "
        f"prune={prune_index}, first script={first_script}; the prune must "
        f"sit between them"
    )
