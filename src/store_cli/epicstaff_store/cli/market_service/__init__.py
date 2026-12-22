"""`epicstaff-store market login|logout|whoami|profiles|view|account|dev|admin`: everything the
market service's console does, from the command line, for a person or an agent.

The commands call the market's CLI API (`/api/cli/*`) with a CLI session or a scoped API token
kept on this machine (`profiles`). Every command takes `--json` and ends with a stable exit code
(`render`); passwords and codes are read from the terminal only (`confirm`).
"""

import argparse
from collections.abc import Callable
from typing import Any

from epicstaff_store.cli.market_service import (
    account_commands,
    admin_commands,
    dev_commands,
    session_commands,
    view_commands,
)
from epicstaff_store.cli.market_service.call import is_market_service_command
from epicstaff_store.cli.market_service.call import run as run_command
from epicstaff_store.cli.output import Output, json_output_requested
from epicstaff_store.cli.output import run_command as run_local_command

COMMANDS = frozenset({"login", "logout", "whoami", "profiles", "view", "account", "dev", "admin"})


def register(market_commands: argparse._SubParsersAction) -> None:
    """Add the market service commands to `epicstaff-store market`."""
    session_commands.register(market_commands)
    view_commands.register(market_commands)
    account_commands.register(market_commands)
    dev_commands.register(market_commands)
    admin_commands.register(market_commands)


def handles(arguments: argparse.Namespace) -> bool:
    return arguments.market_command in COMMANDS


def local_handler(arguments: argparse.Namespace) -> Callable[[Output], Any] | None:
    """The handler of a command in the market service groups that needs no market, if it is
    one (`market dev keys proof`). Such a command sets the parser default `local_handler`: how
    to make its `run_command` handler from its arguments."""
    make = getattr(arguments, "local_handler", None)
    return make(arguments) if make is not None else None


def run(arguments: argparse.Namespace) -> int:
    """Run the market service command parsed into `arguments`; its exit code."""
    handler = local_handler(arguments)
    if handler is not None:
        return run_local_command(
            handler, json_mode=json_output_requested(getattr(arguments, "json", False))
        )
    if not is_market_service_command(arguments):
        raise AssertionError(f"unhandled market command {arguments.market_command}")
    return run_command(arguments)
