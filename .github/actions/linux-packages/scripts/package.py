#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "cyclopts>=2.9,<3.0",
#   "plumbum>=1.8,<2.0",
#   "pyyaml>=6.0,<7.0",
#   "typer>=0.9,<1.0",
#   "syspath-hack>=0.4.0,<0.5.0",
# ]
# ///
"""
Minimal nFPM packager for Rust binaries, with manpage support.

Examples
--------
  uv run package.py --bin-name rust-toy-app \
    --target x86_64-unknown-linux-gnu --version 1.2.3 \
    --formats deb rpm \
    --man-paths doc/rust-toy-app.1 doc/rust-toy-app-subcmd.1

Assumes the binary already exists at:
  target/<target>/release/<bin-name>
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import sys
import typing as typ
from pathlib import Path

import cyclopts
import yaml
from cyclopts import App, Parameter
from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    from .additional_files import (
        AdditionalFile,
        coerce_additional_files,
        resolve_additional_sources,
    )
    from .architectures import UnsupportedTargetError, nfpm_arch_for_target
    from .package_contents import (
        PackageContentsSpec,
        plan_package_contents,
        stage_package_contents,
    )
    from .packaging_errors import PackagingError
    from .script_utils import (
        ensure_directory,
        ensure_exists,
        get_command,
        run_cmd,
    )
else:  # pragma: no cover - runtime fallback when executed as a script
    try:
        from .additional_files import (
            coerce_additional_files,
            resolve_additional_sources,
        )
        from .architectures import UnsupportedTargetError, nfpm_arch_for_target
        from .package_contents import (
            PackageContentsSpec,
            plan_package_contents,
            stage_package_contents,
        )
        from .packaging_errors import PackagingError
        from .script_utils import (
            ensure_directory,
            ensure_exists,
            get_command,
            run_cmd,
        )
    except ImportError:  # pragma: no cover - fallback for direct execution
        from additional_files import coerce_additional_files, resolve_additional_sources
        from package_contents import (
            PackageContentsSpec,
            plan_package_contents,
            stage_package_contents,
        )
        from packaging_errors import PackagingError
        from script_utils import load_script_helpers

        helpers = load_script_helpers()
        ensure_directory = helpers.ensure_directory
        ensure_exists = helpers.ensure_exists
        get_command = helpers.get_command
        run_cmd = helpers.run_cmd
        arch_helpers = typ.cast("typ.Any", __import__("architectures"))
        nfpm_arch_for_target = arch_helpers.nfpm_arch_for_target
        UnsupportedTargetError = arch_helpers.UnsupportedTargetError


app = App()
_env_config = cyclopts.config.Env("INPUT_", command=False)
existing_config = getattr(app, "config", ()) or ()
app.config = (*tuple(existing_config), _env_config)


def _fail(message: str, *, code: int = 2) -> typ.NoReturn:
    """Print *message* to stderr and exit with status *code*."""
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


class OctalInt(int):
    """Integer subclass that renders as a zero-padded octal literal."""

    _octal_width: int

    def __new__(cls, value: int, *, width: int = 4) -> OctalInt:
        """Initialize the integer and remember the desired octal width."""
        obj = super().__new__(cls, value)
        obj._octal_width = width
        return obj


def _ensure_executable_permissions(path: Path) -> int | None:
    """Ensure ``path`` is executable on POSIX systems without clobbering other bits.

    Returns the resulting numeric mode when it can be determined, or ``None`` when
    execution permissions are not adjusted (e.g. on Windows) or when the current
    file mode cannot be read.
    """
    if os.name == "nt":  # pragma: no cover - exercised on Windows runners only
        return None

    try:
        current_mode = path.stat().st_mode
    except OSError:  # pragma: no cover - defensive guard for transient IO errors
        return None

    exec_bits = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    desired_mode = current_mode | exec_bits
    if desired_mode == current_mode:
        return current_mode

    path.chmod(desired_mode)
    return desired_mode


def _represent_octal_int(dumper: yaml.Dumper, data: OctalInt) -> yaml.ScalarNode:
    """Represent *data* as a YAML int in zero-padded octal."""
    width = getattr(data, "_octal_width", 4)
    return dumper.represent_scalar(
        "tag:yaml.org,2002:int", format(int(data), f"0{width}o")
    )


yaml.SafeDumper.add_representer(OctalInt, _represent_octal_int)


def normalize_file_modes(entries: list[dict[str, typ.Any]]) -> list[dict[str, typ.Any]]:
    """Convert string ``mode`` values to octal-preserving integers."""
    normalized: list[dict[str, typ.Any]] = []
    for entry in entries:
        new_entry = dict(entry)
        file_info = entry.get("file_info")
        if file_info:
            new_info = dict(file_info)
            mode = new_info.get("mode")
            if isinstance(mode, str):
                cleaned = mode.strip()
                try:
                    value = int(cleaned, 8)
                except ValueError as exc:
                    target_desc = new_entry.get("dst") or new_entry.get("src", "entry")
                    raise PackagingError.invalid_mode(mode, target_desc) from exc
                new_info["mode"] = OctalInt(value, width=len(cleaned))
            new_entry["file_info"] = new_info
        normalized.append(new_entry)
    return normalized


def _coerce_optional_path(
    value: Path | None, env_var: str, *, fallback: Path | None = None
) -> Path | None:
    """Return a cleaned path, honouring blank environment overrides."""
    raw = os.environ.get(env_var)
    if raw is not None and not raw.strip():
        return fallback
    if value is None:
        return fallback
    text = str(value).strip()
    return fallback if not text else Path(text)


def _coerce_path_list(values: list[Path] | None, env_var: str) -> list[Path]:
    """Return cleaned path list honouring blank env defaults."""
    raw = os.environ.get(env_var)
    if raw is not None and not raw.strip():
        return []
    cleaned: list[Path] = []
    for value in values or []:
        text = str(value).strip()
        if not text:
            continue
        cleaned.append(Path(text))
    return cleaned


def _licence_path() -> Path | None:
    """Return the workspace ``LICENSE`` file when it exists."""
    licence_file = Path("LICENSE")
    return licence_file if licence_file.exists() else None


def _additional_sources(value: str | None) -> list[AdditionalFile]:
    """Resolve the additional-files input into install entries."""
    return resolve_additional_sources(coerce_additional_files(value))


def _normalize_list(values: list[str] | None, *, default: list[str]) -> list[str]:
    """Split *values*, or *default* when ``None``, into unique non-empty tokens.

    Tokens are separated by whitespace or commas and keep their first-seen
    order.
    """
    entries: list[str] = []
    source = values if values is not None else default
    for item in source:
        for token in re.split(r"[\s,]+", item.strip()):
            if not token:
                continue
            if token not in entries:
                entries.append(token)
    return entries


class _PackagePaths(typ.NamedTuple):
    """Resolved filesystem paths used for one packaging run."""

    binary_root: Path
    outdir: Path
    config_out: Path
    man_stage: Path


class _PackageIdentity(typ.NamedTuple):
    """Validated package identity and target values."""

    bin_name: str
    package_name: str
    version: str
    target: str
    release: str
    arch: str


class _PackageMetadata(typ.NamedTuple):
    """Optional package metadata recorded in the nFPM manifest."""

    section: str
    maintainer: str
    homepage: str
    license: str
    description: str


class _PackageDepends(typ.NamedTuple):
    """Runtime dependency lists for the supported package formats."""

    deb: list[str]
    rpm: list[str]


def _clean(value: str | None) -> str:
    """Return *value* stripped, or an empty string when omitted."""
    return (value or "").strip()


def _require_bin_name(bin_name: str) -> str:
    """Return the stripped binary name, raising when it is empty."""
    value = bin_name.strip()
    if not value:
        raise PackagingError.missing_bin()
    return value


def _package_name(package_name: str | None, bin_name: str) -> str:
    """Return the package identifier, defaulting to *bin_name*."""
    return (package_name or bin_name).strip() or bin_name


def _version(version: str) -> str:
    """Return the version without a leading ``v``, raising when empty."""
    value = version.strip().lstrip("v")
    if not value:
        raise PackagingError.missing_version()
    return value


def _target(target: str) -> str:
    """Return the target triple, defaulting when blank."""
    return target.strip() or "x86_64-unknown-linux-gnu"


def _release(release: str | None) -> str:
    """Return the package release, defaulting to ``1``."""
    return (release or "1").strip() or "1"


def _architecture(arch: str | None, target: str) -> str:
    """Return the nFPM architecture for *arch* or *target*."""
    cleaned = _clean(arch)
    try:
        return cleaned or nfpm_arch_for_target(target)
    except UnsupportedTargetError as exc:
        raise PackagingError.unsupported_target(target) from exc


def _resolve_path(value: Path | None, env_var: str, fallback: Path) -> Path:
    """Return a configured path, falling back when blank or omitted."""
    return _coerce_optional_path(value, env_var, fallback=fallback) or fallback


def _resolve_paths(
    binary_dir: Path | None,
    outdir: Path | None,
    config_out: Path | None,
    man_stage: Path | None,
) -> _PackagePaths:
    """Return the resolved path set for one packaging run."""
    return _PackagePaths(
        binary_root=_resolve_path(binary_dir, "INPUT_BINARY_DIR", Path("target")),
        outdir=_resolve_path(outdir, "INPUT_OUTDIR", Path("dist")),
        config_out=_resolve_path(
            config_out, "INPUT_CONFIG_PATH", Path("dist/nfpm.yaml")
        ),
        man_stage=_resolve_path(man_stage, "INPUT_MAN_STAGE", Path("dist/.man")),
    )


def _prepare_binary(binary_root: Path, target: str, bin_name: str) -> Path:
    """Return the built binary path after making it executable."""
    bin_path = binary_root / target / "release" / bin_name
    ensure_exists(bin_path, "built binary not found; build first")
    source_mode = _ensure_executable_permissions(bin_path)
    if source_mode is None:
        source_mode = bin_path.stat().st_mode
    print(
        f"DEBUG: Source binary permissions: {oct(stat.S_IMODE(source_mode))}",
        file=sys.stderr,
    )
    return bin_path


def _normalize_depends(
    deb_depends: list[str] | None, rpm_depends: list[str] | None
) -> _PackageDepends:
    """Return normalized Debian and RPM dependency lists."""
    deb = _normalize_list(deb_depends, default=[])
    rpm = (
        _normalize_list(rpm_depends, default=[])
        if rpm_depends is not None
        else list(deb)
    )
    return _PackageDepends(deb=deb, rpm=rpm)


def _build_config(
    identity: _PackageIdentity,
    contents: list[dict[str, typ.Any]],
    depends: _PackageDepends,
    metadata: _PackageMetadata,
) -> dict[str, typ.Any]:
    """Return the nFPM configuration document."""
    return {
        "name": identity.package_name,
        "arch": identity.arch,
        "platform": "linux",
        "version": identity.version,
        "release": identity.release,
        "section": metadata.section,
        "priority": "optional",
        "maintainer": metadata.maintainer,
        "homepage": metadata.homepage,
        "license": metadata.license,
        "description": metadata.description,
        "disable_globbing": True,
        "contents": normalize_file_modes(contents),
        "overrides": {
            "deb": {"depends": depends.deb},
            "rpm": {"depends": depends.rpm},
        },
    }


def _handle_format_failure(
    error: ProcessExecutionError, fmt: str, *, single_format: bool
) -> int:
    """Report a failed format and return its exit code."""
    retcode = int(error.retcode or 1)
    print(
        f"error: nfpm failed for format '{fmt}' (exit {retcode})",
        file=sys.stderr,
    )
    if single_format:
        raise SystemExit(retcode) from error
    return retcode


def _run_format(fmt: str, paths: _PackagePaths, *, single_format: bool) -> int | None:
    """Build one format, returning its failure code when it should continue."""
    cmd = get_command("nfpm")[
        "package",
        "--packager",
        fmt,
        "-f",
        str(paths.config_out),
        "-t",
        str(paths.outdir),
    ]
    print(f"→ {shlex.join(cmd.formulate())}")
    try:
        run_cmd(cmd)
    except ProcessExecutionError as error:
        return _handle_format_failure(error, fmt, single_format=single_format)
    print(f"✓ built {fmt} packages in {paths.outdir}")
    return None


def _report_failures(failures: list[tuple[str, int]]) -> None:
    """Print every format failure and exit with the first failure's code."""
    for fmt, retcode in failures:
        print(
            f"format '{fmt}' failed with exit code {retcode}",
            file=sys.stderr,
        )
    if failures:
        raise SystemExit(failures[0][1])


