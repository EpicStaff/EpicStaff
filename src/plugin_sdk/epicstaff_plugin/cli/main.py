"""Entry point of `epicstaff-plugin`.

Exit codes: 0 ok (for `dev`: stopped), 1 validation failed (for `dev`: could not start), 2 usage
error, 3 (`market upload --wait` only) the upload was accepted but its outcome is unknown.
"""

import argparse
import sys
from pathlib import Path
from typing import NoReturn

from epicstaff_plugin.cli.backend_wheels import DEFAULT_PLATFORMS
from epicstaff_plugin.cli.development import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    develop,
    development_host,
    development_port,
)
from epicstaff_plugin.cli.keygen import keygen
from epicstaff_plugin.cli.market import (
    market_add,
    market_check,
    market_finish_rotation,
    market_init,
    market_listing,
    market_revoke,
    market_rotate_key,
    market_schema,
    market_set_access,
    read_markdown,
    screenshots,
    valid_for_days,
)
from epicstaff_plugin.cli.market_key_proof import market_key_proof
from epicstaff_plugin.cli.market_upload import (
    DEFAULT_WAIT_MINUTES,
    market_login,
    market_logout,
    market_upload,
    market_upload_status,
    wait_minutes,
)
from epicstaff_plugin.cli.output import EXIT_USAGE, UsageError, print_error
from epicstaff_plugin.cli.pack import pack
from epicstaff_plugin.cli.schema import schema
from epicstaff_plugin.cli.sign import sign
from epicstaff_plugin.cli.validate import validate
from epicstaff_plugin.cli.verify import verify
from epicstaff_plugin.contracts.market import (
    BUILD_ORIGINS,
    CHANNELS,
    MARKET_ACCESS_VALUES,
    SOURCE_VISIBILITIES,
)
from epicstaff_plugin.market_folder import (
    DEFAULT_VALID_FOR_DAYS,
    LISTING_FIELDS,
    ListingDetails,
    MarketMetadata,
    RevocationRequest,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="epicstaff-plugin",
        description=(
            "Validate, package and sign EpicStaff plugins, run a backend for development, "
            "and publish plugins in a market."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    validate_command = commands.add_parser(
        "validate", help="check a plugin source directory or a built .esplugin package"
    )
    validate_command.add_argument("target", type=Path, help="source directory or .esplugin file")
    validate_command.add_argument(
        "--spa-dir", type=Path, help="the built single-page app to check with a source directory"
    )

    pack_command = commands.add_parser("pack", help="build a deterministic .esplugin package")
    pack_command.add_argument("source", type=Path, help="plugin source directory")
    pack_command.add_argument("--spa-dir", type=Path, help="the built single-page app")
    pack_command.add_argument(
        "--spa-lock",
        type=Path,
        metavar="FILE",
        help=(
            "the single-page app's package-lock.json, packed as locks/spa/package-lock.json "
            "(default: <source>/spa/package-lock.json, then package-lock.json beside --spa-dir)"
        ),
    )
    pack_command.add_argument(
        "--key", type=Path, help="unencrypted minisign secret key to sign with"
    )
    pack_command.add_argument("--out", type=Path, required=True, help="package file to write")
    pack_command.add_argument(
        "--download-wheels",
        action="store_true",
        help="download a wheel of every backend/requirements.lock entry for each --platform",
    )
    pack_command.add_argument(
        "--platform",
        action="append",
        default=[],
        dest="platforms",
        metavar="TAG",
        help=(
            "Linux wheel platform to download for; repeat for more "
            f"(default: {' and '.join(DEFAULT_PLATFORMS)})"
        ),
    )
    pack_command.add_argument(
        "--local-wheel",
        action="append",
        default=[],
        dest="local_wheels",
        type=Path,
        metavar="WHEEL",
        help="a wheel no index has (such as a local epicstaff-plugin build) to add and pin; repeat for more",
    )

    keygen_command = commands.add_parser("keygen", help="create a signing key pair")
    keygen_command.add_argument(
        "--out", type=Path, required=True, help="path prefix; writes <prefix>.key and <prefix>.pub"
    )

    sign_command = commands.add_parser("sign", help="add or replace a package's signature")
    sign_command.add_argument("package", type=Path, help=".esplugin file")
    sign_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key"
    )

    verify_command = commands.add_parser(
        "verify", help="say whether a package installs as trusted or untrusted"
    )
    verify_command.add_argument("package", type=Path, help=".esplugin file")
    verify_command.add_argument(
        "--trusted-key",
        action="append",
        default=[],
        metavar="NAME:PUBLIC_KEY",
        help="a key to trust, as in PLUGINS_TRUSTED_SIGNING_KEYS; repeat for more",
    )

    schema_command = commands.add_parser("schema", help="write the manifest JSON Schema")
    schema_command.add_argument("--out", type=Path, required=True, help="file to write")

    _add_market_commands(commands)

    dev_command = commands.add_parser(
        "dev",
        help="serve a plugin's backend from its source, for EpicStaff's plugin development mode",
    )
    dev_command.add_argument("source", type=Path, help="plugin source directory")
    dev_command.add_argument(
        "--runtime-file",
        type=Path,
        required=True,
        metavar="FILE",
        help="the development runtime file downloaded from EpicStaff; keep it outside the source",
    )
    dev_command.add_argument(
        "--port",
        type=development_port,
        metavar="PORT",
        default=DEFAULT_PORT,
        help=f"port to serve the backend on, 1024-65535 (default: {DEFAULT_PORT})",
    )
    dev_command.add_argument(
        "--host",
        type=development_host,
        metavar="ADDRESS",
        default=DEFAULT_HOST,
        help=f"address to listen on: an IP address or localhost (default: {DEFAULT_HOST})",
    )
    dev_command.add_argument(
        "--no-reload",
        dest="reload",
        action="store_false",
        help="do not restart the backend when backend/src changes",
    )
    dev_command.add_argument(
        "--database-url",
        metavar="URL",
        help="postgresql:// URL of a local database the backend gets as DATABASE_URL",
    )
    dev_command.add_argument(
        "--apply-migrations",
        action="store_true",
        help="apply database/migrations/ to the --database-url database before starting",
    )
    return parser


def _add_market_commands(commands: argparse._SubParsersAction) -> None:
    market_command = commands.add_parser(
        "market",
        help=(
            "create, fill, revoke from, re-key and check a plugin market folder, or upload a "
            "package to a market service"
        ),
    )
    market_commands = market_command.add_subparsers(
        dest="market_command", required=True, metavar="command"
    )

    init_command = market_commands.add_parser(
        "init", help="create a market folder signed with your key"
    )
    init_command.add_argument("directory", type=Path, help="the market folder (made if missing)")
    init_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    init_command.add_argument("--name", required=True, help="the market's name, shown in EpicStaff")
    init_command.add_argument("--description", help="one paragraph about the market")
    init_command.add_argument("--homepage", help="https:// address of the market's web page")
    init_command.add_argument("--contact", help="an e-mail address or URL to reach the market")
    init_command.add_argument(
        "--access",
        choices=MARKET_ACCESS_VALUES,
        default="public",
        help="token: the market's host asks for a read token (default: public)",
    )

    add_command = market_commands.add_parser(
        "add", help="publish a package in the market, re-signed with the market's key"
    )
    add_command.add_argument("directory", type=Path, help="the market folder")
    add_command.add_argument("package", type=Path, help=".esplugin file to publish")
    add_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    add_command.add_argument(
        "--summary", help="one line for the store (default: from the manifest's description)"
    )
    add_command.add_argument(
        "--channel", choices=CHANNELS, default="stable", help="release channel (default: stable)"
    )
    add_command.add_argument(
        "--changelog", type=Path, metavar="FILE", help="Markdown file with this version's changes"
    )
    add_command.add_argument("--repository", help="https:// address of the plugin's repository")
    add_command.add_argument(
        "--commit", help="the commit the package was built from (needs --repository)"
    )
    add_command.add_argument("--tag", help="the tag of that commit (needs --commit)")
    add_command.add_argument(
        "--source-visibility",
        choices=SOURCE_VISIBILITIES,
        help="whether the repository is public or private (needs --commit; default: not stated)",
    )
    add_command.add_argument(
        "--built-by",
        choices=BUILD_ORIGINS,
        help=(
            "who built the package: market (from --commit) or developer (uploaded; no --commit); "
            "default: not stated"
        ),
    )
    add_command.add_argument(
        "--declared-repository",
        metavar="URL",
        help=(
            "https:// repository the developer says they built from, published as declared, not "
            "verified (needs --built-by developer and --declared-commit)"
        ),
    )
    add_command.add_argument(
        "--declared-commit",
        metavar="SHA",
        help="the commit of --declared-repository the developer names",
    )
    add_command.add_argument(
        "--valid-for-days",
        type=valid_for_days,
        metavar="DAYS",
        default=DEFAULT_VALID_FOR_DAYS,
        help=f"days until the index expires (default: {DEFAULT_VALID_FOR_DAYS})",
    )

    _add_listing_command(market_commands)
    _add_revoke_command(market_commands)
    _add_key_and_access_commands(market_commands)
    _add_upload_commands(market_commands)

    check_command = market_commands.add_parser(
        "check", help="check a market folder as EpicStaff would, packages and images included"
    )
    check_command.add_argument("directory", type=Path, help="the market folder")
    check_command.add_argument(
        "--public-key",
        metavar="PUBLIC_KEY",
        help="the market key (RW...) EpicStaff pinned; without it, the key market.json lists",
    )

    schema_command = market_commands.add_parser(
        "schema", help="write the JSON Schemas of the market files"
    )
    schema_command.add_argument(
        "--out-dir", type=Path, required=True, help="directory to write the three schemas to"
    )


def _add_key_and_access_commands(market_commands: argparse._SubParsersAction) -> None:
    set_access_command = market_commands.add_parser(
        "set-access", help="say in market.json whether the market's host asks for a read token"
    )
    set_access_command.add_argument("directory", type=Path, help="the market folder")
    set_access_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    set_access_command.add_argument(
        "--access",
        choices=MARKET_ACCESS_VALUES,
        required=True,
        help="token: the market's host asks for a read token; public: it does not",
    )

    rotate_command = market_commands.add_parser(
        "rotate-key",
        help="announce a new signing key, endorsed by the current one, before switching to it",
    )
    rotate_command.add_argument("directory", type=Path, help="the market folder")
    rotate_command.add_argument(
        "--key",
        type=Path,
        required=True,
        help="unencrypted minisign secret key the market signs with now",
    )
    rotate_command.add_argument(
        "--new-public-key",
        required=True,
        metavar="PUBLIC_KEY",
        help="the new key's public key (RW...), as its .pub file's last line",
    )

    finish_command = market_commands.add_parser(
        "finish-rotation",
        help="switch to the announced key: re-sign packages and files with it, drop the old key",
    )
    finish_command.add_argument("directory", type=Path, help="the market folder")
    finish_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the new key"
    )
    finish_command.add_argument(
        "--valid-for-days",
        type=valid_for_days,
        metavar="DAYS",
        default=DEFAULT_VALID_FOR_DAYS,
        help=f"days until the index expires (default: {DEFAULT_VALID_FOR_DAYS})",
    )


