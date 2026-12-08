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

import gzip
import os
import re
import shlex
import stat
import sys
import typing as typ
from pathlib import Path, PurePosixPath

import cyclopts
import yaml
from cyclopts import App, Parameter
from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    from .architectures import UnsupportedTargetError, nfpm_arch_for_target
    from .script_utils import (
        ensure_directory,
        ensure_exists,
        get_command,
        run_cmd,
    )
else:  # pragma: no cover - runtime fallback when executed as a script
    try:
        from .architectures import UnsupportedTargetError, nfpm_arch_for_target
        from .script_utils import (
            ensure_directory,
            ensure_exists,
            get_command,
            run_cmd,
        )
    except ImportError:  # pragma: no cover - fallback for direct execution
        from script_utils import load_script_helpers

        helpers = load_script_helpers()
        ensure_directory = helpers.ensure_directory
        ensure_exists = helpers.ensure_exists
        get_command = helpers.get_command
        run_cmd = helpers.run_cmd
        arch_helpers = typ.cast("typ.Any", __import__("architectures"))
        nfpm_arch_for_target = arch_helpers.nfpm_arch_for_target
        UnsupportedTargetError = arch_helpers.UnsupportedTargetError


class PackagingError(RuntimeError):
    """Raised when packaging inputs cannot be processed."""

    @classmethod
    def unsupported_target(cls, target: str) -> PackagingError:
        """Return an error describing an unsupported target triple."""
        return cls(f"unsupported target triple: {target}")

    @classmethod
    def invalid_mode(cls, mode: str, target_desc: str) -> PackagingError:
        """Return an error describing an invalid file mode entry."""
        return cls(f"invalid file mode '{mode}' for {target_desc}")

    @classmethod
    def missing_bin(cls) -> PackagingError:
        """Return an error indicating the binary name input was omitted."""
        return cls("bin-name input is required")

    @classmethod
    def missing_version(cls) -> PackagingError:
        """Return an error indicating the version input was omitted."""
        return cls("version input is required")

    @classmethod
    def missing_formats(cls) -> PackagingError:
        """Return an error describing a missing packaging format list."""
        return cls("no packaging formats provided")

    @classmethod
    def invalid_additional_file(cls, spec: str, reason: str) -> PackagingError:
        """Return an error describing an invalid additional file mapping."""
        return cls(f"invalid additional file '{spec}': {reason}")

    @classmethod
    def missing_additional_source(cls, spec: str, source: Path) -> PackagingError:
        """Return an error when an additional file source cannot be resolved."""
        return cls(f"additional file source not found for '{spec}': {source}")

    @classmethod
    def additional_source_not_file(cls, spec: str, source: Path) -> PackagingError:
        """Return an error when an additional file source is not a regular file."""
        return cls(
            f"additional file source is not a regular file for '{spec}': {source}"
        )

    @classmethod
    def additional_destination_collision(
        cls, spec: str, destination: str
    ) -> PackagingError:
        """Return an error when an additional destination is already used."""
        return cls(
            "additional file destination collides with existing package "
            f"content for '{spec}': {destination}"
        )


SECTION_RE = re.compile(r"\.(\d[\w-]*)($|\.gz$)")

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


def infer_section(path: Path, default: str) -> str:
    """Extract the manpage section from ``path`` or fall back to ``default``."""
    m = SECTION_RE.search(path.name)
    return m.group(1) if m else default


def stem_without_section(filename: str) -> str:
    """Drop trailing .<section>(.gz)? once; keep the rest intact."""
    name = filename.removesuffix(".gz")
    return SECTION_RE.sub("", name)


def ensure_gz(src: Path, dst_dir: Path) -> Path:
    """Return a gzipped file path in ``dst_dir`` for ``src``."""
    if src.suffix == ".gz":
        return src
    ensure_directory(dst_dir)
    gz_path = dst_dir / f"{src.name}.gz"
    with (
        src.open("rb") as fin,
        gz_path.open("wb") as fout,
        gzip.GzipFile(
            filename="",
            fileobj=fout,
            mode="wb",
            mtime=0,
            compresslevel=9,
        ) as gz,
    ):
        gz.write(fin.read())
    return gz_path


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


