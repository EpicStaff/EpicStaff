"""Entry point of `epicstaff-plugin`.

Exit codes: 0 ok (for `dev`: stopped), 1 validation failed or refused (for `dev`: could not
start), 2 usage error, 3 (`--wait` only) the outcome is unknown. The market service commands
(`market login|logout|whoami|profiles|account|dev|admin`) add 4 sign in needed, 5 not
permitted, 6 a person must confirm and 7 try later (`market_service.render`).

Every command takes `--json` (or `EPICSTAFF_PLUGIN_OUTPUT=json`): one JSON document on standard
output, a command line the parser refuses included (`output`).
"""

import argparse
import functools
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from epicstaff_plugin.cli import market_service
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
from epicstaff_plugin.cli.output import (
    EXIT_USAGE,
    JSON_OPTION,
    Output,
    add_json_option,
    json_output_requested,
    print_json,
    run_command,
    usage_envelope,
)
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


class CommandLineParser(argparse.ArgumentParser):
    """argparse's parser, which with `json_errors` answers a command line it refuses with the
    JSON document instead of its usage text; every subcommand's parser is one too."""

    def __init__(self, *args: Any, json_errors: bool = False, **kwargs: Any):
        self.json_errors = json_errors
        super().__init__(*args, **kwargs)

    def add_subparsers(self, **kwargs: Any) -> argparse._SubParsersAction:
        kwargs.setdefault(
            "parser_class", functools.partial(CommandLineParser, json_errors=self.json_errors)
        )
        return super().add_subparsers(**kwargs)

    def error(self, message: str) -> NoReturn:
        if not self.json_errors:
            super().error(message)
        print_json(usage_envelope(message, self.format_usage().strip()))
        self.exit(EXIT_USAGE)


def build_parser(*, json_errors: bool = False) -> argparse.ArgumentParser:
    parser = CommandLineParser(
        json_errors=json_errors,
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
    add_json_option(validate_command)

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
    add_json_option(pack_command)

    keygen_command = commands.add_parser("keygen", help="create a signing key pair")
    keygen_command.add_argument(
        "--out", type=Path, required=True, help="path prefix; writes <prefix>.key and <prefix>.pub"
    )
    add_json_option(keygen_command)

    sign_command = commands.add_parser("sign", help="add or replace a package's signature")
    sign_command.add_argument("package", type=Path, help=".esplugin file")
    sign_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key"
    )
    add_json_option(sign_command)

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
    add_json_option(verify_command)

    schema_command = commands.add_parser("schema", help="write the manifest JSON Schema")
    schema_command.add_argument("--out", type=Path, required=True, help="file to write")
    add_json_option(schema_command)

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
    add_json_option(dev_command)
    return parser


