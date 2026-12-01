"""Exit codes and output shared by every command."""

import sys
from collections.abc import Iterable

from epicstaff_plugin.problems import Problem

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_USAGE = 2
# `--wait` only (`market dev upload`, a pending action): the wait ended before a decision.
EXIT_OUTCOME_UNKNOWN = 3
# The market service commands (`market login|logout|whoami|account|dev|admin`) only:
# nothing is kept for the market, or it answered 401 (`market login` again).
EXIT_SIGN_IN = 4
# The credential may not do this: a scope, the role, a personal sign-in, two-factor.
EXIT_NOT_PERMITTED = 5
# A person must confirm this at a terminal, or approve the pending action it would make.
EXIT_HUMAN_REQUIRED = 6
# The market could not be reached, failed (5xx), or asked to slow down (429).
EXIT_TRY_LATER = 7


class UsageError(Exception):
    """The command was called wrongly: a missing file, an existing output, a bad key."""


def print_problems(problems: Iterable[Problem]) -> None:
    for problem in problems:
        print(f"{problem.loc}: {problem.message}")


def print_error(message: str) -> None:
    print(f"epicstaff-plugin: error: {message}", file=sys.stderr)