def build_man_entries(
    man_sources: list[Path],
    default_section: str,
    stage_dir: Path,
) -> list[dict[str, typ.Any]]:
    """Return nFPM ``contents`` entries for the provided man pages."""
    if not man_sources:
        return []

    entries: list[dict[str, typ.Any]] = []
    stage = ensure_directory(stage_dir)
    for src in man_sources:
        ensure_exists(src, "manpage not found")
        section = infer_section(src, default_section)
        base_no_section = stem_without_section(src.name)
        dest_filename = f"{base_no_section}.{section}.gz"
        dest_path = f"/usr/share/man/man{section}/{dest_filename}"
        gz = ensure_gz(src, stage)
        entries.append(
            {
                "src": gz.as_posix(),
                "dst": dest_path,
                "file_info": {"mode": "0644"},
            }
        )
    return entries


def _parse_additional_file(spec: str) -> tuple[Path, str]:
    """Split one ``source|destination`` mapping into its parts."""
    source_text, separator, destination_text = spec.partition("|")
    if not separator:
        raise PackagingError.invalid_additional_file(
            spec, "expected 'source|destination'"
        )
    source_text = source_text.strip()
    destination_text = destination_text.strip()
    if not source_text or not destination_text:
        raise PackagingError.invalid_additional_file(
            spec, "source and destination are required"
        )
    if "|" in destination_text:
        raise PackagingError.invalid_additional_file(
            spec, "destination must not contain '|'"
        )
    return Path(source_text), destination_text


def _resolve_additional_source(spec: str, source: Path) -> tuple[Path, int]:
    """Resolve *source* strictly and return it with its permission bits."""
    try:
        resolved = source.resolve(strict=True)
        mode = stat.S_IMODE(resolved.stat().st_mode)
    except (OSError, RuntimeError) as exc:
        raise PackagingError.missing_additional_source(spec, source) from exc
    if not resolved.is_file():
        raise PackagingError.additional_source_not_file(spec, source)
    return resolved, mode


def _validate_additional_destination(spec: str, destination: str) -> str:
    """Return *destination* normalized, rejecting unsafe install paths."""
    path = PurePosixPath(destination)
    rules = (
        (not path.is_absolute(), "destination must be absolute"),
        (not path.name, "destination must name a file"),
        (destination.endswith("/"), "destination must not end with '/'"),
        (".." in path.parts, "destination must not contain '..'"),
    )
    for invalid, reason in rules:
        if invalid:
            raise PackagingError.invalid_additional_file(spec, reason)
    return path.as_posix()


def _destination_conflicts(destination: str, used: typ.Iterable[str]) -> bool:
    """Return whether *destination* duplicates or contains an assigned path."""
    path = PurePosixPath(destination)
    for other in used:
        other_path = PurePosixPath(other)
        if path == other_path:
            return True
        if path in other_path.parents or other_path in path.parents:
            return True
    return False


def build_additional_entries(
    values: list[str] | None,
    *,
    reserved_destinations: typ.Iterable[str] = (),
) -> list[dict[str, typ.Any]]:
    """Return nFPM ``contents`` entries for ``source|destination`` mappings.

    Each non-blank entry maps one source file to an absolute install path.
    Sources are resolved strictly, so a symlink to a regular file is accepted
    while broken links and directories are rejected. Destinations must be
    absolute, name a file, avoid ``..``, and neither duplicate nor contain a
    reserved or additional destination. Permission bits come from the source.
    """
    used = set(reserved_destinations)
    entries: list[dict[str, typ.Any]] = []
    for raw in values or []:
        spec = raw.strip()
        if not spec:
            continue
        source, destination = _parse_additional_file(spec)
        resolved, mode = _resolve_additional_source(spec, source)
        install_path = _validate_additional_destination(spec, destination)
        if _destination_conflicts(install_path, used):
            raise PackagingError.additional_destination_collision(spec, install_path)
        used.add(install_path)
        entries.append(
            {
                "src": resolved.as_posix(),
                "dst": install_path,
                "file_info": {"mode": format(mode, "04o")},
            }
        )
    return entries


