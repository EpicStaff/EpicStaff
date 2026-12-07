"""What a person reads: text from a package never drives the terminal, and a market's timestamps
are read into short local times."""

import io
from datetime import datetime, timedelta, timezone

import pytest

from epicstaff_plugin.cli.human import problem_lines, style_for
from epicstaff_plugin.cli.market_service.columns import moment_text
from epicstaff_plugin.problems import Problem

ESCAPE = "\x1b"


def test_control_characters_from_a_package_never_reach_the_terminal():
    hostile = f"{ESCAPE}]52;c;cGF5bG9hZA==\x07{ESCAPE}[2J"
    problems = [Problem(f"package.spa/{hostile}.js", f"is bad{ESCAPE}[31m\rnow"), Problem(f"manifest.{hostile}", hostile)]

    lines = problem_lines(f"weather{hostile}", problems, style_for(io.StringIO(), {}))

    for line in lines:
        assert not any(ord(character) < 0x20 or ord(character) == 0x7F for character in line), repr(line)


NOW = datetime(2026, 12, 7, 18, 30, tzinfo=timezone(timedelta(hours=2)))


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("2026-12-07T12:02:00Z", "today 14:02"),
        ("2026-12-03T16:40:00.123456+00:00", "Dec 3 18:40"),
        ("2025-11-18T08:00:00Z", "Nov 18 2025"),
        ("2026-12-07T12:02:00", "2026-12-07T12:02:00"),
        (f"soon{ESCAPE}[2J", "soon [2J"),
        (None, "-"),
    ],
    ids=["today", "this year", "another year", "no time zone", "not a time", "missing"],
)
def test_a_market_timestamp_is_shown_short_and_local(value, shown):
    assert moment_text(value, NOW) == shown
