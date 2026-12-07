"""`epicstaff-plugin verify`: say whether a package would install as Trusted or Untrusted."""

from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.human import key_values
from epicstaff_plugin.cli.output import (
    PACKAGE_INVALID,
    SIGNATURE_INVALID,
    Output,
    RefusedError,
    UsageError,
)
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.signing import (
    InvalidPackageSignatureError,
    SignatureFormatError,
    evaluate_package_signature,
    parse_trusted_keys,
)

INVALID = "invalid"


def verify(package_path: Path, trusted_key_entries: list[str], output: Output) -> dict[str, Any]:
    """The package's trust, the `data` of `--json`: Trusted and Untrusted both succeed.

    Raises:
        RefusedError: The package breaks a rule (`package_invalid`), or its signature does not belong
            to it (`signature_invalid`): EpicStaff refuses it.
        UsageError: The package is not a file, or a `--trusted-key` entry is malformed.
    """
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    try:
        trusted_keys = parse_trusted_keys(trusted_key_entries)
    except SignatureFormatError as error:
        raise UsageError(f"--trusted-key {error}") from None
    try:
        package = read_package_file(package_path)
    except PackageProblemsError as error:
        raise RefusedError(
            "the package breaks the package rules",
            PACKAGE_INVALID,
            problems=error.problems,
            subject=f"{package_path} is {INVALID}",
        ) from None
    manifest = package.manifest
    try:
        verdict = evaluate_package_signature(
            package.contents, manifest.id, manifest.version, package.signature, trusted_keys
        )
    except InvalidPackageSignatureError as error:
        style = output.style
        raise RefusedError(
            str(error),
            SIGNATURE_INVALID,
            heading=style.failed(INVALID),
            lines=key_values([("key id", error.key_id or "none"), ("reason", str(error))], style),
            details={"key_id": error.key_id},
        ) from None
    style = output.style
    trusted = verdict.trust == "trusted"
    output.line(style.ok(verdict.trust) if trusted else style.attention(verdict.trust))
    pairs = [("key id", verdict.key_id or "none (unsigned)")]
    if verdict.key_name:
        pairs.append(("key name", verdict.key_name))
    output.lines(key_values(pairs, style))
    return {
        "path": str(package_path),
        "id": manifest.id,
        "version": manifest.version,
        "trust": verdict.trust,
        "signature": verdict.signature,
        "key_id": verdict.key_id,
        "key_name": verdict.key_name,
    }
