"""`epicstaff-plugin sign`: add or replace the signature of a built package."""

import shlex
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.human import key_values
from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import PACKAGE_INVALID, Output, RefusedError, UsageError
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.package_writer import write_signed_copy
from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.signing import sign_package


def sign(package_path: Path, key_path: Path, output: Output) -> dict[str, Any]:
    """Sign the package in place; the package and the key, the `data` of `--json`.

    Raises:
        RefusedError: The package breaks a rule, its old signature aside (`package_invalid`).
        UsageError: The package is not a file, the key cannot be read, or the signed package
            cannot be written.
    """
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    secret_key = read_secret_key(key_path)
    try:
        package = read_package_file(package_path, ignore_signature=True)
    except PackageProblemsError as error:
        raise RefusedError(
            "the package breaks the package rules",
            PACKAGE_INVALID,
            problems=error.problems,
            subject=str(package_path),
        ) from None
    manifest = package.manifest
    signature = sign_package(package.contents, manifest.id, manifest.version, secret_key)
    try:
        write_signed_copy(package_path, package, signature, package_path)
    except OSError as error:
        raise UsageError(f"cannot write {package_path}: {error.strerror or error}") from None
    public_key = secret_key.public_key
    style = output.style
    output.line(style.ok(f"signed {manifest.id} {manifest.version}"))
    output.lines(
        key_values(
            [
                ("file", str(package_path)),
                ("key id", public_key.display_id),
                ("fingerprint", public_key.fingerprint),
            ],
            style,
        )
    )
    output.hint(f"epicstaff-plugin market dev upload {shlex.quote(str(package_path))} --wait")
    return {
        "path": str(package_path),
        "id": manifest.id,
        "version": manifest.version,
        "key_id": public_key.display_id,
        "fingerprint": public_key.fingerprint,
    }
