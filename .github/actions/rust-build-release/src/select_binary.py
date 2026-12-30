"""Select the release binary from Cargo's resolved package targets."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _select_binary(manifest: Path) -> str:
    """Prefer the selected package's default run target over its sole binary."""
    metadata = json.load(sys.stdin)
    for package in metadata["packages"]:
        if Path(package["manifest_path"]).resolve() != manifest:
            continue
        names = [
            target["name"] for target in package["targets"] if "bin" in target["kind"]
        ]
        default = package.get("default_run")
        if default in names:
            return default
        if len(names) == 1:
            return names[0]
        break
    message = f"Cannot select a unique binary for {manifest}. Set bin-name."
    raise SystemExit(message)


if __name__ == "__main__":
    print(_select_binary(Path(sys.argv[1]).resolve()))
