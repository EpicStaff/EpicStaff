"""`epicstaff-plugin market`: create, fill, revoke from, re-key and check a plugin market
folder."""

import argparse
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import (
    MARKET_INVALID,
    PACKAGE_INVALID,
    Output,
    RefusedError,
    UsageError,
)
from epicstaff_plugin.contracts.market import (
    BuildOrigin,
    Channel,
    MarketAccess,
    SourceVisibility,
    render_market_json_schemas,
)
from epicstaff_plugin.market_folder import (
    MAX_VALID_FOR_DAYS,
    ListingDetails,
    ListingOptions,
    MarketFolderError,
    MarketMetadata,
    RevocationRequest,
    Screenshot,
    add_package,
    check,
    finish_rotation,
    initialise,
    revoke,
    rotate_key,
    set_access,
    set_listing,
)
from epicstaff_plugin.market_signing import MarketFileError
from epicstaff_plugin.problems import PackageProblemsError, Problem
from epicstaff_plugin.signing import PublicKey, SignatureFormatError


def valid_for_days(text: str) -> int:
    """argparse type of `--valid-for-days`: a whole number of days, 1 to `MAX_VALID_FOR_DAYS`."""
    try:
        days = int(text)
    except ValueError:
        days = 0
    if not 1 <= days <= MAX_VALID_FOR_DAYS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_VALID_FOR_DAYS}")
    return days


