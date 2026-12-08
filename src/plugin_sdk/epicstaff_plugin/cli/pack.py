"""`epicstaff-plugin pack`: build a deterministic `.esplugin` package from a source directory."""

import hashlib
import io
import shlex
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.backend_wheels import (
    DEFAULT_PLATFORMS,
    linux_machine,
    packed_requirement_problems,
    read_local_wheel,
    with_backend_wheels,
)
from epicstaff_plugin.cli.human import key_values, short_digest, size_text
from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import (
    PACKAGE_INVALID,
    SPA_LOCK_MISSING,
    Output,
    RefusedError,
    UsageError,
)
from epicstaff_plugin.notices import OPEN_CODE_NOTICE
from epicstaff_plugin.package_layout import (
    CONTENTS_FILE_NAME,
    SIGNATURE_FILE_NAME,
    SPA_LOCK_PATH,
    build_contents,
    read_package_file,
)
from epicstaff_plugin.package_source import PackageSource, collect_source
from epicstaff_plugin.package_writer import ArchiveEntry, write_package
from epicstaff_plugin.problems import MANIFEST_LOC, PackageProblemsError, Problem
from epicstaff_plugin.signing import SecretKey, sign_package


def pack(
    source_directory: Path,
    spa_directory: Path | None,
    key_path: Path | None,
    output_path: Path,
    *,
    download_wheels: bool = False,
    platforms: Sequence[str] = (),
    local_wheel_paths: Sequence[Path] = (),
    spa_lock: Path | None = None,
    output: Output,
) -> dict[str, Any]:
    """Build the package; what was written, the `data` of `--json`.

    Each step is a `phase_started` and `phase_finished` event: check_source, download_wheels (per
    platform), write_package, read_back.

    Raises:
        RefusedError: The source breaks a rule, pip could not download a wheel, or the written
            package does not read back (`package_invalid`, with every problem). No package is
            left behind.
        UsageError: An option is wrong, a file it names cannot be read, or the package cannot
            be written.
    """
    if not source_directory.is_dir():
        raise UsageError(f"{source_directory} is not a directory")
    if platforms and not download_wheels:
        raise UsageError("--platform applies only with --download-wheels")
    target_platforms = tuple(platforms) or DEFAULT_PLATFORMS
    for platform in target_platforms:
        linux_machine(platform)
    local_wheels = [read_local_wheel(path) for path in local_wheel_paths]
    secret_key = read_secret_key(key_path) if key_path is not None else None
    output.line(OPEN_CODE_NOTICE)
    # Downloaded wheels and the packaged lock live here until the package is written.
    with tempfile.TemporaryDirectory(prefix="epicstaff-plugin-pack-") as work_directory:
        subject = str(source_directory)
        try:
            output.emit("phase_started", phase="check_source")
            source = collect_source(source_directory, spa_directory, spa_lock)
            subject = f"{source.manifest.id} {source.manifest.version}"
            if source.manifest.spa is not None and not source.includes_spa:
                raise PackageProblemsError(
                    [
                        Problem(
                            f"{MANIFEST_LOC}.spa", "pass the built single-page app with --spa-dir"
                        )
                    ]
                )
            _report_spa_lock(source, output)
            output.emit("phase_finished", phase="check_source")
            if download_wheels or local_wheels:
                source = with_backend_wheels(
                    source,
                    Path(work_directory),
                    download=download_wheels,
                    platforms=target_platforms,
                    local_wheels=local_wheels,
                    emit=output.emit,
                    child_output=output.child_output,
                )
            if problems := packed_requirement_problems(source, target_platforms):
                raise PackageProblemsError(problems)
        except PackageProblemsError as error:
            raise _invalid(error.problems, subject) from None
        return _write(source, secret_key, output_path, output)


def _report_spa_lock(source: PackageSource, output: Output) -> None:
    if source.manifest.spa is None:
        return
    lock = source.file(SPA_LOCK_PATH)
    if lock is None:
        output.warn(
            SPA_LOCK_MISSING,
            "no package-lock.json for the single-page app was found (give --spa-lock); "
            "the market blocks an SPA without its lock",
        )
    else:
        output.line(f"note: packing {lock.source} as {SPA_LOCK_PATH}")


def _write(
    source: PackageSource, secret_key: SecretKey | None, output_path: Path, output: Output
) -> dict[str, Any]:
    manifest = source.manifest
    subject = f"{manifest.id} {manifest.version}"
    output.emit("phase_started", phase="write_package")
    described = source.describe()
    if problems := source.problems(described):
        raise _invalid(problems, subject)

    contents = build_contents(manifest.id, manifest.version, described.values())
    entries = [_file_entry(file.path, file.source) for file in source.files]
    entries.append(_bytes_entry(CONTENTS_FILE_NAME, contents))
    if secret_key is not None:
        signature = sign_package(contents, manifest.id, manifest.version, secret_key)
        entries.append(_bytes_entry(SIGNATURE_FILE_NAME, signature.encode("utf-8")))
    try:
        write_package(output_path, entries)
    except OSError as error:
        raise UsageError(f"cannot write {output_path}: {error.strerror or error}") from None
    output.emit("phase_finished", phase="write_package", files=len(described))

    # Read back with the same rules EpicStaff applies, so a file that changed while packing,
    # or one that compresses too well, is caught here rather than at upload.
    output.emit("phase_started", phase="read_back")
    try:
        read_package_file(output_path)
    except PackageProblemsError as error:
        output_path.unlink(missing_ok=True)
        raise _invalid(error.problems, subject) from None
    output.emit("phase_finished", phase="read_back")
    key_id = secret_key.public_key.display_id if secret_key else None
    lock = source.file(SPA_LOCK_PATH)
    data = {
        "path": str(output_path),
        "id": manifest.id,
        "version": manifest.version,
        "files": len(described),
        "size": output_path.stat().st_size,
        "sha256": _sha256(output_path),
        "signed": secret_key is not None,
        "key_id": key_id,
        "spa_lock": str(lock.source) if lock is not None else None,
        "notice": OPEN_CODE_NOTICE,
        "warnings": output.warnings,
    }
    _show_packed(data, output)
    return data


def _show_packed(data: dict[str, Any], output: Output) -> None:
    style = output.style
    output.line(style.ok(f"packed {data['id']} {data['version']}"))
    pairs = [
        ("file", data["path"]),
        ("size", size_text(data["size"])),
        ("files", str(data["files"])),
        ("sha256", short_digest(data["sha256"], style)),
        ("signed", f"key {data['key_id']}" if data["signed"] else "no (unsigned)"),
    ]
    if data["spa_lock"] is not None:
        pairs.append(("spa lock", data["spa_lock"]))
    output.lines(key_values(pairs, style))
    package = shlex.quote(data["path"])
    if data["signed"]:
        output.hint(f"epicstaff-plugin market dev upload {package} --wait")
    else:
        output.hint(f"epicstaff-plugin sign {package} --key <secret key>")


def _invalid(problems: Sequence[Problem], subject: str) -> RefusedError:
    return RefusedError(
        "the package was not written", PACKAGE_INVALID, problems=problems, subject=subject
    )


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _bytes_entry(path: str, data: bytes) -> ArchiveEntry:
    return ArchiveEntry(path, lambda: io.BytesIO(data))


def _file_entry(path: str, source: Path) -> ArchiveEntry:
    return ArchiveEntry(path, lambda: source.open("rb"))
