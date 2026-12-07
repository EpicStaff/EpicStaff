"""Asking a person at the terminal: a value a command was run without, a password, a code.

Every argument a command requires carries a `Prompt` (`prompted` declares it beside the argument;
a few shared ids get one from `_SHARED_PROMPTS`): the label a person reads, the kind of value, and
a default. When asking is allowed, `relax_required` lets the parser accept a command line without
them and `fill_missing` asks for each one left out, in the order the command declares them, before
the command runs. A value given on the command line is never asked again.

Asking is allowed only when none of these holds (`prompting_allowed`): `--no-input`, `--json` or
`EPICSTAFF_PLUGIN_OUTPUT=json`, a non-empty `CI` variable, standard input that is not a terminal.
Then nothing is asked and nothing waits: a value left out is the parser's usage error (exit 2), and
what only a person may type (a password, a code) is exit 6 (`market_service.confirm`).

A value is typed on standard input with line editing and, for a path, Tab completion (GNU readline
or macOS libedit). A secret is read without echo from the controlling terminal, never from
standard input. The question is written to standard error; standard output stays the result.
A bad answer is asked again with the reason; Ctrl-C or Ctrl-D stops the command (`interrupted`).
"""

import argparse
import contextlib
import glob
import io
import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from epicstaff_plugin.cli.output import (
    JSON_OPTION,
    NO_INPUT_OPTION,
    descriptor_redirected,
    json_output_requested,
)

CI_ENVIRONMENT_VARIABLE = "CI"
MAX_ANSWER_LENGTH = 1024
HELP_OPTIONS = frozenset({"-h", "--help"})
PLUGIN_MANIFEST = "manifest.json"
PACKAGE_SUFFIX = ".esplugin"

# The kinds of value a prompt asks for; `describe` names them.
PATH = "path"
"""An existing file or directory."""
FILE = "file"
DIRECTORY = "directory"
NEW_PATH = "new_path"
"""Where the command writes: not checked when asked."""
CHOICE = "choice"
TEXT = "text"
SECRET = "secret"
KINDS = (PATH, FILE, DIRECTORY, NEW_PATH, CHOICE, TEXT, SECRET)
PATH_KINDS = frozenset({PATH, FILE, DIRECTORY, NEW_PATH})

Default = str | Callable[[argparse.Namespace], str | None] | None
"""A default, or how to find one from the values known so far (None: there is none)."""

_RELAXED = "epicstaff_prompt_relaxed"
_PROMPT = "epicstaff_prompt"


class PromptCancelled(KeyboardInterrupt):
    """Ctrl-D at a question: the command stops as with Ctrl-C (`interrupted`, exit 3)."""


@dataclass(frozen=True)
class Prompt:
    label: str
    kind: str = TEXT
    default: Default = None

    def default_for(self, namespace: argparse.Namespace) -> str | None:
        if callable(self.default):
            return self.default(namespace)
        return self.default


def prompted(
    action: argparse.Action, label: str, kind: str | None = None, default: Default = None
) -> argparse.Action:
    """Declare how a person is asked for `action`'s value when it is left out."""
    if kind is not None and kind not in KINDS:
        raise AssertionError(f"unknown prompt kind {kind}")
    setattr(action, _PROMPT, Prompt(label, kind or _kind_of(action, None), default))
    return action


# Ids and values many market service commands share, asked for the same way everywhere. An
# argument is named by what it holds, so `token_id` is always a token's id; one these labels do
# not fit declares its own (`prompted`).
_SHARED_PROMPTS: Mapping[str, tuple[str, str | None]] = {
    "release_id": ("Release id", TEXT),
    "release": ("Release id", TEXT),
    "plugin": ("Plugin id", TEXT),
    "developer_id": ("Developer id", TEXT),
    "key_id": ("Key id", TEXT),
    "token_id": ("Token id", TEXT),
    "admin_id": ("Administrator id", TEXT),
    "action_id": ("Pending action id", TEXT),
    "exception_id": ("Check exception id", TEXT),
    "display_name": ("Display name", TEXT),
    "path": ("Path inside the package", TEXT),
    "sha256": ("The image's sha256", TEXT),
    "version": ("Version", TEXT),
    "number": ("Revision number", TEXT),
    "finding": ("Finding number", TEXT),
    "reason": ("Reason", TEXT),
    "message": ("Message for the users of that version", TEXT),
    "label": ("Label", TEXT),
    "name": ("Display name", TEXT),
    "email": ("E-mail", TEXT),
    "category": ("Category", CHOICE),
    "kind": ("Kind", CHOICE),
    "mode": ("Access", CHOICE),
    "access": ("Access", CHOICE),
    "scopes": ("Scopes", CHOICE),
    "key": ("Secret key file", FILE),
    "file": ("File", FILE),
    "out": ("Output file", NEW_PATH),
    "out_dir": ("Output directory", NEW_PATH),
}


