"""`epicstaff-plugin describe`: every command of the parser is described once, and what only a
person can do says so."""

import argparse
import contextlib
import io
import json

import pytest

from epicstaff_plugin.cli.command_info import ALWAYS, NEVER
from epicstaff_plugin.cli.describe import commands_of
from epicstaff_plugin.cli.main import build_parser, main


@pytest.fixture(scope="module")
def description():
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        assert main(["describe", "--json"]) == 0
    document = json.loads(printed.getvalue())
    assert document["ok"] is True
    return document["data"]


def _leaf_commands(parser: argparse.ArgumentParser, prefix: str = "") -> dict[str, argparse.ArgumentParser]:
    subcommands = next((action for action in parser._actions if isinstance(action, argparse._SubParsersAction)), None)
    found = {}
    for name, command in (subcommands.choices if subcommands else {}).items():
        path = f"{prefix} {name}".strip()
        inner = _leaf_commands(command, path)
        found.update(inner or {path: command})
    return found


def test_every_command_of_the_parser_is_described_once(description):
    described = [command["command"] for command in description["commands"]]

    assert sorted(described) == sorted(_leaf_commands(build_parser()))
    assert len(described) == len(set(described))
    assert [path for path, _, _ in commands_of(build_parser())] == described


def test_a_secret_or_a_person_only_command_says_so(description):
    commands = {command["command"]: command for command in description["commands"]}

    assert commands["market account password"]["needs_person"] == ALWAYS
    assert commands["market dev keys register"]["needs_person"] == ALWAYS
    assert commands["validate"]["needs_person"] == NEVER and not commands["validate"]["network"]
    assert commands["market dev upload"]["network"]
    setup_link = next(argument for argument in commands["market account setup"]["arguments"] if argument["positional"])
    assert setup_link["secret"] and setup_link["kind"] == "secret"
    assert "upload_progress" in commands["market dev upload"]["events"]