def _add_market_address(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--market",
        required=True,
        metavar="URL",
        help="the market's https:// address, such as https://market.example.com",
    )
    command.add_argument(
        "--allow-http",
        action="store_true",
        help="allow an http:// address on localhost or 127.0.0.1, for a market in development",
    )


def _add_upload_commands(market_commands: argparse._SubParsersAction) -> None:
    login_command = market_commands.add_parser(
        "login", help="check a developer API token with a market and keep it for its address"
    )
    _add_market_address(login_command)
    login_command.add_argument(
        "--token-stdin",
        action="store_true",
        help="read the token from standard input instead of asking for it",
    )

    logout_command = market_commands.add_parser(
        "logout", help="forget the token kept for a market (revoke it in the market's console)"
    )
    _add_market_address(logout_command)

    upload_command = market_commands.add_parser(
        "upload", help="upload a package you built and signed to a market as a build"
    )
    upload_command.add_argument("package", type=Path, help="the signed .esplugin file")
    _add_market_address(upload_command)
    upload_command.add_argument(
        "--repository",
        metavar="URL",
        help="https:// repository you built from, published as declared (needs --commit)",
    )
    upload_command.add_argument(
        "--commit", metavar="SHA", help="the commit of --repository you built from"
    )
    upload_command.add_argument(
        "--wait",
        action="store_true",
        help="wait until the build's checks finish: ready to submit, failed or rejected",
    )
    upload_command.add_argument(
        "--wait-timeout",
        type=wait_minutes,
        metavar="MINUTES",
        default=DEFAULT_WAIT_MINUTES,
        help=f"stop waiting after this many minutes, exit 3 (default: {DEFAULT_WAIT_MINUTES})",
    )

    status_command = market_commands.add_parser("upload-status", help="show the state of an upload")
    status_command.add_argument("release_id", metavar="RELEASE_ID", help="the upload's release id")
    _add_market_address(status_command)

    key_proof_command = market_commands.add_parser(
        "key-proof",
        help="sign a market's key-proof challenge, to register your public key with it",
    )
    key_proof_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key to register"
    )
    challenge = key_proof_command.add_mutually_exclusive_group(required=True)
    challenge.add_argument(
        "--challenge-file", type=Path, metavar="FILE", help="file holding the market's challenge"
    )
    challenge.add_argument(
        "--challenge",
        metavar="TEXT",
        help="the challenge itself, or - to read it from standard input",
    )