def _add_market_commands(commands: argparse._SubParsersAction) -> None:
    market_command = commands.add_parser(
        "market",
        help=(
            "create, fill, revoke from, re-key and check a plugin market folder, or work with a "
            "market service: sign in, upload and submit builds, review and moderate"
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
    add_json_option(init_command)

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
    add_json_option(add_command)

    _add_listing_command(market_commands)
    _add_revoke_command(market_commands)
    _add_key_and_access_commands(market_commands)
    market_service.register(market_commands)

    check_command = market_commands.add_parser(
        "check", help="check a market folder as EpicStaff would, packages and images included"
    )
    check_command.add_argument("directory", type=Path, help="the market folder")
    check_command.add_argument(
        "--public-key",
        metavar="PUBLIC_KEY",
        help="the market key (RW...) EpicStaff pinned; without it, the key market.json lists",
    )
    add_json_option(check_command)

    schema_command = market_commands.add_parser(
        "schema", help="write the JSON Schemas of the market files"
    )
    schema_command.add_argument(
        "--out-dir", type=Path, required=True, help="directory to write the three schemas to"
    )
    add_json_option(schema_command)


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
    add_json_option(set_access_command)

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
    add_json_option(rotate_command)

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
    add_json_option(finish_command)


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
    add_json_option(listing_command)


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
    add_json_option(revoke_command)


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


Handler = Callable[[Output], Any]


def _market_handler(arguments: argparse.Namespace) -> Handler:
    """The market folder command parsed into `arguments`."""
    match arguments.market_command:
        case "init":
            metadata = MarketMetadata(
                name=arguments.name,
                description=arguments.description,
                homepage=arguments.homepage,
                contact=arguments.contact,
                access=arguments.access,
            )
            return lambda output: market_init(arguments.directory, arguments.key, metadata, output)
        case "add":
            return lambda output: market_add(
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
                output=output,
            )
        case "listing":
            # Read inside the command: an unreadable file is the command's usage error.
            return lambda output: market_listing(
                arguments.directory,
                arguments.plugin,
                arguments.key,
                _listing_details(arguments),
                output,
            )
        case "revoke":
            return lambda output: market_revoke(
                arguments.directory,
                arguments.plugin,
                arguments.key,
                _revocation_request(arguments),
                output,
            )
        case "set-access":
            return lambda output: market_set_access(
                arguments.directory, arguments.key, arguments.access, output
            )
        case "rotate-key":
            return lambda output: market_rotate_key(
                arguments.directory, arguments.key, arguments.new_public_key, output
            )
        case "finish-rotation":
            return lambda output: market_finish_rotation(
                arguments.directory, arguments.key, arguments.valid_for_days, output
            )
        case "check":
            return lambda output: market_check(arguments.directory, arguments.public_key, output)
        case "schema":
            return lambda output: market_schema(arguments.out_dir, output)
    raise AssertionError(f"unhandled market command {arguments.market_command}")


def _handler(arguments: argparse.Namespace) -> Handler:
    """The command, other than a market service command, parsed into `arguments`."""
    match arguments.command:
        case "validate":
            return lambda output: validate(arguments.target, arguments.spa_dir, output)
        case "pack":
            return lambda output: pack(
                arguments.source,
                arguments.spa_dir,
                arguments.key,
                arguments.out,
                download_wheels=arguments.download_wheels,
                platforms=arguments.platforms,
                local_wheel_paths=arguments.local_wheels,
                spa_lock=arguments.spa_lock,
                output=output,
            )
        case "keygen":
            return lambda output: keygen(arguments.out, output)
        case "sign":
            return lambda output: sign(arguments.package, arguments.key, output)
        case "verify":
            return lambda output: verify(arguments.package, arguments.trusted_key, output)
        case "schema":
            return lambda output: schema(arguments.out, output)
        case "market":
            return _market_handler(arguments)
        case "dev":
            return lambda output: develop(
                arguments.source,
                arguments.runtime_file,
                port=arguments.port,
                host=arguments.host,
                reload=arguments.reload,
                database_url=arguments.database_url,
                apply_migrations=arguments.apply_migrations,
                output=output,
            )
    raise AssertionError(f"unhandled command {arguments.command}")


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code.

    A command line the parser refuses exits with 2 (`SystemExit`), as argparse does, after its
    usage text on standard error or, with `--json`, the JSON document on standard output.
    """
    command_line = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser(json_errors=json_output_requested(_json_option_given(command_line)))
    arguments = parser.parse_args(command_line)
    # What a person runs to repeat this command (a market service command that needs one).
    arguments.command_line = command_line
    if arguments.command == "market" and market_service.handles(arguments):
        return market_service.run(arguments)
    return run_command(
        _handler(arguments), json_mode=json_output_requested(getattr(arguments, "json", False))
    )


def _json_option_given(command_line: Sequence[str]) -> bool:
    """Whether `--json` is on a command line the parser has not read yet: an option before
    `--`, after which every word is a value."""
    for word in command_line:
        if word == "--":
            return False
        if word == JSON_OPTION:
            return True
    return False


def run() -> NoReturn:
    sys.exit(main())