def is_required(action: argparse.Action) -> bool:
    """Whether the command line must give `action` (before `relax_required`)."""
    return bool(action.required or getattr(action, _RELAXED, False))


def prompt_of(action: argparse.Action) -> Prompt | None:
    """How a person is asked for a required `action`; None for an optional one."""
    declared = getattr(action, _PROMPT, None)
    if declared is not None:
        return declared
    if not is_required(action) or isinstance(action, argparse._SubParsersAction):
        return None
    label, kind = _SHARED_PROMPTS.get(
        action.dest, (action.dest.replace("_", " ").capitalize(), None)
    )
    return Prompt(label, _kind_of(action, kind))


def _kind_of(action: argparse.Action, kind: str | None) -> str:
    if action.choices is not None:
        return CHOICE
    if kind is not None:
        return kind
    return FILE if action.type is Path else TEXT


def multiple(action: argparse.Action) -> bool:
    return isinstance(action, argparse._AppendAction)


# --- when asking is allowed -------------------------------------------------------------------------


def stdin_is_terminal() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def prompting_allowed(
    *, no_input: bool, json_mode: bool, environment: Mapping[str, str] | None = None
) -> bool:
    environment = os.environ if environment is None else environment
    if no_input or json_mode:
        return False
    if environment.get(CI_ENVIRONMENT_VARIABLE, "").strip():
        return False
    return stdin_is_terminal()


def prompting_allowed_for(command_line: Sequence[str]) -> bool:
    """`prompting_allowed` for a command line the parser has not read yet: its options before
    `--`."""
    options = _options(command_line)
    return prompting_allowed(
        no_input=NO_INPUT_OPTION in options,
        json_mode=json_output_requested(JSON_OPTION in options),
    )


def _options(command_line: Sequence[str]) -> set[str]:
    options = set()
    for word in command_line:
        if word == "--":
            break
        options.add(word)
    return options


# --- before and after parsing --------------------------------------------------------------------


def relax_required(parser: argparse.ArgumentParser, command_line: Sequence[str]) -> None:
    """Let `parser` accept a command line without a required value, to ask for it instead.

    Not for `--help`, which shows each command's usage as written."""
    if HELP_OPTIONS & _options(command_line):
        return
    for action in _all_actions(parser):
        if not action.required or prompt_of(action) is None:
            continue
        action.required = False
        if not action.option_strings and action.nargs is None:
            action.nargs = "?"
            action.default = None
        setattr(action, _RELAXED, True)


def fill_missing(
    parser: argparse.ArgumentParser, arguments: argparse.Namespace, prompter: "Prompter"
) -> None:
    """Ask for each value of the command parsed into `arguments` that the command line left out.

    Raises:
        PromptCancelled, KeyboardInterrupt: The person stopped.
        SystemExit: Nothing could be read (exit 2, as the parser would have).
    """
    command = selected_parser(parser, arguments)
    for action in command._actions:
        if not getattr(action, _RELAXED, False):
            continue
        if getattr(arguments, action.dest, None) not in (None, []):
            continue
        prompt = prompt_of(action)
        if prompt is None:
            continue
        value = prompter.ask(prompt, action, arguments)
        if value is None:
            command.error(f"the following arguments are required: {_argument_name(action)}")
        setattr(arguments, action.dest, value)


def selected_parser(
    parser: argparse.ArgumentParser, arguments: argparse.Namespace
) -> argparse.ArgumentParser:
    """The (sub)command's own parser that `arguments` were parsed for."""
    while True:
        subcommands = subcommands_of(parser)
        if subcommands is None:
            return parser
        name = getattr(arguments, subcommands.dest, None)
        if name not in subcommands.choices:
            return parser
        parser = subcommands.choices[name]


