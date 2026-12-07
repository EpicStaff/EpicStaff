"""`epicstaff-plugin validate`: check a plugin source directory or a built package."""

import shlex
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.output import (
    PACKAGE_INVALID,
    SDK_NOT_PINNED,
    SPA_NOT_CHECKED,
    Output,
    RefusedError,
    UsageError,
)
from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.package_layout import BACKEND_REQUIREMENTS, read_package_file
from epicstaff_plugin.package_source import PackageSource, collect_source
from epicstaff_plugin.problems import PackageProblemsError, Problem
from epicstaff_plugin.requirements_lock import SDK_DISTRIBUTION, parse_requirements_lock


def validate(target: Path, spa_directory: Path | None, output: Output) -> dict[str, Any]:
    """Check `target`; its summary, the `data` of `--json`.

    Raises:
        RefusedError: It breaks a rule (`package_invalid`, with every problem).
        UsageError: `target` is neither a file nor a directory, or `--spa-dir` goes with a file.
    """
    if target.is_file():
        if spa_directory is not None:
            raise UsageError("--spa-dir applies to a source directory, not to a built package")
        return _validate_package(target, output)
    if target.is_dir():
        return _validate_source(target, spa_directory, output)
    raise UsageError(f"{target} is neither a directory nor a file")


def _validate_package(path: Path, output: Output) -> dict[str, Any]:
    try:
        package = read_package_file(path)
    except PackageProblemsError as error:
        raise _invalid(error.problems, str(path)) from None
    manifest = package.manifest
    signed = package.signature is not None
    output.line(
        output.style.ok(
            f"{manifest.id} {manifest.version} is valid (package, {'signed' if signed else 'unsigned'})"
        )
    )
    quoted = shlex.quote(str(path))
    if signed:
        output.hint(f"epicstaff-plugin market dev upload {quoted}")
    else:
        output.hint(f"epicstaff-plugin sign {quoted} --key <secret key>")
    return _summary("package", path, package.manifest, output, package.signature is not None)


def _validate_source(directory: Path, spa_directory: Path | None, output: Output) -> dict[str, Any]:
    try:
        source = collect_source(directory, spa_directory)
    except PackageProblemsError as error:
        raise _invalid(error.problems, str(directory)) from None
    manifest = source.manifest
    # The SDK wheel may be added by `pack --local-wheel`; a built package must pin it.
    problems = source.problems(source.describe(), require_sdk_pin=False)
    if problems:
        raise _invalid(problems, f"{manifest.id} {manifest.version}")
    if source.manifest.spa is not None and not source.includes_spa:
        output.warn(
            SPA_NOT_CHECKED,
            "the single-page app was not checked; pass the built app with --spa-dir",
            label="note",
        )
    if source.manifest.backend is not None and not _pins_sdk(source):
        output.warn(
            SDK_NOT_PINNED,
            f"{BACKEND_REQUIREMENTS} does not pin {SDK_DISTRIBUTION}; "
            "pack with --local-wheel <epicstaff-plugin wheel> to add it",
            label="note",
        )
    output.line(output.style.ok(f"{manifest.id} {manifest.version} is valid (source)"))
    pack = ["epicstaff-plugin", "pack", str(directory)]
    if spa_directory is not None:
        pack += ["--spa-dir", str(spa_directory)]
    pack += ["--out", f"{manifest.id}-{manifest.version}.esplugin"]
    output.hint(shlex.join(pack) + " --key <secret key>")
    return _summary("source", directory, manifest, output, None)


def _summary(
    kind: str, path: Path, manifest: PluginManifest, output: Output, signed: bool | None
) -> dict[str, Any]:
    """`signed` is None for a source: only a package has a signature to report."""
    return {
        "kind": kind,
        "path": str(path),
        "id": manifest.id,
        "version": manifest.version,
        "signed": signed,
        "warnings": output.warnings,
    }


def _invalid(problems: Iterable[Problem], subject: str) -> RefusedError:
    return RefusedError(
        "the plugin breaks the package rules", PACKAGE_INVALID, problems=problems, subject=subject
    )


def _pins_sdk(source: PackageSource) -> bool:
    # Only reached once the source passed every check, so the lock exists and parses.
    lock = parse_requirements_lock(source.file(BACKEND_REQUIREMENTS).source.read_bytes())
    return bool(lock.pins(SDK_DISTRIBUTION))