def _add_listing_command(market_commands: argparse._SubParsersAction) -> None:
    listing_command = market_commands.add_parser(
        "listing",
        help="set what the store shows about a listed plugin: description, links and images",
    )
    listing_command.add_argument("directory", type=Path, help="the market folder")
    listing_command.add_argument("plugin", help="the id of the listed plugin")
    listing_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    listing_command.add_argument("--summary", help="one line for the store")
    listing_command.add_argument(
        "--description", type=Path, metavar="FILE", help="Markdown file describing the plugin"
    )
    listing_command.add_argument(
        "--data-disclosure",
        type=Path,
        metavar="FILE",
        help="Markdown file saying what data the plugin collects and where it sends it",
    )
    listing_command.add_argument(
        "--category",
        action="append",
        metavar="SLUG",
        help="a category, repeated for each (replaces the listed ones; at most 5)",
    )
    listing_command.add_argument(
        "--tag",
        action="append",
        metavar="SLUG",
        help="a tag, repeated for each (replaces the listed ones; at most 20)",
    )
    listing_command.add_argument("--homepage", help="https:// address of the plugin's web page")
    listing_command.add_argument("--support-url", help="https:// address where users get help")
    listing_command.add_argument(
        "--privacy-policy-url", help="https:// address of the plugin's privacy policy"
    )
    listing_command.add_argument("--repository", help="https:// address of the plugin's repository")
    listing_command.add_argument(
        "--icon", type=Path, metavar="FILE", help="PNG or SVG icon of at most 64 KiB"
    )
    listing_command.add_argument(
        "--screenshot",
        action="append",
        nargs="+",
        metavar=("FILE", "CAPTION"),
        help=(
            "PNG, JPEG or WebP image of at most 1 MiB and an optional caption, repeated for each "
            "in the order shown (replaces the listed ones; at most 10)"
        ),
    )
    listing_command.add_argument(
        "--clear",
        action="append",
        choices=[field for field in LISTING_FIELDS if field != "summary"],
        default=[],
        metavar="FIELD",
        help="remove a field from the listing, repeated for each: "
        + ", ".join(field for field in LISTING_FIELDS if field != "summary"),
    )
    listing_command.add_argument(
        "--valid-for-days",
        type=valid_for_days,
        metavar="DAYS",
        default=DEFAULT_VALID_FOR_DAYS,
        help=f"days until the index expires (default: {DEFAULT_VALID_FOR_DAYS})",
    )