def subcommands_of(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next(
        (action for action in parser._actions if isinstance(action, argparse._SubParsersAction)),
        None,
    )


def _all_actions(parser: argparse.ArgumentParser) -> Iterator[argparse.Action]:
    subcommands = subcommands_of(parser)
    if subcommands is None:
        yield from parser._actions
        return
    for command in subcommands.choices.values():
        yield from _all_actions(command)


def _argument_name(action: argparse.Action) -> str:
    if action.option_strings:
        return "/".join(action.option_strings)
    return action.metavar if isinstance(action.metavar, str) else action.dest


# --- asking ------------------------------------------------------------------------------------------


class InvalidAnswerError(ValueError):
    """Why an answer cannot be used; the question is asked again."""


class Prompter:
    """Asks a person for one value at a time, again until the answer can be used."""

    def __init__(self, stream: TextIO | None = None):
        self._stream = stream

    def ask(self, prompt: Prompt, action: argparse.Action, namespace: argparse.Namespace) -> Any:
        """The value, as the parser would have made it; None when nothing could be read."""
        default = prompt.default_for(namespace)
        question = question_text(prompt, action, default)
        while True:
            answer = read_answer(
                question, echo=prompt.kind != SECRET, paths=prompt.kind in PATH_KINDS
            )
            if answer is None:
                return None
            try:
                return answer_value(prompt, action, answer, default)
            except InvalidAnswerError as reason:
                stream = self._stream or sys.stderr
                stream.write(f"  {reason}\n")
                stream.flush()


def question_text(prompt: Prompt, action: argparse.Action, default: str | None) -> str:
    """`Label [default]: `; a choice lists its values: `Label [a/b] (default): `."""
    if action.choices is not None:
        choices = "/".join(str(choice) for choice in action.choices)
        if multiple(action):
            choices += ", comma-separated"
        return f"{prompt.label} [{choices}]" + (f" ({default})" if default else "") + ": "
    return f"{prompt.label}" + (f" [{default}]" if default else "") + ": "


def answer_value(prompt: Prompt, action: argparse.Action, answer: str, default: str | None) -> Any:
    """The answer as the parser would have made it from the command line.

    Raises:
        InvalidAnswerError: It is empty with no default, names no such file or directory, is not one of
            the choices, or the argument's type refuses it.
    """
    text = answer if prompt.kind == SECRET else answer.strip()
    if not text:
        if not default:
            raise InvalidAnswerError("a value is needed")
        text = default
    if multiple(action):
        parts = [part for part in text.replace(",", " ").split() if part]
        return [_converted(prompt, action, part) for part in parts]
    return _converted(prompt, action, text)


def _converted(prompt: Prompt, action: argparse.Action, text: str) -> Any:
    if prompt.kind in PATH_KINDS:
        text = os.path.expanduser(text)
        path = Path(text)
        if prompt.kind == FILE and not path.is_file():
            raise InvalidAnswerError(
                f"{text} is not a file" if path.exists() else f"no file {text}"
            )
        if prompt.kind == DIRECTORY and not path.is_dir():
            raise InvalidAnswerError(
                f"{text} is not a directory" if path.exists() else f"no directory {text}"
            )
        if prompt.kind == PATH and not path.exists():
            raise InvalidAnswerError(f"nothing at {text}")
    try:
        value = action.type(text) if callable(action.type) else text
    except (argparse.ArgumentTypeError, TypeError, ValueError) as error:
        raise InvalidAnswerError(str(error) or f"invalid value {text!r}") from None
    if action.choices is not None and value not in action.choices:
        raise InvalidAnswerError(
            "choose one of: " + ", ".join(str(choice) for choice in action.choices)
        )
    return value


# --- defaults -----------------------------------------------------------------------------------------


def plugin_source_here(namespace: argparse.Namespace) -> str | None:
    """`.` when the current directory is a plugin source."""
    return "." if Path(PLUGIN_MANIFEST).is_file() else None


def only_package_here(namespace: argparse.Namespace) -> str | None:
    """The one `.esplugin` file in the current directory, if there is exactly one."""
    found = sorted(Path().glob(f"*{PACKAGE_SUFFIX}"))
    return found[0].name if len(found) == 1 else None


def package_file_for(source_dest: str) -> Callable[[argparse.Namespace], str | None]:
    """`<id>-<version>.esplugin`, from the manifest of the source the command was given."""

    def default(namespace: argparse.Namespace) -> str | None:
        source = getattr(namespace, source_dest, None)
        if source is None:
            return None
        try:
            manifest = json.loads((Path(source) / PLUGIN_MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        identifier = manifest.get("id") if isinstance(manifest, dict) else None
        version = manifest.get("version") if isinstance(manifest, dict) else None
        if not isinstance(identifier, str) or not isinstance(version, str):
            return None
        name = f"{identifier}-{version}{PACKAGE_SUFFIX}"
        return name if Path(name).name == name else None

    return default


# --- the terminal ---------------------------------------------------------------------------------------


def read_answer(question: str, *, echo: bool, paths: bool = False) -> str | None:
    """One line a person types: echoed from standard input, or hidden from the controlling
    terminal. None when there is no terminal to read from.

    Raises:
        PromptCancelled: Ctrl-D (end of input).
        KeyboardInterrupt: Ctrl-C.
    """
    if not echo:
        if os.name == "nt":
            return _read_windows_console(question, echo=False)
        return _read_posix_terminal(question, echo=False)
    return _read_line(question, paths=paths)


def open_terminal() -> TextIO | None:
    """The terminal, to write to, for a person's eyes only; None when there is none."""
    path = "CONOUT$" if os.name == "nt" else "/dev/tty"
    try:
        return open(path, "w", encoding="utf-8")  # the caller closes it
    except OSError:
        return None


def _read_line(question: str, *, paths: bool) -> str:
    if _standard_streams_are_terminals():
        # input() edits the line with readline only when standard input and output are
        # terminals. Standard output is pointed at standard error first, so the question goes
        # there and readline, set up inside, sees a terminal on both sides. With any of the three
        # streams redirected (`> result.txt`), the plain read below is used instead.
        with descriptor_redirected(), _path_completion(paths):
            try:
                return input(question)[:MAX_ANSWER_LENGTH]
            except EOFError:
                sys.stderr.write("\n")
                raise PromptCancelled from None
            except KeyboardInterrupt:
                sys.stderr.write("\n")
                raise
    sys.stderr.write(question)
    sys.stderr.flush()
    line = sys.stdin.readline(MAX_ANSWER_LENGTH + 1)
    if not line:
        sys.stderr.write("\n")
        raise PromptCancelled
    return line.rstrip("\r\n")


def _standard_streams_are_terminals() -> bool:
    """Whether standard input, output and error are all terminals, on descriptors 0, 1 and 2."""
    try:
        return (
            sys.stdin.fileno() == 0
            and sys.stdout.fileno() == 1
            and sys.stderr.fileno() == 2
            and all(os.isatty(descriptor) for descriptor in (0, 1, 2))
        )
    except (AttributeError, ValueError, OSError, io.UnsupportedOperation):
        return False


@contextlib.contextmanager
def _path_completion(enabled: bool) -> Iterator[None]:
    """Tab completes file paths while the block reads a line."""
    try:
        import readline
    except ImportError:
        enabled = False
    if not enabled:
        yield
        return
    previous_completer = readline.get_completer()
    previous_delimiters = readline.get_completer_delims()
    readline.set_completer(complete_path)
    readline.set_completer_delims(" \t\n;")
    libedit = getattr(readline, "backend", None) == "editline" or "libedit" in (
        readline.__doc__ or ""
    )
    readline.parse_and_bind("bind ^I rl_complete" if libedit else "tab: complete")
    try:
        yield
    finally:
        readline.set_completer(previous_completer)
        readline.set_completer_delims(previous_delimiters)


def complete_path(text: str, state: int) -> str | None:
    """readline's completer: the paths that start with `text`, a directory with its `/`, and `~`
    kept as typed."""
    expanded = os.path.expanduser(text)
    home = expanded[: len(expanded) - len(text) + 1] if text.startswith("~") else ""
    matches = []
    for match in sorted(glob.glob(glob.escape(expanded) + "*")):
        shown = match + os.sep if os.path.isdir(match) else match
        if home and shown.startswith(home):
            shown = "~" + shown[len(home) :]
        matches.append(shown)
    return matches[state] if state < len(matches) else None


def _read_posix_terminal(question: str, *, echo: bool, device: str = "/dev/tty") -> str | None:
    """Read one line from the terminal, echo off unless `echo`; None when there is no terminal."""
    import termios

    try:
        descriptor = os.open(device, os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return None
    # A terminal cannot seek, so it is opened unbuffered and wrapped for text, as `getpass` does;
    # `open(descriptor, "r+")` would need a seekable file.
    terminal = io.FileIO(descriptor, "r+")
    with io.TextIOWrapper(
        terminal, encoding="utf-8", errors="replace", line_buffering=True
    ) as stream:
        stream.write(question)
        stream.flush()
        previous = None
        if not echo:
            try:
                previous = termios.tcgetattr(descriptor)
                hidden = list(previous)
                hidden[3] &= ~termios.ECHO
                termios.tcsetattr(descriptor, termios.TCSAFLUSH, hidden)
            except termios.error:
                return None
        try:
            line = stream.readline(MAX_ANSWER_LENGTH + 1)
        except KeyboardInterrupt:
            stream.write("\n")
            raise
        finally:
            if previous is not None:
                termios.tcsetattr(descriptor, termios.TCSAFLUSH, previous)
        if not echo or not line:
            stream.write("\n")
            stream.flush()
    if not line:
        raise PromptCancelled
    return line.rstrip("\r\n")


def _read_windows_console(question: str, *, echo: bool) -> str | None:
    """Read one line from the console's keyboard, echo off unless `echo`."""
    import msvcrt

    stream = open_terminal()
    if stream is None:
        return None
    with stream:
        stream.write(question)
        stream.flush()
        characters: list[str] = []
        while len(characters) <= MAX_ANSWER_LENGTH:
            character = msvcrt.getwche() if echo else msvcrt.getwch()  # type: ignore[attr-defined]
            if character in "\r\n":
                break
            if character == "\x03":
                raise KeyboardInterrupt
            if character == "\x1a":
                raise PromptCancelled
            if character == "\b":
                if characters:
                    characters.pop()
                continue
            characters.append(character)
        stream.write("\n")
    return "".join(characters)
