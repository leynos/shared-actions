"""Shared helpers for GitHub Actions scripts."""

from __future__ import annotations

import os
from pathlib import Path


def _is_dashed_input_key(key: str, prefix: str, alt_prefix: str) -> bool:
    """Return True if key is a dashed variant of an input key."""
    if not key.startswith((prefix, alt_prefix)):
        return False
    return "-" in key


def _should_update_normalized(normalized: str, *, prefer_dashed: bool) -> bool:
    """Return True if the normalized key should be updated."""
    return prefer_dashed or normalized not in os.environ


def _collect_normalization_updates(
    prefix: str, alt_prefix: str, *, prefer_dashed: bool
) -> tuple[dict[str, str], list[str]]:
    """Scan os.environ for dashed input keys and collect normalization updates.

    Returns a tuple of (updates, removals) where updates is a dict of normalized
    keys to values, and removals is a list of original dashed keys to remove.
    """
    updates: dict[str, str] = {}
    removals: list[str] = []

    for key, value in os.environ.items():
        if not _is_dashed_input_key(key, prefix, alt_prefix):
            continue
        normalized = key.replace("-", "_")
        if _should_update_normalized(normalized, prefer_dashed=prefer_dashed):
            updates[normalized] = value
        removals.append(key)

    return updates, removals


def _apply_normalization_updates(updates: dict[str, str], removals: list[str]) -> None:
    """Apply normalization updates to os.environ."""
    for key, value in updates.items():
        os.environ[key] = value
    for key in removals:
        os.environ.pop(key, None)


def normalize_input_env(prefix: str = "INPUT_", *, prefer_dashed: bool = False) -> None:
    """Normalize INPUT_ environment variables to avoid duplicate keys.

    Scans for environment variables with dashed keys (e.g., INPUT-FOO-BAR or
    INPUT_FOO-BAR) and normalizes them to underscore keys (INPUT_FOO_BAR),
    removing the original dashed keys from the environment.

    Parameters
    ----------
    prefix : str, default="INPUT_"
        The environment variable prefix to normalize.
    prefer_dashed : bool, default=False
        If True, dashed variants override existing underscore keys.
        If False, existing underscore keys are preserved.

    Notes
    -----
    This function modifies ``os.environ`` in place. All dashed variants are
    removed after normalization, regardless of the prefer_dashed setting.
    """
    alt_prefix = prefix.replace("_", "-")
    updates, removals = _collect_normalization_updates(
        prefix, alt_prefix, prefer_dashed=prefer_dashed
    )
    _apply_normalization_updates(updates, removals)


def file_record(name: str, value: str, *, delimiter: str | None = None) -> str:
    """Encode one GitHub environment or output file record.

    Parameters
    ----------
    name : str
        Trusted field name supplied by the action.
    value : str
        Literal data. CRLF and bare CR are normalised to LF.

    delimiter : str, optional
        Preferred marker for consumers that always require a delimited record.
        The writer extends the marker until it cannot terminate the payload.

    Returns
    -------
    str
        A newline-terminated assignment or a delimited multiline record.

    Examples
    --------
    >>> print(file_record("name", "a=b"), end="")
    name=a=b
    """
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if delimiter is None and "\n" not in value:
        return f"{name}={value}\n"
    lines = set(value.split("\n"))
    marker = delimiter or "EOF"
    while marker in lines:
        marker += "_"
    return f"{name}<<{marker}\n{value}\n{marker}\n"


def append_output(name: str, value: str, *, destination: str = "GITHUB_OUTPUT") -> None:
    """Append one record if the runner supplied a destination.

    Parameters
    ----------
    name : str
        Action-defined output or environment variable name.
    value : str
        Value to encode using :func:`file_record`.
    destination : str, optional
        Environment variable naming the runner file, normally
        ``GITHUB_OUTPUT`` or ``GITHUB_ENV``.
    """
    target = os.environ.get(destination)
    if not target:
        return
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(file_record(name, value))