def market_init(
    directory: Path,
    key_path: Path,
    metadata: MarketMetadata,
    output: Output,
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    try:
        market = initialise(directory, secret_key, metadata)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    output.line(f"initialised market {market.name!r} in {directory}")
    _show_key(output, secret_key.public_key)
    return {
        "directory": str(directory),
        "name": market.name,
        "access": market.access,
        "key": _key_data(secret_key.public_key),
    }


def market_add(
    directory: Path,
    package_path: Path,
    key_path: Path,
    *,
    summary: str | None,
    channel: Channel,
    changelog_path: Path | None,
    repository: str | None,
    commit: str | None,
    tag: str | None,
    source_visibility: SourceVisibility | None,
    built_by: BuildOrigin | None,
    declared_repository: str | None,
    declared_commit: str | None,
    valid_for_days: int,
    output: Output,
) -> dict[str, Any]:
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    secret_key = read_secret_key(key_path)
    options = ListingOptions(
        summary=summary,
        channel=channel,
        changelog=read_markdown(changelog_path, "changelog"),
        repository=repository,
        commit=commit,
        tag=tag,
        visibility=source_visibility,
        built_by=built_by,
        declared_repository=declared_repository,
        declared_commit=declared_commit,
        valid_for_days=valid_for_days,
    )
    try:
        added = add_package(directory, package_path, secret_key, options)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except PackageProblemsError as error:
        raise RefusedError(
            "the package breaks the package rules",
            PACKAGE_INVALID,
            problems=error.problems,
            subject=str(package_path),
        ) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    output.line(
        f"added {added.plugin_id} {added.version} as {added.package_path} "
        f"(index sequence {added.index_sequence})"
    )
    _show_key(output, secret_key.public_key)
    return {
        "directory": str(directory),
        "id": added.plugin_id,
        "version": added.version,
        "channel": channel,
        "package_path": added.package_path,
        "sha256": added.sha256,
        "size": added.size,
        "index_sequence": added.index_sequence,
        "key": _key_data(secret_key.public_key),
    }


def market_listing(
    directory: Path,
    plugin_id: str,
    key_path: Path,
    details: ListingDetails,
    output: Output,
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    try:
        updated = set_listing(directory, plugin_id, secret_key, details)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    for path in updated.copied_images:
        output.line(f"copied {path}")
    output.line(
        f"updated the listing of {updated.plugin_id} (index sequence {updated.index_sequence})"
    )
    _show_key(output, secret_key.public_key)
    return {
        "directory": str(directory),
        "id": updated.plugin_id,
        "index_sequence": updated.index_sequence,
        "copied_images": list(updated.copied_images),
        "key": _key_data(secret_key.public_key),
    }


def market_revoke(
    directory: Path,
    plugin_id: str,
    key_path: Path,
    request: RevocationRequest,
    output: Output,
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    try:
        published = revoke(directory, plugin_id, secret_key, request)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    if published.all_versions:
        revoked = f"every version of {published.plugin_id}"
    else:
        revoked = f"{published.plugin_id} {', '.join(published.versions)}"
    output.line(
        f"revoked {revoked} (revocations sequence {published.revocations_sequence}, "
        f"index sequence {published.index_sequence})"
    )
    for note in published.notes:
        output.line(f"note: {note}")
    _show_key(output, secret_key.public_key)
    return {
        "directory": str(directory),
        "id": published.plugin_id,
        "versions": list(published.versions),
        "all_versions": published.all_versions,
        "revocations_sequence": published.revocations_sequence,
        "index_sequence": published.index_sequence,
        "notes": list(published.notes),
        "key": _key_data(secret_key.public_key),
    }


def market_set_access(
    directory: Path, key_path: Path, access: MarketAccess, output: Output
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    try:
        market = set_access(directory, secret_key, access)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    output.line(f"market {market.name!r} access: {market.access}")
    _show_key(output, secret_key.public_key)
    return {
        "directory": str(directory),
        "name": market.name,
        "access": market.access,
        "key": _key_data(secret_key.public_key),
    }


def market_rotate_key(
    directory: Path, key_path: Path, new_public_key_text: str, output: Output
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    new_public_key = _public_key_option("--new-public-key", new_public_key_text)
    try:
        rotation = rotate_key(directory, secret_key, new_public_key)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    finish_command = f"epicstaff-plugin market finish-rotation {directory} --key <new secret key>"
    output.line(
        f"announced key {rotation.new.display_id} as the market's new key, "
        f"replacing key {rotation.retiring.display_id}"
    )
    output.line(f"retiring key id: {rotation.retiring.display_id}")
    output.line(f"retiring fingerprint: {rotation.retiring.fingerprint}")
    output.line(f"new key id: {rotation.new.display_id}")
    output.line(f"new fingerprint: {rotation.new.fingerprint}")
    output.line(
        "Give the new key id and fingerprint to the Superadmin of every EpicStaff that added this "
        "market, through a channel other than the market. Keep publishing with the retiring key; "
        f"when they have confirmed it, run `{finish_command}`."
    )
    return {
        "directory": str(directory),
        "retiring": _key_data(rotation.retiring),
        "new": _key_data(rotation.new),
        "next_command": finish_command,
    }


def market_finish_rotation(
    directory: Path, key_path: Path, valid_for_days: int, output: Output
) -> dict[str, Any]:
    secret_key = read_secret_key(key_path)
    try:
        finished = finish_rotation(directory, secret_key, valid_for_days)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        raise _file_refused(error) from None
    output.line(
        f"finished the rotation to key {finished.new.display_id}: re-signed "
        f"{len(finished.resigned_packages)} packages (index sequence {finished.index_sequence})"
    )
    for retired in finished.retired:
        output.line(f"retired key id: {retired.display_id}")
    _show_key(output, finished.new)
    return {
        "directory": str(directory),
        "key": _key_data(finished.new),
        "retired": [_key_data(key) for key in finished.retired],
        "resigned_packages": list(finished.resigned_packages),
        "index_sequence": finished.index_sequence,
    }


def screenshots(values: list[list[str]] | None) -> tuple[Screenshot, ...]:
    """The `--screenshot FILE [CAPTION]` values, in the order given."""
    found = []
    for value in values or []:
        if len(value) > 2:
            raise UsageError(
                f"--screenshot takes a file and at most one caption, not {len(value)} values "
                "(quote a caption of several words)"
            )
        found.append(Screenshot(Path(value[0]), value[1] if len(value) == 2 else None))
    return tuple(found)


def read_markdown(path: Path | None, what: str) -> str | None:
    """The text of a Markdown file an option names, or None when the option is not given."""
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise UsageError(f"cannot read the {what} {path}: {error}") from None


def market_check(directory: Path, public_key_text: str | None, output: Output) -> dict[str, Any]:
    if not directory.is_dir():
        raise UsageError(f"{directory} is not a directory")
    public_key = None
    if public_key_text is not None:
        public_key = _public_key_option("--public-key", public_key_text)
    result = check(directory, public_key)
    if not result.ok:
        raise RefusedError(
            "the market folder breaks a rule",
            MARKET_INVALID,
            problems=result.problems,
            subject=f"{directory} is invalid",
        )
    if result.market is None or result.index is None or result.revocations is None:
        raise AssertionError("a market that passed the check has all three files")
    if result.signed_by is None:
        raise AssertionError("a market that passed the check has a signing key")
    versions = sum(len(plugin.versions) for plugin in result.index.plugins)
    output.line(
        output.style.ok("valid: ")
        + f"market {result.market.name!r}, index sequence {result.index.sequence} "
        f"({len(result.index.plugins)} plugins, {versions} versions), "
        f"revocations sequence {result.revocations.sequence}"
    )
    _show_key(output, result.signed_by)
    rotating = None
    if result.retiring_keys:
        new_keys = [
            key.parsed_public_key for key in result.market.signing_keys if key.status == "active"
        ]
        output.line(
            f"rotating: retiring {_keys_shown(result.retiring_keys)}, new {_keys_shown(new_keys)}"
        )
        rotating = {
            "retiring": [_key_data(key) for key in result.retiring_keys],
            "new": [_key_data(key) for key in new_keys],
        }
    for note in result.notes:
        output.line(f"note: {note}")
    return {
        "directory": str(directory),
        "name": result.market.name,
        "index_sequence": result.index.sequence,
        "plugins": len(result.index.plugins),
        "versions": versions,
        "revocations_sequence": result.revocations.sequence,
        "key": _key_data(result.signed_by),
        "rotating": rotating,
        "notes": list(result.notes),
    }


def market_schema(output_directory: Path, output: Output) -> dict[str, Any]:
    schemas = render_market_json_schemas()
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        for name, text in schemas.items():
            (output_directory / name).write_text(text, encoding="utf-8")
            output.line(f"wrote {output_directory / name}")
    except OSError as error:
        raise UsageError(f"cannot write to {output_directory}: {error}") from None
    return {
        "directory": str(output_directory),
        "schemas": {name: json.loads(text) for name, text in schemas.items()},
    }


def _file_refused(error: MarketFileError) -> RefusedError:
    """`details.reason` is why the market file was refused (`MarketFileErrorCode`)."""
    return RefusedError(
        error.message,
        MARKET_INVALID,
        problems=error.problems or [Problem("market", error.message)],
        details={"reason": error.code, "key_id": error.key_id},
        subject="the market folder",
    )


def _public_key_option(option: str, text: str) -> PublicKey:
    try:
        return PublicKey.from_text(text)
    except SignatureFormatError as error:
        raise UsageError(f"{option}: {error}") from None


def _keys_shown(keys: Iterable[PublicKey]) -> str:
    return ", ".join(f"key {key.display_id} ({key.fingerprint})" for key in keys)


def _show_key(output: Output, public_key: PublicKey) -> None:
    output.line(f"key id: {public_key.display_id}")
    output.line(f"fingerprint: {public_key.fingerprint}")


def _key_data(public_key: PublicKey) -> dict[str, str]:
    return {"key_id": public_key.display_id, "fingerprint": public_key.fingerprint}