def _resolve_formats(formats: list[str] | None) -> list[str]:
    """Return the requested package formats, defaulting to ``deb``."""
    resolved = _normalize_list(formats, default=["deb"])
    if not resolved:
        raise PackagingError.missing_formats()
    return resolved


def _run_nfpm(paths: _PackagePaths, resolved_formats: list[str], bin_name: str) -> None:
    """Build every requested format and report deb contents."""
    failures: list[tuple[str, int]] = []
    single_format = len(resolved_formats) == 1
    for fmt in resolved_formats:
        retcode = _run_format(fmt, paths, single_format=single_format)
        if retcode is not None:
            failures.append((fmt, retcode))
    _report_failures(failures)
    if "deb" in resolved_formats:
        _debug_deb_contents(paths.outdir, bin_name)


def _debug_deb_contents(outdir: Path, bin_name: str) -> None:
    """Print the packaged binary entries from each .deb for diagnostics."""
    deb_files = list(outdir.glob("*.deb"))
    if not deb_files:
        return
    try:
        dpkg_deb = get_command("dpkg-deb")
        for deb_path in deb_files:
            print(f"DEBUG: Inspecting {deb_path.name}", file=sys.stderr)
            _, stdout, _ = dpkg_deb["--contents", str(deb_path)].run()
            for line in stdout.splitlines():
                if bin_name in line:
                    print(f"DEBUG: {line}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001  # pragma: no cover - debug output only
        print(f"DEBUG: Package inspection failed: {e}", file=sys.stderr)


def _aliases_config_path(source: Path, config_out: Path, config_resolved: Path) -> bool:
    """Return whether *source* aliases the resolved config output."""
    try:
        if source.resolve() == config_resolved:
            return True
        return config_out.exists() and config_out.samefile(source)
    except OSError as exc:
        raise PackagingError.path_inspection_failed(source) from exc


def _ensure_config_not_source(
    config_out: Path, contents: list[dict[str, typ.Any]]
) -> None:
    """Raise when *config_out* is also a source staged for packaging."""
    config_resolved = config_out.resolve()
    for entry in contents:
        if _aliases_config_path(Path(entry["src"]), config_out, config_resolved):
            raise PackagingError.config_source_collision(config_resolved)


def _ensure_outputs_not_sources(
    outdir: Path,
    formats: list[str],
    contents: list[dict[str, typ.Any]],
) -> None:
    """Raise when a packaged source is a direct package-output file."""
    outdir_resolved = outdir.resolve()
    suffixes = {f".{fmt}" for fmt in formats}
    for entry in contents:
        source = Path(entry["src"])
        try:
            resolved = source.resolve()
            is_output = (
                resolved.parent == outdir_resolved and resolved.suffix in suffixes
            )
        except OSError as exc:
            raise PackagingError.path_inspection_failed(source) from exc
        if is_output:
            raise PackagingError.output_source_collision(resolved)


def _write_config(config: dict[str, typ.Any], config_out: Path) -> None:
    """Write *config* to *config_out* as YAML."""
    config_out.write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"Wrote {config_out}")


