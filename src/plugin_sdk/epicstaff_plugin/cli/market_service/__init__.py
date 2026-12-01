"""`epicstaff-plugin market login|logout|whoami|profiles|account|dev|admin`: everything the
market service's console does, from the command line, for a person or an agent.

The commands call the market's CLI API (`/api/cli/*`) with a CLI session or a scoped API token
kept on this machine (`profiles`). Every command takes `--json` and ends with a stable exit code
(`render`); passwords and codes are read from the terminal only (`confirm`).
"""

import argparse

from epicstaff_plugin.cli.market_service import (
    account_commands,
    admin_commands,
    dev_commands,
    session_commands,
)
from epicstaff_plugin.cli.market_service.call import is_market_service_command
from epicstaff_plugin.cli.market_service.call import run as run_command

COMMANDS = frozenset({"login", "logout", "whoami", "profiles", "account", "dev", "admin"})


def register(market_commands: argparse._SubParsersAction) -> None:
    """Add the market service commands to `epicstaff-plugin market`."""
    session_commands.register(market_commands)
    account_commands.register(market_commands)
    dev_commands.register(market_commands)
    admin_commands.register(market_commands)


def handles(arguments: argparse.Namespace) -> bool:
    return arguments.market_command in COMMANDS


def run(arguments: argparse.Namespace) -> int:
    """Run the market service command parsed into `arguments`; its exit code."""
    offline = getattr(arguments, "offline_handler", None)
    if offline is not None:
        return offline(arguments)
    if not is_market_service_command(arguments):
        raise AssertionError(f"unhandled market command {arguments.market_command}")
    return run_command(arguments)