class PackageContentsSpec(typ.NamedTuple):
    """Inputs required to assemble the nFPM package contents."""

    bin_path: Path
    bin_name: str
    package_name: str
    man_sources: list[Path]
    man_section: str
    man_stage: Path
    additional_files: list[str] | None


def build_package_contents(
    spec: PackageContentsSpec,
) -> list[dict[str, typ.Any]]:
    """Return the nFPM ``contents`` entries for every packaged file.

    The binary and optional project licence are added first, followed by man
    pages and caller-supplied additional files. Additional destinations are
    checked against every destination already assigned.
    """
    contents: list[dict[str, typ.Any]] = [
        {
            "src": spec.bin_path.as_posix(),
            "dst": f"/usr/bin/{spec.bin_name}",
            "file_info": {"mode": "0755"},
        }
    ]
    license_file = Path("LICENSE")
    if license_file.exists():
        contents.append(
            {
                "src": license_file.as_posix(),
                "dst": f"/usr/share/doc/{spec.package_name}/copyright",
                "file_info": {"mode": "0644"},
            }
        )

    man_entries = build_man_entries(spec.man_sources, spec.man_section, spec.man_stage)
    contents.extend(man_entries)
    reserved_destinations = [str(entry["dst"]) for entry in contents]
    contents.extend(
        build_additional_entries(
            spec.additional_files, reserved_destinations=reserved_destinations
        )
    )
    return contents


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