def _add_revoke_command(market_commands: argparse._SubParsersAction) -> None:
    revoke_command = market_commands.add_parser(
        "revoke",
        help="pull back versions of a plugin: EpicStaff refuses to install them and warns where "
        "they are installed",
    )
    revoke_command.add_argument("directory", type=Path, help="the market folder")
    revoke_command.add_argument("plugin", help="the id of the plugin")
    revoke_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    versions = revoke_command.add_mutually_exclusive_group(required=True)
    versions.add_argument(
        "--version",
        action="append",
        dest="versions",
        metavar="VERSION",
        help="a version to revoke, repeated for each",
    )
    versions.add_argument(
        "--all-versions", action="store_true", help="revoke every version of the plugin"
    )
    revoke_command.add_argument(
        "--reason",
        required=True,
        help="why, in plain text of at most 200 characters, shown to every Superadmin affected",
    )
    revoke_command.add_argument(
        "--replacement",
        metavar="VERSION",
        help="a stable version this market lists to update to instead (not with --all-versions)",
    )
    revoke_command.add_argument(
        "--valid-for-days",
        type=valid_for_days,
        metavar="DAYS",
        default=DEFAULT_VALID_FOR_DAYS,
        help=f"days until the index expires (default: {DEFAULT_VALID_FOR_DAYS})",
    )


def _revocation_request(arguments: argparse.Namespace) -> RevocationRequest:
    return RevocationRequest(
        reason=arguments.reason,
        versions=tuple(arguments.versions or ()),
        all_versions=arguments.all_versions,
        replacement_version=arguments.replacement,
        valid_for_days=arguments.valid_for_days,
    )


