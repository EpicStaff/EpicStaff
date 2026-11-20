"""`epicstaff-plugin market`: create, fill, revoke from and check a plugin market folder."""

import argparse
from pathlib import Path

from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import EXIT_INVALID, EXIT_OK, UsageError, print_problems
from epicstaff_plugin.contracts.market import Channel, render_market_json_schemas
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
    initialise,
    revoke,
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
) -> int:
    secret_key = read_secret_key(key_path)
    try:
        market = initialise(directory, secret_key, metadata)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        _print_file_error(error)
        return EXIT_INVALID
    print(f"initialised market {market.name!r} in {directory}")
    _print_key(secret_key.public_key)
    return EXIT_OK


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
    valid_for_days: int,
) -> int:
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
        valid_for_days=valid_for_days,
    )
    try:
        added = add_package(directory, package_path, secret_key, options)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except PackageProblemsError as error:
        print_problems(error.problems)
        return EXIT_INVALID
    except MarketFileError as error:
        _print_file_error(error)
        return EXIT_INVALID
    print(
        f"added {added.plugin_id} {added.version} as {added.package_path} "
        f"(index sequence {added.index_sequence})"
    )
    _print_key(secret_key.public_key)
    return EXIT_OK


def market_listing(
    directory: Path,
    plugin_id: str,
    key_path: Path,
    details: ListingDetails,
) -> int:
    secret_key = read_secret_key(key_path)
    try:
        updated = set_listing(directory, plugin_id, secret_key, details)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        _print_file_error(error)
        return EXIT_INVALID
    for path in updated.copied_images:
        print(f"copied {path}")
    print(f"updated the listing of {updated.plugin_id} (index sequence {updated.index_sequence})")
    _print_key(secret_key.public_key)
    return EXIT_OK


def market_revoke(
    directory: Path,
    plugin_id: str,
    key_path: Path,
    request: RevocationRequest,
) -> int:
    secret_key = read_secret_key(key_path)
    try:
        published = revoke(directory, plugin_id, secret_key, request)
    except MarketFolderError as error:
        raise UsageError(str(error)) from None
    except MarketFileError as error:
        _print_file_error(error)
        return EXIT_INVALID
    if published.all_versions:
        revoked = f"every version of {published.plugin_id}"
    else:
        revoked = f"{published.plugin_id} {', '.join(published.versions)}"
    print(
        f"revoked {revoked} (revocations sequence {published.revocations_sequence}, "
        f"index sequence {published.index_sequence})"
    )
    for note in published.notes:
        print(f"note: {note}")
    _print_key(secret_key.public_key)
    return EXIT_OK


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


def market_check(directory: Path, public_key_text: str | None) -> int:
    if not directory.is_dir():
        raise UsageError(f"{directory} is not a directory")
    public_key = None
    if public_key_text is not None:
        try:
            public_key = PublicKey.from_text(public_key_text)
        except SignatureFormatError as error:
            raise UsageError(f"--public-key: {error}") from None
    result = check(directory, public_key)
    if not result.ok:
        print("invalid")
        print_problems(result.problems)
        return EXIT_INVALID
    if result.market is None or result.index is None or result.revocations is None:
        raise AssertionError("a market that passed the check has all three files")
    if result.signed_by is None:
        raise AssertionError("a market that passed the check has a signing key")
    versions = sum(len(plugin.versions) for plugin in result.index.plugins)
    print(
        f"valid: market {result.market.name!r}, index sequence {result.index.sequence} "
        f"({len(result.index.plugins)} plugins, {versions} versions), "
        f"revocations sequence {result.revocations.sequence}"
    )
    _print_key(result.signed_by)
    return EXIT_OK


def market_schema(output_directory: Path) -> int:
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        for name, text in render_market_json_schemas().items():
            (output_directory / name).write_text(text, encoding="utf-8")
            print(f"wrote {output_directory / name}")
    except OSError as error:
        raise UsageError(f"cannot write to {output_directory}: {error}") from None
    return EXIT_OK


def _print_file_error(error: MarketFileError) -> None:
    print_problems(error.problems or [Problem("market", error.message)])


def _print_key(public_key: PublicKey) -> None:
    print(f"key id: {public_key.display_id}")
    print(f"fingerprint: {public_key.fingerprint}")