def _coerce_additional_files(env_var: str) -> list[str] | None:
    """Return non-blank ``source|destination`` lines from *env_var*."""
    raw = os.environ.get(env_var)
    if raw is None:
        return None
    specs = [line.strip() for line in raw.splitlines() if line.strip()]
    return specs or None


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
    outdir: Path | None = None,
    binary_dir: Path | None = None,
    config_out: typ.Annotated[
        Path | None, Parameter(env_var="INPUT_CONFIG_PATH")
    ] = None,
    deb_depends: list[str] | None = None,
    rpm_depends: list[str] | None = None,
) -> None:
    """Build packages for a Rust binary using nFPM configuration derived from inputs."""
    bin_value = bin_name.strip()
    if not bin_value:
        raise PackagingError.missing_bin()
    package_value = (package_name or bin_value).strip() or bin_value
    version_value = version.strip().lstrip("v")
    if not version_value:
        raise PackagingError.missing_version()

    target_value = target.strip() or "x86_64-unknown-linux-gnu"
    release_value = (release or "1").strip() or "1"
    try:
        arch_value = (arch or nfpm_arch_for_target(target_value)).strip()
    except UnsupportedTargetError as exc:
        raise PackagingError.unsupported_target(target_value) from exc

    binary_root = _coerce_optional_path(
        binary_dir,
        "INPUT_BINARY_DIR",
        fallback=Path("target"),
    ) or Path("target")
    outdir_path = _coerce_optional_path(
        outdir,
        "INPUT_OUTDIR",
        fallback=Path("dist"),
    ) or Path("dist")
    config_out_path = _coerce_optional_path(
        config_out,
        "INPUT_CONFIG_PATH",
        fallback=Path("dist/nfpm.yaml"),
    ) or Path("dist/nfpm.yaml")
    man_section_value = (man_section or "1").strip() or "1"
    man_stage_path = _coerce_optional_path(
        man_stage,
        "INPUT_MAN_STAGE",
        fallback=Path("dist/.man"),
    ) or Path("dist/.man")

    bin_path = binary_root / target_value / "release" / bin_value
    ensure_exists(bin_path, "built binary not found; build first")
    source_mode = _ensure_executable_permissions(bin_path)
    if source_mode is None:
        source_mode = bin_path.stat().st_mode
    source_mode = stat.S_IMODE(source_mode)
    print(
        f"DEBUG: Source binary permissions: {oct(source_mode)}",
        file=sys.stderr,
    )
    ensure_directory(outdir_path)
    ensure_directory(config_out_path.parent)

    man_sources = _coerce_path_list(man_paths, "INPUT_MAN_PATHS")
    additional_files = _coerce_additional_files("INPUT_ADDITIONAL_FILES")
    contents = build_package_contents(
        PackageContentsSpec(
            bin_path=bin_path,
            bin_name=bin_value,
            package_name=package_value,
            man_sources=man_sources,
            man_section=man_section_value,
            man_stage=man_stage_path,
            additional_files=additional_files,
        )
    )

    deb_requires = _normalize_list(deb_depends, default=[])
    rpm_requires = (
        _normalize_list(rpm_depends, default=[])
        if rpm_depends is not None
        else list(deb_requires)
    )

    config: dict[str, typ.Any] = {
        "name": package_value,
        "arch": arch_value,
        "platform": "linux",
        "version": version_value,
        "release": release_value,
        "section": (section or "").strip(),
        "priority": "optional",
        "maintainer": (maintainer or "").strip(),
        "homepage": (homepage or "").strip(),
        "license": (license_ or "").strip(),
        "description": (description or "").strip(),
        "disable_globbing": True,
        "contents": normalize_file_modes(contents),
        "overrides": {
            "deb": {"depends": deb_requires},
            "rpm": {"depends": rpm_requires},
        },
    }

    config_out_path.write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"Wrote {config_out_path}")

    nfpm = get_command("nfpm")

    resolved_formats = _normalize_list(formats, default=["deb"])
    if not resolved_formats:
        raise PackagingError.missing_formats()

    failures: list[tuple[str, int]] = []
    single_format = len(resolved_formats) == 1
    for fmt in resolved_formats:
        cmd = nfpm[
            "package",
            "--packager",
            fmt,
            "-f",
            str(config_out_path),
            "-t",
            str(outdir_path),
        ]
        print(f"→ {shlex.join(cmd.formulate())}")
        try:
            run_cmd(cmd)
        except ProcessExecutionError as pe:
            retcode = int(pe.retcode or 1)
            print(
                f"error: nfpm failed for format '{fmt}' (exit {retcode})",
                file=sys.stderr,
            )
            if single_format:
                raise SystemExit(retcode) from pe
            failures.append((fmt, retcode))
        else:
            print(f"✓ built {fmt} packages in {outdir_path}")

    if failures:
        for fmt, retcode in failures:
            print(
                f"format '{fmt}' failed with exit code {retcode}",
                file=sys.stderr,
            )
        raise SystemExit(failures[0][1])

    # Verify packaged binary permissions
    if "deb" in resolved_formats:
        deb_files = list(outdir_path.glob("*.deb"))
        if deb_files:
            try:
                dpkg_deb = get_command("dpkg-deb")
                for deb_path in deb_files:
                    print(
                        f"DEBUG: Inspecting {deb_path.name}",
                        file=sys.stderr,
                    )
                    _, stdout, _ = dpkg_deb["--contents", str(deb_path)].run()
                    for line in stdout.splitlines():
                        if bin_value in line:
                            print(f"DEBUG: {line}", file=sys.stderr)
            except Exception as e:  # noqa: BLE001  # pragma: no cover - debug output only
                print(
                    f"DEBUG: Package inspection failed: {e}",
                    file=sys.stderr,
                )


def run() -> None:
    """Execute the CLI, mapping packaging errors to user-friendly exits."""
    try:
        app()
    except PackagingError as exc:
        _fail(str(exc))


if __name__ == "__main__":
    run()