def _listing_details(arguments: argparse.Namespace) -> ListingDetails:
    return ListingDetails(
        summary=arguments.summary,
        description=read_markdown(arguments.description, "description"),
        data_disclosure=read_markdown(arguments.data_disclosure, "data disclosure"),
        categories=tuple(arguments.category) if arguments.category is not None else None,
        tags=tuple(arguments.tag) if arguments.tag is not None else None,
        homepage=arguments.homepage,
        support_url=arguments.support_url,
        privacy_policy_url=arguments.privacy_policy_url,
        repository=arguments.repository,
        icon=arguments.icon,
        screenshots=screenshots(arguments.screenshot),
        clear=frozenset(arguments.clear),
        valid_for_days=arguments.valid_for_days,
    )


def _run_market(arguments: argparse.Namespace) -> int:
    match arguments.market_command:
        case "init":
            return market_init(
                arguments.directory,
                arguments.key,
                MarketMetadata(
                    name=arguments.name,
                    description=arguments.description,
                    homepage=arguments.homepage,
                    contact=arguments.contact,
                    access=arguments.access,
                ),
            )
        case "add":
            return market_add(
                arguments.directory,
                arguments.package,
                arguments.key,
                summary=arguments.summary,
                channel=arguments.channel,
                changelog_path=arguments.changelog,
                repository=arguments.repository,
                commit=arguments.commit,
                tag=arguments.tag,
                source_visibility=arguments.source_visibility,
                built_by=arguments.built_by,
                declared_repository=arguments.declared_repository,
                declared_commit=arguments.declared_commit,
                valid_for_days=arguments.valid_for_days,
            )
        case "listing":
            return market_listing(
                arguments.directory,
                arguments.plugin,
                arguments.key,
                _listing_details(arguments),
            )
        case "revoke":
            return market_revoke(
                arguments.directory,
                arguments.plugin,
                arguments.key,
                _revocation_request(arguments),
            )
        case "set-access":
            return market_set_access(arguments.directory, arguments.key, arguments.access)
        case "rotate-key":
            return market_rotate_key(arguments.directory, arguments.key, arguments.new_public_key)
        case "finish-rotation":
            return market_finish_rotation(
                arguments.directory, arguments.key, arguments.valid_for_days
            )
        case "check":
            return market_check(arguments.directory, arguments.public_key)
        case "schema":
            return market_schema(arguments.out_dir)
        case "login":
            return market_login(
                arguments.market,
                token_from_stdin=arguments.token_stdin,
                allow_http=arguments.allow_http,
            )
        case "logout":
            return market_logout(arguments.market, allow_http=arguments.allow_http)
        case "upload":
            return market_upload(
                arguments.package,
                arguments.market,
                repository=arguments.repository,
                commit=arguments.commit,
                wait=arguments.wait,
                allow_http=arguments.allow_http,
                wait_minutes=arguments.wait_timeout,
            )
        case "upload-status":
            return market_upload_status(
                arguments.release_id, arguments.market, allow_http=arguments.allow_http
            )
        case "key-proof":
            return market_key_proof(arguments.key, arguments.challenge_file, arguments.challenge)
    raise AssertionError(f"unhandled market command {arguments.market_command}")


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code (argparse exits with 2 on bad usage itself)."""
    arguments = build_parser().parse_args(argv)
    try:
        match arguments.command:
            case "validate":
                return validate(arguments.target, arguments.spa_dir)
            case "pack":
                return pack(
                    arguments.source,
                    arguments.spa_dir,
                    arguments.key,
                    arguments.out,
                    download_wheels=arguments.download_wheels,
                    platforms=arguments.platforms,
                    local_wheel_paths=arguments.local_wheels,
                    spa_lock=arguments.spa_lock,
                )
            case "keygen":
                return keygen(arguments.out)
            case "sign":
                return sign(arguments.package, arguments.key)
            case "verify":
                return verify(arguments.package, arguments.trusted_key)
            case "schema":
                return schema(arguments.out)
            case "market":
                return _run_market(arguments)
            case "dev":
                return develop(
                    arguments.source,
                    arguments.runtime_file,
                    port=arguments.port,
                    host=arguments.host,
                    reload=arguments.reload,
                    database_url=arguments.database_url,
                    apply_migrations=arguments.apply_migrations,
                )
    except UsageError as error:
        print_error(str(error))
        return EXIT_USAGE
    raise AssertionError(f"unhandled command {arguments.command}")


def run() -> NoReturn:
    sys.exit(main())
