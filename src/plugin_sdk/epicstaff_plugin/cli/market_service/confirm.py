"""Asking a person at the terminal: passwords, codes and confirmations.

A password or a two-factor code is read only from the controlling terminal (`/dev/tty`, or the
console on Windows), never from an option, an environment variable or standard input. That keeps
a human-only command from being scripted by accident: an agent that runs the command has no
terminal, so the command exits 6 and the agent hands it to the person. The market enforces the
same rule on its side; this is not what makes it hold.

What must not land in an agent's transcript (a new two-factor secret, recovery codes) is written
to the terminal too, never to standard output.

Nothing is asked where nothing may be (`prompts.prompting_allowed`: `--no-input`, `--json`, `CI`,
standard input that is not a terminal): a command that would ask exits 6 at once, so an agent never
waits for a prompt. The questions are read with the same primitives as every other prompt
(`prompts.read_answer`); Ctrl-C or Ctrl-D at one stops the command (`interrupted`).

The terminal UI (`epicstaff_plugin.tui`) runs these commands in its own process, on the terminal
it draws on, and hands them a `Person`: the questions are then asked in its masked fields and the
text for the person's eyes is shown in its window. Only code in this process can hand one over;
no option, variable or input stream can.
"""

import shlex
import sys
from collections.abc import Sequence
from typing import Any, Protocol

from epicstaff_plugin.cli import prompts
from epicstaff_plugin.cli.market_service.render import HUMAN_CONFIRMATION_REQUIRED
from epicstaff_plugin.cli.output import EXIT_HUMAN_REQUIRED, CommandError

_HIDDEN_FLAGS = frozenset({"--json", "--no-input"})
_TOKEN_FLAGS = frozenset({"--wait"})
_VALUED_TOKEN_FLAGS = frozenset({"--profile", "--wait-timeout"})


PASSWORD_PROMPT = "Password: "
CODE_PROMPT = "Code from your authenticator app: "
"""The questions for a password and a two-factor code, word for word: the terminal UI's sign-in
answers them by these."""


class Person(Protocol):
    """The person at the terminal UI, which runs a command in its own process."""

    def answer(self, prompt: str, *, secret: bool) -> str | None:
        """What the person typed; None when they cancelled. `secret`: typed into a masked
        field, never shown or kept."""

    def show(self, text: str) -> None:
        """Show text for the person's eyes only (a new two-factor secret, recovery codes) and
        return once they have read it."""


class Terminal:
    """The person at this machine's terminal, if there is one and asking is allowed."""

    def __init__(
        self, *, allowed: bool, argv: Sequence[str] | None = None, person: Person | None = None
    ):
        self._allowed = allowed or person is not None
        self._person = person
        self._argv = list(sys.argv[1:] if argv is None else argv)

    @property
    def allowed(self) -> bool:
        """Whether a person may be asked at all (`prompts.prompting_allowed`, or the terminal
        UI's person)."""
        return self._allowed

    def command_line(self, *, for_another_credential: bool = False) -> str:
        """The command a person runs to do this themselves: this one, without `--json` and
        `--no-input`. `for_another_credential`: also without `--profile`, `--wait` and
        `--wait-timeout`, for a person to run with their own sign-in what a token may not do."""
        dropped = _HIDDEN_FLAGS | (_TOKEN_FLAGS if for_another_credential else frozenset())
        valued = _VALUED_TOKEN_FLAGS if for_another_credential else frozenset()
        arguments: list[str] = []
        skip_value = False
        for argument in self._argv:
            if skip_value:
                skip_value = False
                continue
            name = argument.split("=", 1)[0]
            if name in valued:
                skip_value = "=" not in argument
                continue
            if argument not in dropped:
                arguments.append(argument)
        return shlex.join(["epicstaff-plugin", *arguments])

    def needed(self, why: str) -> CommandError:
        """Exit 6: a person must run this command at a terminal."""
        return CommandError(
            f"{why}: a person must run this command at a terminal",
            code=HUMAN_CONFIRMATION_REQUIRED,
            exit_code=EXIT_HUMAN_REQUIRED,
            details={"command": self.command_line()},
        )

    def require(self, why: str) -> None:
        """Exit 6 now, before anything is sent, when nobody can be asked."""
        if not self._allowed:
            raise self.needed(why)
        if self._person is not None:
            return
        stream = prompts.open_terminal()
        if stream is None:
            raise self.needed(why)
        stream.close()

    def secret(self, prompt: str, *, why: str) -> str:
        """Read a line without echoing it."""
        return self._read(prompt, echo=False, why=why)

    def text(self, prompt: str, *, why: str) -> str:
        """Read a line, echoed."""
        return self._read(prompt, echo=True, why=why)

    def new_password(self, *, why: str) -> str:
        first = self.secret("New password: ", why=why)
        if first != self.secret("New password again: ", why=why):
            raise CommandError(
                "the two passwords differ; nothing was changed", code="usage", exit_code=2
            )
        return first

    def confirmation(self, *, code_required: bool, why: str) -> dict[str, Any]:
        """The `confirm` object the market asks for: the password, and a two-factor code.

        `code_required`: a decision from the CLI needs two-factor on and a code. Otherwise an
        empty code is left out, for an account without two-factor sign-in.
        """
        password = self.secret(PASSWORD_PROMPT, why=why)
        if code_required:
            code = self.secret(CODE_PROMPT, why=why)
        else:
            code = self.secret(
                "Code from your authenticator app (empty if two-factor sign-in is off): ",
                why=why,
            )
        confirm: dict[str, Any] = {"password": password}
        if code.strip():
            confirm["code"] = code.strip()
        return confirm

    def show(self, text: str, *, why: str) -> None:
        """Write text for the person's eyes only: to the terminal, never to standard output."""
        if not self._allowed:
            raise self.needed(why)
        if self._person is not None:
            self._person.show(text)
            return
        stream = prompts.open_terminal()
        if stream is None:
            raise self.needed(why)
        with stream:
            stream.write(text if text.endswith("\n") else text + "\n")
            stream.flush()

    def line(self, prompt: str) -> str | None:
        """Read a line, echoed; None when nobody can be asked."""
        if not self._allowed:
            return None
        if self._person is not None:
            return self._answer(prompt, echo=True)
        return prompts.read_answer(prompt, echo=True)

    def _read(self, prompt: str, *, echo: bool, why: str) -> str:
        if not self._allowed:
            raise self.needed(why)
        if self._person is not None:
            return self._answer(prompt, echo=echo)
        answer = prompts.read_answer(prompt, echo=echo)
        if answer is None:
            raise self.needed(why)
        return answer

    def _answer(self, prompt: str, *, echo: bool) -> str:
        """The terminal UI's person's answer; cancelling stops the command, as Ctrl-D does."""
        assert self._person is not None
        answer = self._person.answer(prompt, secret=not echo)
        if answer is None:
            raise prompts.PromptCancelled
        return answer[: prompts.MAX_ANSWER_LENGTH]
