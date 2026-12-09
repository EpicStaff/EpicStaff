"""Entry point of `epicstaff-plugin`.

Exit codes: 0 ok (for `dev`: stopped), 1 validation failed or refused (for `dev`: could not
start), 2 usage error, 3 (`--wait` only) the outcome is unknown. The market service commands
(`market login|logout|whoami|profiles|account|dev|admin`) add 4 sign in needed, 5 not
permitted, 6 a person must confirm and 7 try later (`market_service.render`).

Every command takes `--json` (or `EPICSTAFF_PLUGIN_OUTPUT=json`): one JSON document on standard
output, a command line the parser refuses included (`output`), and progress events on standard
error (`events`). Run at a terminal without a value it requires, a command asks for it
(`prompts`); `describe` tells an agent all of this from the parser itself (`describe`).

`epicstaff-plugin` with no command at all opens the terminal UI, and only at a person's
terminal (`epicstaff_plugin.tui.launch`); anywhere else it prints its usage and exits 2.
"""

import argparse
import functools
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from epicstaff_plugin.cli import market_service
from epicstaff_plugin.cli.backend_wheels import DEFAULT_PLATFORMS
from epicstaff_plugin.cli.command_info import describe_as
from epicstaff_plugin.cli.describe import describe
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
from epicstaff_plugin.cli.market_service import tls
from epicstaff_plugin.cli.output import (
    EXIT_USAGE,
    INTERRUPTED,
    JSON_OPTION,
    CommandError,
    Output,
    add_output_options,
    json_output_requested,
    print_json,
    run_command,
    usage_envelope,
)
from epicstaff_plugin.cli.pack import pack
from epicstaff_plugin.cli.prompts import (
    DIRECTORY,
    FILE,
    NEW_PATH,
    PATH,
    TEXT,
    Prompter,
    fill_missing,
    only_package_here,
    package_file_for,
    plugin_source_here,
    prompted,
    prompting_allowed_for,
    relax_required,
)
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
from epicstaff_plugin.tui import launch


class CommandLineRefusedError(Exception):
    """A command line the parser refused, raised instead of exiting (`raise_errors`)."""

    def __init__(self, message: str, usage: str):
        self.usage = usage
        super().__init__(message)


class CommandLineParser(argparse.ArgumentParser):
    """argparse's parser, which with `json_errors` answers a command line it refuses with the
    JSON document instead of its usage text, and with `raise_errors` raises
    `CommandLineRefusedError` (a command run in this process); every subcommand's parser is one
    too."""

    def __init__(
        self, *args: Any, json_errors: bool = False, raise_errors: bool = False, **kwargs: Any
    ):
        self.json_errors = json_errors
        self.raise_errors = raise_errors
        # Whether to ask is decided from the words of the command line before it is parsed
        # (`prompting_allowed_for`), so `--no-in` must not pass for `--no-input`.
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def add_subparsers(self, **kwargs: Any) -> argparse._SubParsersAction:
        kwargs.setdefault(
            "parser_class",
            functools.partial(
                CommandLineParser, json_errors=self.json_errors, raise_errors=self.raise_errors
            ),
        )
        return super().add_subparsers(**kwargs)

    def error(self, message: str) -> NoReturn:
        if self.raise_errors:
            raise CommandLineRefusedError(message, self.format_usage().strip())
        if not self.json_errors:
            super().error(message)
        print_json(usage_envelope(message, self.format_usage().strip()))
        self.exit(EXIT_USAGE)


