"""What `epicstaff-plugin describe` says about a command beyond its arguments, declared where the
command is defined: whether it uses the network, whether it may need a person, and the fields of
its `--json` `data`."""

import argparse
from dataclasses import dataclass

NEVER = "never"
SOMETIMES = "sometimes"
"""It exits 6 when the market asks for a person's confirmation, or a token's request needs one."""
ALWAYS = "always"
"""Only a person can run it: it asks for a password, a code or a secret at the terminal."""
MARKET_ANSWER = ("the market's JSON answer, unchanged; a list is {count, results}",)

_INFO = "epicstaff_command_info"


@dataclass(frozen=True)
class CommandInfo:
    network: bool = False
    person: str = NEVER
    data: tuple[str, ...] = ()


def describe_as(
    parser: argparse.ArgumentParser,
    *,
    data: tuple[str, ...],
    network: bool = False,
    person: str = NEVER,
) -> argparse.ArgumentParser:
    setattr(parser, _INFO, CommandInfo(network=network, person=person, data=data))
    return parser


def info_of(parser: argparse.ArgumentParser) -> CommandInfo | None:
    return getattr(parser, _INFO, None)
