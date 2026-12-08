"""Every command the terminal UI's command line (`:`) can run, read from `describe`: the parser
itself, so a command added to the parser is completed and run here with nothing from the UI.

Some commands and options are refused, because in the UI they would wait on something it cannot
give them: `dev` serves a backend until stopped, `--wait` and `--follow` poll for many minutes
(the UI watches a build itself, and can be left), and `--token-stdin` reads standard input.
`--json` and `--no-input` are the UI's own: it always runs commands that way.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from epicstaff_plugin.cli.describe import description
from epicstaff_plugin.cli.main import build_parser

PROGRAM = "epicstaff-plugin"
NOT_IN_UI = {
    "dev": "it serves a plugin's backend until you stop it: run it in a terminal",
}
"""Commands the UI does not run, and why."""
REFUSED_OPTIONS = {
    "--wait": "the UI follows a build itself: run the command without it",
    "--wait-timeout": "the UI follows a build itself: run the command without it",
    "--follow": "the log is shown once here: run the command without it",
    "--token-stdin": "standard input is not read here: sign in with S, or run it in a terminal",
}
"""Options the UI never passes on, and why."""
SECRET = "secret"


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


@dataclass(frozen=True)
class Command:
    path: str
    help: str
    arguments: tuple[Argument, ...]

    @property
    def takes_market(self) -> bool:
        return any(argument.name == "market" for argument in self.arguments)

    @property
    def has_secret(self) -> bool:
        return any(argument.kind == SECRET for argument in self.arguments)

    def argument(self, name: str) -> Argument | None:
        return next((argument for argument in self.arguments if argument.name == name), None)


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

    def command_of(self, words: Sequence[str]) -> Command | None:
        """The command the words start with: the longest path they begin with."""
        for length in range(len(words), 0, -1):
            found = self._commands.get(" ".join(words[:length]))
            if found is not None:
                return found
        return None

    def completions(self, text: str) -> list[str]:
        """What the word being typed can become: the next words of the command paths the words
        before it begin, or the command's options once the path is whole."""
        words = text.split()
        typed = "" if text.endswith(" ") or not text else words.pop()
        command = self.command_of(words)
        if command is not None and len(command.path.split()) == len(words):
            options = (flag for argument in command.arguments for flag in argument.flags)
            candidates = {flag for flag in options if flag.startswith("--")}
        else:
            depth = len(words)
            candidates = {
                path.split()[depth]
                for path in self._commands
                if path.split()[:depth] == words and len(path.split()) > depth
            }
        return sorted(candidate for candidate in candidates if candidate.startswith(typed))

    def refusal(self, words: Sequence[str]) -> str | None:
        """Why the UI does not run this command line; None when it does."""
        command = self.command_of(words)
        if command is None:
            return "not a command: Tab completes the command names"
        reason = NOT_IN_UI.get(command.path)
        if reason is not None:
            return f"{command.path}: {reason}"
        for word in words:
            reason = REFUSED_OPTIONS.get(word.split("=", 1)[0])
            if reason is not None:
                return f"{word}: {reason}"
        return None


def completed(text: str, candidates: Sequence[str]) -> str:
    """`text` with its last word grown to what every candidate shares (a shell's Tab), and a
    space after a word that is whole."""
    if not candidates:
        return text
    stem = text[: text.rfind(" ") + 1]
    shared = candidates[0]
    for candidate in candidates[1:]:
        while not candidate.startswith(shared):
            shared = shared[:-1]
    return stem + shared + (" " if len(candidates) == 1 else "")


def _command(entry: dict[str, Any]) -> Command:
    return Command(
        path=entry["command"],
        help=entry["help"],
        arguments=tuple(
            Argument(
                name=argument["name"],
                flags=tuple(argument["flags"]),
                positional=bool(argument["positional"]),
                required=bool(argument["required"]),
                kind=argument["kind"],
                multiple=bool(argument["multiple"]),
                choices=tuple(argument["choices"]) if argument["choices"] else None,
                default=argument["default"],
            )
            for argument in entry["arguments"]
        ),
    )