def build_parser(
    *, json_errors: bool = False, raise_errors: bool = False
) -> argparse.ArgumentParser:
    parser = CommandLineParser(
        json_errors=json_errors,
        raise_errors=raise_errors,
        prog="epicstaff-plugin",
        description=(
            "Validate, package and sign EpicStaff plugins, run a backend for development, "
            "and publish plugins in a market."
        ),
    )
    # Before a command, as on each market command: `epicstaff-plugin --insecure` alone opens the
    # terminal UI with the checks off (`launch`).
    parser.add_argument(
        tls.INSECURE_OPTION,
        dest="insecure_before_command",
        action="store_true",
        help="skip TLS certificate checks for market connections, for a market you run behind a "
        "private CA; alone, opens the terminal UI so",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    validate_command = commands.add_parser(
        "validate", help="check a plugin source directory or a built .esplugin package"
    )
    describe_as(validate_command, data=("kind", "path", "id", "version", "signed", "warnings"))
    prompted(
        validate_command.add_argument(
            "target", type=Path, help="source directory or .esplugin file"
        ),
        "Package path (folder or .esplugin)",
        PATH,
        default=plugin_source_here,
    )
    validate_command.add_argument(
        "--spa-dir", type=Path, help="the built single-page app to check with a source directory"
    )
    add_output_options(validate_command)

    pack_command = commands.add_parser("pack", help="build a deterministic .esplugin package")
    describe_as(
        pack_command,
        network=True,  # --download-wheels runs pip download.
        data=(
            "path",
            "id",
            "version",
            "files",
            "size",
            "sha256",
            "signed",
            "key_id",
            "spa_lock",
            "notice",
            "warnings",
        ),
    )
    prompted(
        pack_command.add_argument("source", type=Path, help="plugin source directory"),
        "Plugin source folder",
        DIRECTORY,
        default=plugin_source_here,
    )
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
    prompted(
        pack_command.add_argument("--out", type=Path, required=True, help="package file to write"),
        "Package file to write",
        NEW_PATH,
        default=package_file_for("source"),
    )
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
    add_output_options(pack_command)

    keygen_command = commands.add_parser("keygen", help="create a signing key pair")
    describe_as(
        keygen_command,
        data=(
            "key_id",
            "fingerprint",
            "public_key",
            "secret_key_path",
            "public_key_path",
            "trusted_keys_entry",
        ),
    )
    prompted(
        keygen_command.add_argument(
            "--out",
            type=Path,
            required=True,
            help="path prefix; writes <prefix>.key and <prefix>.pub",
        ),
        "Key file prefix (writes <prefix>.key and <prefix>.pub)",
        NEW_PATH,
    )
    add_output_options(keygen_command)

    sign_command = commands.add_parser("sign", help="add or replace a package's signature")
    describe_as(sign_command, data=("path", "id", "version", "key_id", "fingerprint"))
    prompted(
        sign_command.add_argument("package", type=Path, help=".esplugin file"),
        "Package file (.esplugin)",
        FILE,
        default=only_package_here,
    )
    prompted(
        sign_command.add_argument(
            "--key", type=Path, required=True, help="unencrypted minisign secret key"
        ),
        "Secret key file",
        FILE,
    )
    add_output_options(sign_command)

    verify_command = commands.add_parser(
        "verify", help="say whether a package installs as trusted or untrusted"
    )
    describe_as(
        verify_command,
        data=("path", "id", "version", "trust", "signature", "key_id", "key_name"),
    )
    prompted(
        verify_command.add_argument("package", type=Path, help=".esplugin file"),
        "Package file (.esplugin)",
        FILE,
        default=only_package_here,
    )
    verify_command.add_argument(
        "--trusted-key",
        action="append",
        default=[],
        metavar="NAME:PUBLIC_KEY",
        help="a key to trust, as in PLUGINS_TRUSTED_SIGNING_KEYS; repeat for more",
    )
    add_output_options(verify_command)

    schema_command = commands.add_parser("schema", help="write the manifest JSON Schema")
    describe_as(schema_command, data=("path", "schema"))
    prompted(
        schema_command.add_argument("--out", type=Path, required=True, help="file to write"),
        "Schema file to write",
        NEW_PATH,
    )
    add_output_options(schema_command)

    _add_market_commands(commands)

    dev_command = commands.add_parser(
        "dev",
        help="serve a plugin's backend from its source, for EpicStaff's plugin development mode",
    )
    describe_as(
        dev_command,
        data=(
            "id",
            "name",
            "version",
            "installed_version",
            "backend_url",
            "plugin_url",
            "reload",
            "database",
            "warnings",
        ),
    )
    prompted(
        dev_command.add_argument("source", type=Path, help="plugin source directory"),
        "Plugin source folder",
        DIRECTORY,
        default=plugin_source_here,
    )
    prompted(
        dev_command.add_argument(
            "--runtime-file",
            type=Path,
            required=True,
            metavar="FILE",
            help="the development runtime file downloaded from EpicStaff; keep it outside the "
            "source",
        ),
        "Runtime file (downloaded from EpicStaff)",
        FILE,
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
    add_output_options(dev_command)

    describe_command = commands.add_parser(
        "describe",
        help="describe every command, its arguments, exit codes, error codes and events, for "
        "an agent (--json), or print the guide for agents (--guide)",
    )
    describe_as(
        describe_command,
        data=(
            "program",
            "version",
            "format",
            "output",
            "prompts",
            "exit_codes",
            "error_codes",
            "market_error_codes",
            "warning_codes",
            "events",
            "commands",
            "with --guide: guide",
        ),
    )
    describe_command.add_argument(
        "--guide", action="store_true", help="print the guide for agents that drive this tool"
    )
    add_output_options(describe_command)
    return parser


def _add_market_commands(commands: argparse._SubParsersAction) -> None:
    market_command = commands.add_parser(
        "market",
        help=(
            "create, fill, revoke from, re-key and check a plugin market folder, or work with a "
            "market service: sign in, upload builds and submit versions, review and moderate"
        ),
    )
    market_commands = market_command.add_subparsers(
        dest="market_command", required=True, metavar="command"
    )

    init_command = market_commands.add_parser(
        "init", help="create a market folder signed with your key"
    )
    describe_as(init_command, data=("directory", "name", "access", "key"))
    prompted(
        init_command.add_argument(
            "directory", type=Path, help="the market folder (made if missing)"
        ),
        "Market folder (made if missing)",
        NEW_PATH,
    )
    init_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    prompted(
        init_command.add_argument(
            "--name", required=True, help="the market's name, shown in EpicStaff"
        ),
        "Market name (shown in EpicStaff)",
        TEXT,
    )
    init_command.add_argument("--description", help="one paragraph about the market")
    init_command.add_argument("--homepage", help="https:// address of the market's web page")
    init_command.add_argument("--contact", help="an e-mail address or URL to reach the market")
    init_command.add_argument(
        "--access",
        choices=MARKET_ACCESS_VALUES,
        default="public",
        help="token: the market's host asks for a read token (default: public)",
    )
    add_output_options(init_command)

    add_command = market_commands.add_parser(
        "add", help="publish a package in the market, re-signed with the market's key"
    )
    describe_as(
        add_command,
        data=(
            "directory",
            "id",
            "version",
            "channel",
            "package_path",
            "sha256",
            "size",
            "index_sequence",
            "key",
        ),
    )
    _market_folder(add_command)
    prompted(
        add_command.add_argument("package", type=Path, help=".esplugin file to publish"),
        "Package file (.esplugin)",
        FILE,
        default=only_package_here,
    )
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
    add_output_options(add_command)

    _add_listing_command(market_commands)
    _add_revoke_command(market_commands)
    _add_key_and_access_commands(market_commands)
    market_service.register(market_commands)

    check_command = market_commands.add_parser(
        "check", help="check a market folder as EpicStaff would, packages and images included"
    )
    describe_as(
        check_command,
        data=(
            "directory",
            "name",
            "index_sequence",
            "plugins",
            "versions",
            "revocations_sequence",
            "key",
            "rotating",
            "notes",
        ),
    )
    _market_folder(check_command)
    check_command.add_argument(
        "--public-key",
        metavar="PUBLIC_KEY",
        help="the market key (RW...) EpicStaff pinned; without it, the key market.json lists",
    )
    add_output_options(check_command)

    schema_command = market_commands.add_parser(
        "schema", help="write the JSON Schemas of the market files"
    )
    describe_as(schema_command, data=("directory", "schemas"))
    schema_command.add_argument(
        "--out-dir", type=Path, required=True, help="directory to write the three schemas to"
    )
    add_output_options(schema_command)


def _add_key_and_access_commands(market_commands: argparse._SubParsersAction) -> None:
    set_access_command = market_commands.add_parser(
        "set-access", help="say in market.json whether the market's host asks for a read token"
    )
    describe_as(set_access_command, data=("directory", "name", "access", "key"))
    _market_folder(set_access_command)
    set_access_command.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key of the market"
    )
    set_access_command.add_argument(
        "--access",
        choices=MARKET_ACCESS_VALUES,
        required=True,
        help="token: the market's host asks for a read token; public: it does not",
    )
    add_output_options(set_access_command)

    rotate_command = market_commands.add_parser(
        "rotate-key",
        help="announce a new signing key, endorsed by the current one, before switching to it",
    )
    describe_as(rotate_command, data=("directory", "retiring", "new", "next_command"))
    _market_folder(rotate_command)
    rotate_command.add_argument(
        "--key",
        type=Path,
        required=True,
        help="unencrypted minisign secret key the market signs with now",
    )
    prompted(
        rotate_command.add_argument(
            "--new-public-key",
            required=True,
            metavar="PUBLIC_KEY",
            help="the new key's public key (RW...), as its .pub file's last line",
        ),
        "New public key (RW..., the .pub file's last line)",
        TEXT,
    )
    add_output_options(rotate_command)

    finish_command = market_commands.add_parser(
        "finish-rotation",
        help="switch to the announced key: re-sign packages and files with it, drop the old key",
    )
    describe_as(
        finish_command,
        data=("directory", "key", "retired", "resigned_packages", "index_sequence"),
    )
    _market_folder(finish_command)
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
    add_output_options(finish_command)


def _add_listing_command(market_commands: argparse._SubParsersAction) -> None:
    listing_command = market_commands.add_parser(
        "listing",
        help="set what the store shows about a listed plugin: description, links and images",
    )
    describe_as(listing_command, data=("directory", "id", "index_sequence", "copied_images", "key"))
    _market_folder(listing_command)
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
    add_output_options(listing_command)


def _add_revoke_command(market_commands: argparse._SubParsersAction) -> None:
    revoke_command = market_commands.add_parser(
        "revoke",
        help="pull back versions of a plugin: EpicStaff refuses to install them and warns where "
        "they are installed",
    )
    describe_as(
        revoke_command,
        data=(
            "directory",
            "id",
            "versions",
            "all_versions",
            "revocations_sequence",
            "index_sequence",
            "notes",
            "key",
        ),
    )
    _market_folder(revoke_command)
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
    prompted(
        revoke_command.add_argument(
            "--reason",
            required=True,
            help="why, in plain text of at most 200 characters, shown to every Superadmin affected",
        ),
        "Reason (at most 200 characters, shown to every Superadmin affected)",
        TEXT,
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
    add_output_options(revoke_command)


def _market_folder(command: argparse.ArgumentParser) -> None:
    prompted(
        command.add_argument("directory", type=Path, help="the market folder"),
        "Market folder",
        DIRECTORY,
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


def local_handler(arguments: argparse.Namespace) -> Handler:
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
        case "describe":
            return lambda output: describe(build_parser(), arguments.guide, output)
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
    if launch.terminal_ui_wanted(command_line):
        exit_code = launch.open_terminal_ui(command_line)
        if exit_code is not None:
            return exit_code
    parser = build_parser(json_errors=json_output_requested(_json_option_given(command_line)))
    asking = prompting_allowed_for(command_line)
    if asking:
        relax_required(parser, command_line)
    arguments = parser.parse_args(command_line)
    if asking:
        try:
            fill_missing(parser, arguments, Prompter())
        except KeyboardInterrupt:
            return Output(json_mode=False).failure(
                CommandError("stopped", code=INTERRUPTED.name, exit_code=INTERRUPTED.exit_code)
            )
    # What a person runs to repeat this command (a market service command that needs one).
    arguments.command_line = command_line
    if arguments.command == "market" and market_service.handles(arguments):
        arguments.insecure = getattr(arguments, "insecure", False) or getattr(
            arguments, "insecure_before_command", False
        )
        return market_service.run(arguments)
    return run_command(
        local_handler(arguments), json_mode=json_output_requested(getattr(arguments, "json", False))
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
