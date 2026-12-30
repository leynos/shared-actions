"""Fingerprint tracked merge-tree inputs and compare exact lane receipts."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path


def _valid_patterns(patterns: object) -> bool:
    """Require a non-empty list of non-empty shell patterns."""
    if not isinstance(patterns, list) or not patterns:
        return False
    return all(isinstance(pattern, str) and pattern for pattern in patterns)


def _lane_rules(manifest: str, lane: str) -> dict[str, list[str]] | None:
    """Accept a manifest only when all lanes declare valid patterns."""
    rules = json.loads(manifest)
    if not isinstance(rules, dict) or lane not in rules:
        return None
    if not all(_valid_patterns(paths) for paths in rules.values()):
        return None
    return rules


def _entry_applies(entry: bytes, rules: dict[str, list[str]], lane: str) -> bool | None:
    """Return lane membership, or no decision for an unclaimed path."""
    _, _, raw = entry.partition(b"\t")
    if not raw:
        return None
    path = os.fsdecode(raw)
    owners = {
        name
        for name, patterns in rules.items()
        if any(fnmatchcase(path, pattern) for pattern in patterns)
    }
    if not owners:
        return None
    return bool(owners.intersection({lane, "*"})) or path.startswith(".github/")


def fingerprint(tree: bytes, manifest: str, lane: str, definition: str) -> str | None:
    """Hash Git entries for one lane, declining reuse on incomplete coverage.

    Parameters
    ----------
    tree : bytes
        Recursive, NUL-delimited git ls-tree output.
    manifest : str
        JSON mapping lanes to repository-relative shell patterns.
    lane : str
        Lane to evaluate.
    definition : str
        Tool pins, runtime identity and selector revision.

    Returns
    -------
    str or None
        Digest or no candidate when any entry is unclaimed.
    """
    rules = _lane_rules(manifest, lane)
    if rules is None or not definition.strip():
        return None
    if not tree.endswith(b"\0"):
        return None
    digest = hashlib.sha256(json.dumps([manifest, lane, definition]).encode())
    selected = False
    for entry in tree.removesuffix(b"\0").split(b"\0"):
        applies = _entry_applies(entry, rules, lane)
        if applies is None:
            return None
        if applies:
            digest.update(b"\0" + entry)
            selected = True
    return digest.hexdigest() if selected else None


def _key() -> None:
    """Bind the plan to this action implementation and the caller's execution scope."""
    root = Path(__file__).parent
    revision = hashlib.sha256()
    for source in (root / "action.yml", Path(__file__)):
        with source.open("rb") as stream:
            hashlib.file_digest(stream, lambda: revision)
    env = os.environ
    scope = [
        env[name]
        for name in (
            "GITHUB_REPOSITORY",
            "GITHUB_REF",
            "GITHUB_WORKFLOW",
            "RUNNER_OS",
            "RUNNER_ARCH",
            "LANE_DEFINITION",
        )
    ]
    try:
        key = fingerprint(
            sys.stdin.buffer.read(),
            env["MANIFEST"],
            env["LANE"],
            json.dumps([revision.hexdigest(), scope]),
        )
    except json.JSONDecodeError:
        key = None
    if not key:
        return
    if env["LANE_DEFINITION"].strip() and env["LANE"].strip():
        with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(f"key={key}", file=output)


def _report() -> None:
    """Accept only a first-attempt green from an exact cache hit."""
    env = os.environ
    key = env["KEY"]
    receipt = Path(env["RECEIPT"])
    decision = "run"
    detail = "No matching green receipt."
    exact_hit = key and env["EXACT"] == "true"
    if exact_hit and receipt.is_file():
        value = receipt.read_bytes()
        match = re.fullmatch(rb"([0-9a-f]{64}) green ([0-9]+) 1", value)
        if match and match[1].decode() == key:
            source = match[2].decode()
            decision = "reuse"
            detail = f"Matching green from run {source}, attempt 1, input {key}."
    with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"decision={decision}", file=output)
    with Path(env["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        print(f"Lane plan: {decision}. {detail}", file=summary)


if __name__ == "__main__":
    if sys.argv[1] == "key":
        _key()
    else:
        _report()
