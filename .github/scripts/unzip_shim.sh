#!/usr/bin/env bash
# Stand in for `unzip` where the host has none.
#
# The pinned upstream cargo-binstall installer unpacks its Windows archive with
# a bare `unzip <archive>.zip` in the current directory, and the hosted Windows
# image's Git Bash has no `unzip`. install_binstall.sh puts a copy of this
# script named `unzip` on PATH for that one call. It supports only that call:
# one archive, unpacked into the current directory.
#
# Two routes, in order: Windows' own bsdtar (System32\tar.exe), which reads
# zips, then Python's `zipfile`. GNU tar, which Git Bash puts first on PATH,
# cannot read a zip, so it is never used.

set -euo pipefail

archive="${1:?unzip shim: no archive named}"

if [ -n "${SYSTEMROOT:-}" ] && command -v cygpath >/dev/null 2>&1; then
  bsdtar="$(cygpath -u "$SYSTEMROOT")/System32/tar.exe"
  if [ -x "$bsdtar" ]; then
    exec "$bsdtar" -xf "$archive"
  fi
fi

# `zipfile` drops the permission bits a zip records, so the unpacked files are
# marked executable afterwards; the installer runs the binary it unpacks. On
# Windows the `.exe` suffix decides, and the chmod is harmless.
for python in python3 python; do
  if command -v "$python" >/dev/null 2>&1; then
    exec "$python" - "$archive" <<'PYTHON'
import os
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    archive.extractall(".")
    for member in archive.infolist():
        if not member.is_dir():
            mode = os.stat(member.filename).st_mode
            os.chmod(member.filename, mode | 0o111)
PYTHON
  fi
done

echo "unzip shim: neither Windows bsdtar nor Python is available to unpack $archive" >&2
exit 1