# @codescene(disable:"Excess Number of Function Arguments")
# main's keyword arguments are the stable CLI and environment contract for this
# entry point. The issue adds one required input to a long-standing parameter
# list that already exceeded the advisory threshold.
@app.default
def main(
    *,
    package_name: str | None = None,
    bin_name: typ.Annotated[str, Parameter(required=True)],
    target: str = "x86_64-unknown-linux-gnu",
    version: typ.Annotated[str, Parameter(required=True)],
    formats: list[str] | None = None,
    release: str | None = None,
    arch: str | None = None,
    maintainer: str | None = None,
    homepage: str | None = None,
    license_: typ.Annotated[str | None, Parameter(env_var="INPUT_LICENSE")] = None,
    section: str | None = None,
    description: str | None = None,
    man_paths: typ.Annotated[
        list[Path] | None, Parameter(env_var="INPUT_MAN_PATHS")
    ] = None,
    man_section: str | None = None,
    man_stage: Path | None = None,
    additional_files: typ.Annotated[
        str | None, Parameter(env_var="INPUT_ADDITIONAL_FILES")
    ] = None,
    outdir: Path | None = None,
    binary_dir: Path | None = None,
    config_out: typ.Annotated[
        Path | None, Parameter(env_var="INPUT_CONFIG_PATH")
    ] = None,
    deb_depends: list[str] | None = None,
    rpm_depends: list[str] | None = None,
) -> None:
    """Build packages for a Rust binary using nFPM configuration derived from inputs."""
    bin_value = _require_bin_name(bin_name)
    package_value = _package_name(package_name, bin_value)
    version_value = _version(version)
    target_value = _target(target)
    identity = _PackageIdentity(
        bin_name=bin_value,
        package_name=package_value,
        version=version_value,
        target=target_value,
        release=_release(release),
        arch=_architecture(arch, target_value),
    )
    resolved_formats = _resolve_formats(formats)

    paths = _resolve_paths(binary_dir, outdir, config_out, man_stage)
    bin_path = _prepare_binary(paths.binary_root, target_value, bin_value)
    ensure_directory(paths.outdir)
    ensure_directory(paths.config_out.parent)

    man_sources = _coerce_path_list(man_paths, "INPUT_MAN_PATHS")
    plan = plan_package_contents(
        PackageContentsSpec(
            bin_path=bin_path,
            bin_name=bin_value,
            package_name=package_value,
            licence_path=_licence_path(),
            man_sources=man_sources,
            man_section=(man_section or "1").strip() or "1",
            man_stage=paths.man_stage,
            additional_files=_additional_sources(additional_files),
        )
    )
    contents = stage_package_contents(plan)
    metadata = _PackageMetadata(
        section=_clean(section),
        maintainer=_clean(maintainer),
        homepage=_clean(homepage),
        license=_clean(license_),
        description=_clean(description),
    )
    config = _build_config(
        identity,
        contents,
        _normalize_depends(deb_depends, rpm_depends),
        metadata,
    )
    _ensure_config_not_source(paths.config_out, contents)
    _ensure_outputs_not_sources(paths.outdir, resolved_formats, contents)
    _write_config(config, paths.config_out)

    _run_nfpm(paths, resolved_formats, bin_value)


def run() -> None:
    """Execute the CLI, mapping packaging errors to user-friendly exits."""
    try:
        app()
    except PackagingError as exc:
        _fail(str(exc))


if __name__ == "__main__":
    run()
