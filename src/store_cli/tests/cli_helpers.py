"""Reading what a command printed with `--json`."""

import json

from epicstaff_store.cli.command_info import info_of
from epicstaff_store.cli.describe import commands_of
from epicstaff_store.cli.main import build_parser


def problem_text(capsys) -> str:
    """The problems of the `--json` failure the command just printed, one `loc: message` line
    each: what a rule reports, apart from how a person reads it."""
    document = json.loads(capsys.readouterr().out)
    details = document["error"]["details"] or {}
    return "".join(f"{problem['loc']}: {problem['message']}\n" for problem in details.get("problems", []))


def assert_declared_data(command: str, data: dict) -> None:
    """`data`'s fields are among those `describe` declares for `command` (such as `pack` or
    `market init`): what an agent reads of the description holds for what the command prints."""
    parsers = {path: parser for path, _, parser in commands_of(build_parser())}
    declared = set(info_of(parsers[command]).data)
    assert set(data) <= declared, f"{command}: {sorted(set(data) - declared)} not declared"
