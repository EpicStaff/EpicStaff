"""Every command the terminal UI can run, read from `describe`: the parser itself.

A command's form is made from its arguments' kinds (`describe`'s `kind`: a flag, a choice, a
path, a number, text, a secret), so a command added to the parser appears here with its form
and needs nothing from the UI. `argv` turns the values of a form back into the command line the
parser reads.

Some commands and options are not offered, because in the UI they would wait on something it
cannot give them: `dev` serves a backend until stopped, `--wait` and `--follow` poll for many
minutes (the UI watches a build or a pending action itself, and can be left), and
`--token-stdin` reads standard input.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from epicstaff_plugin.cli.describe import description
from epicstaff_plugin.cli.main import build_parser

NOT_IN_UI = {
    "dev": "it serves a plugin's backend until you stop it: run it in a terminal",
    "describe": "it describes the commands for an agent: this screen shows them",
}
"""Commands the UI does not run, and why."""
HIDDEN_ARGUMENTS = frozenset({"json", "no_input", "wait", "wait_timeout", "follow", "token_stdin"})
"""Options the UI never sets: its own output and input, and the waits it does itself."""
MARKET_ARGUMENTS = frozenset({"market", "allow_http", "profile"})
"""The options every market service command takes, which the UI fills from the signed-in
market and profile."""

FLAG = "flag"
CHOICE = "choice"
NUMBER = "number"
TEXT = "text"
SECRET = "secret"
PATH_KINDS = frozenset({"path", "file", "directory", "new_path"})


@dataclass(frozen=True)
class Argument:
    name: str
    flags: tuple[str, ...]
    positional: bool
    required: bool
    kind: str
    multiple: bool
    choices: tuple[str, ...] | None
    default: Any
    help: str
    label: str

    @property
    def secret(self) -> bool:
        return self.kind == SECRET

    @property
    def is_path(self) -> bool:
        return self.kind in PATH_KINDS


@dataclass(frozen=True)
class Command:
    path: str
    help: str
    arguments: tuple[Argument, ...]
    network: bool
    needs_person: str

    @property
    def group(self) -> str:
        """Where the command is listed: its words but the last (`market dev builds`)."""
        words = self.path.split()
        return " ".join(words[:-1]) if len(words) > 1 else "plugin"

    @property
    def takes_market(self) -> bool:
        return any(argument.name == "market" for argument in self.arguments)

    def argument(self, name: str) -> Argument | None:
        return next((argument for argument in self.arguments if argument.name == name), None)

    def form_arguments(self) -> tuple[Argument, ...]:
        """The arguments a person fills in: not the hidden ones, not the market options."""
        return tuple(
            argument
            for argument in self.arguments
            if argument.name not in HIDDEN_ARGUMENTS and argument.name not in MARKET_ARGUMENTS
        )


class Catalog:
    """The commands, by their path (`market dev upload`)."""

    def __init__(self, commands: Iterable[Command]):
        self._commands = {command.path: command for command in commands}

    @classmethod
    def load(cls) -> "Catalog":
        return cls(_command(entry) for entry in description(build_parser())["commands"])

    def __iter__(self):
        return iter(self._commands.values())

    def get(self, path: str) -> Command:
        try:
            return self._commands[path]
        except KeyError:
            raise KeyError(f"no command {path}") from None

    def search(self, text: str) -> list[Command]:
        """The commands whose path or help holds every word of `text`, in the order listed."""
        words = text.lower().split()
        return [
            command
            for command in self._commands.values()
            if all(word in f"{command.path} {command.help}".lower() for word in words)
        ]


def argv(command: Command, values: Mapping[str, Any]) -> list[str]:
    """The command line that gives `command` these values (by argument name).

    A value left empty is left out; a flag is given when true; a value of a repeatable option
    is given once per item. Positional values come after the options, behind `--` when one of
    them starts with `-`, so a value is never read as an option.
    """
    options: list[str] = []
    positional: list[str] = []
    for argument in command.arguments:
        value = values.get(argument.name)
        if _empty(value):
            continue
        if argument.positional:
            positional.extend(_texts(value))
        elif argument.kind == FLAG:
            if value is True:
                options.append(argument.flags[0])
        else:
            for text in _texts(value) if argument.multiple else [_text(value)]:
                options.extend([argument.flags[0], text])
    separator = ["--"] if any(text.startswith("-") for text in positional) else []
    return [*command.path.split(), *options, *separator, *positional]


def shown_command_line(command: Command, values: Mapping[str, Any]) -> str:
    """The command line for a person to read or copy, a secret value hidden."""
    hidden = {
        argument.name: "<hidden>"
        for argument in command.arguments
        if argument.secret and not _empty(values.get(argument.name))
    }
    words = argv(command, {**values, **hidden})
    return " ".join(["epicstaff-plugin", *(_quoted(word) for word in words)])


def _quoted(word: str) -> str:
    return (
        word
        if word and all(character.isalnum() or character in "-_./:=@~<>" for character in word)
        else repr(word)
    )


def _empty(value: Any) -> bool:
    return value is None or value is False or value == "" or value == [] or value == ()


def _texts(value: Any) -> list[str]:
    if isinstance(value, list | tuple):
        return [_text(item) for item in value if not _empty(item)]
    return [_text(value)]


def _text(value: Any) -> str:
    return str(value)


def _command(entry: Mapping[str, Any]) -> Command:
    return Command(
        path=entry["command"],
        help=entry["help"],
        arguments=tuple(_argument(argument) for argument in entry["arguments"]),
        network=bool(entry["network"]),
        needs_person=str(entry["needs_person"]),
    )


def _argument(entry: Mapping[str, Any]) -> Argument:
    flags = tuple(entry["flags"])
    return Argument(
        name=entry["name"],
        flags=flags,
        positional=bool(entry["positional"]),
        required=bool(entry["required"]),
        kind=entry["kind"],
        multiple=bool(entry["multiple"]),
        choices=tuple(entry["choices"]) if entry["choices"] else None,
        default=entry["default"],
        help=entry["help"],
        label=entry["prompt"] or _label(entry["name"], flags),
    )


def _label(name: str, flags: tuple[str, ...]) -> str:
    word = flags[0].lstrip("-") if flags else name
    return word.replace("-", " ").replace("_", " ").capitalize()
