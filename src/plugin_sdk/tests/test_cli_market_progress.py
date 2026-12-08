"""The live display and the verdict of `epicstaff-plugin market dev upload`: when the terminal gets
the live line and in which style, how the market's states map onto the build's timeline, the
frames drawn, that the cursor always comes back, that counting the upload leaves its bytes as
they were, and the verdict a decided build ends with."""

import io

import httpx
import pytest

from epicstaff_plugin.cli.market_service import progress
from epicstaff_plugin.cli.market_service.progress import (
    ASCII_SYMBOLS,
    SHOW_CURSOR,
    UNICODE_SYMBOLS,
    CountingReader,
    LiveLine,
    LiveTerminal,
    Timeline,
    live_terminal,
    timeline_after,
    timeline_frame,
    upload_frame,
)
from epicstaff_plugin.cli.market_service.verdict import verdict_lines
from fake_market import ORIGIN, multipart_parts

RELEASE_ID = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"

BUILD_PAGE = f"{ORIGIN}/plugins/weather/builds/{RELEASE_ID}"


class _Stream(io.StringIO):
    def __init__(self, *, tty=True, encoding="utf-8"):
        super().__init__()
        self._tty = tty
        self._encoding = encoding

    def isatty(self):
        return self._tty

    @property
    def encoding(self):
        return self._encoding


def _text(segments):
    return "".join(text for text, _ in segments)


# --- when the live line is shown, and how ------------------------------------------------------------


@pytest.mark.parametrize(
    ("tty", "machine_output", "environment", "encoding", "expected"),
    [
        (True, False, {"TERM": "xterm-256color"}, "utf-8", (True, UNICODE_SYMBOLS)),
        (True, False, {"TERM": "xterm", "NO_COLOR": "1"}, "UTF-8", (False, UNICODE_SYMBOLS)),
        (True, False, {"TERM": "xterm"}, "ascii", (True, ASCII_SYMBOLS)),
        (True, False, {"TERM": "dumb"}, "utf-8", None),
        (True, True, {"TERM": "xterm"}, "utf-8", None),
        (False, False, {"TERM": "xterm"}, "utf-8", None),
    ],
    ids=["terminal", "NO_COLOR", "not UTF-8", "TERM=dumb", "--json or --no-input", "a pipe"],
)
def test_the_live_line_is_shown_only_on_an_interactive_terminal(tty, machine_output, environment, encoding, expected):
    terminal = live_terminal(_Stream(tty=tty, encoding=encoding), machine_output=machine_output, environment=environment)

    assert (None if terminal is None else (terminal.color, terminal.symbols)) == expected


def test_no_color_leaves_out_every_escape_and_a_line_is_cut_to_the_terminal_s_width():
    segments = [("✓", progress.GREEN), (" Uploaded  38.1 MB in 18s", None)]

    coloured = LiveTerminal(stream=_Stream(), color=True, symbols=UNICODE_SYMBOLS, width=lambda: 80)
    plain = LiveTerminal(stream=_Stream(), color=False, symbols=UNICODE_SYMBOLS, width=lambda: 12)

    assert coloured.paint(segments) == "\x1b[32m✓\x1b[0m Uploaded  38.1 MB in 18s"
    assert plain.paint(segments) == "✓ Uploaded "


# --- the build's timeline -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "previous", "failure_code", "expected"),
    [
        ("verifying", 1, None, Timeline(1)),
        ("checking", 1, None, Timeline(2)),
        ("ready", 2, None, Timeline(4)),
        ("in_review", 2, None, Timeline(4, ending="In review")),
        ("published", 2, None, Timeline(4, ending="Published")),
        ("failed", 1, "check_failed", Timeline(2, failed=True, ending="Check failed")),
        ("failed", 2, "upload_signature_invalid", Timeline(1, failed=True, ending="Failed")),
        ("failed", 2, None, Timeline(2, failed=True, ending="Check failed")),
        ("rejected", 4, None, Timeline(4, failed=True, ending="Rejected")),
        ("withdrawn", 2, None, Timeline(2, ending="withdrawn")),
    ],
    ids=[
        "verifying",
        "checking",
        "ready",
        "in review",
        "published",
        "checks failed",
        "verification failed",
        "failed without a code",
        "rejected",
        "a state this tool does not know",
    ],
)
def test_the_market_s_state_puts_the_timeline_on_its_step(state, previous, failure_code, expected):
    assert timeline_after(state, Timeline(previous), failure_code) == expected


@pytest.mark.parametrize(
    ("symbols", "timeline", "tick", "expected"),
    [
        (UNICODE_SYMBOLS, Timeline(2), 2, "✓ Uploaded ─── ✓ Verifying ─── ⠹ Checking 2m 10s ─── ○ Ready"),
        (UNICODE_SYMBOLS, Timeline(2, failed=True, ending="Check failed"), 2, "✓ Uploaded ─── ✓ Verifying ─── ✗ Checking ─── ○ Ready  Check failed"),
        (UNICODE_SYMBOLS, Timeline(4, failed=True, ending="Rejected"), 2, "✓ Uploaded ─── ✓ Verifying ─── ✓ Checking ─── ✓ Ready  ✗ Rejected"),
        (UNICODE_SYMBOLS, Timeline(2), None, "✓ Uploaded ─── ✓ Verifying ─── … Checking 2m 10s ─── ○ Ready"),
        (ASCII_SYMBOLS, Timeline(2), 2, "+ Uploaded --- + Verifying --- - Checking 2m 10s --- o Ready"),
    ],
    ids=["checking", "check failed", "rejected", "the wait ended before the step", "ASCII"],
)
def test_the_timeline_frame(symbols, timeline, tick, expected):
    assert _text(timeline_frame(symbols, timeline, tick=tick, step_seconds=130)) == expected


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (80, "⬆ Uploading  " + "█" * 9 + "░" * 20 + "  12.4 / 38.1 MB  32%  2.1 MB/s  ~12s"),
        (50, "⬆ Uploading  12.4 / 38.1 MB  32%  2.1 MB/s  ~12s"),
    ],
    ids=["with its bar", "too narrow for a bar"],
)
def test_the_upload_frame(width, expected):
    assert _text(upload_frame(UNICODE_SYMBOLS, 12_400_000, 38_100_000, 5.9, width)) == expected


# --- drawing ---------------------------------------------------------------------------------------------


def test_the_cursor_is_shown_again_and_the_line_cleared_when_the_display_ends_with_an_exception():
    stream = _Stream()
    line = LiveLine(LiveTerminal(stream=stream, color=False, symbols=UNICODE_SYMBOLS), lambda tick: [("busy", None)])
    line.finish_with(lambda: [("done", None)])

    with pytest.raises(KeyboardInterrupt), line:
        raise KeyboardInterrupt

    written = stream.getvalue()
    assert written.startswith(progress.HIDE_CURSOR)
    assert written.endswith(progress.CLEAR_LINE + SHOW_CURSOR)
    assert "done" not in written


def test_counting_the_upload_reports_every_byte_and_sends_the_same_body(tmp_path):
    package = tmp_path / "weather.esplugin"
    package.write_bytes(bytes(range(256)) * 1000)
    positions = []

    def body(file):
        request = httpx.Request("POST", ORIGIN, files=[("package", ("weather.esplugin", file, "application/octet-stream"))])
        return request.headers["content-length"], multipart_parts(request)

    with package.open("rb") as plain_file, package.open("rb") as counted_file:
        expected = body(plain_file)
        assert body(CountingReader(counted_file, positions.append)) == expected

    assert expected[1]["package"][2] == package.read_bytes()
    assert positions[-1] == 256_000


# --- the verdict -----------------------------------------------------------------------------------------


def _kinds(**counts):
    return [
        {"kind": kind, "result": "passed", "blocking": blocking, "advisory": advisory, "excepted": 0, "omitted": 0}
        for kind, (blocking, advisory) in counts.items()
    ]


ALL_REPORT_ONLY = [
    {"kind": kind, "mode": "report_only"}
    for kind in ("secrets", "static_analysis", "vulnerable_dependencies", "licences", "hidden_code", "lockfiles")
]


@pytest.mark.parametrize(
    ("status", "release", "expected"),
    [
        (
            # The version a build makes is its version without the +build part.
            {"state": "ready", "version": "2.1.0+linux", "review": {"reasons": ["first_release", "code_running_access", "uploaded_package"]}},
            {"checks": {"policy_version": 2, "reduced": ALL_REPORT_ONLY, "kinds": _kinds(static_analysis=(0, 412), hidden_code=(0, 165), secrets=(0, 6))}},
            [
                "✓ Ready for a version · checks passed under check policy v2",
                "  Checks reduced: all 6 steps report only",
                "  Findings: 0 blocking · 583 reported  (static analysis 412 · hidden code 165 · secrets 6)",
                "  A person reviews it: first release · code-running access · uploaded package",
                f"  Next: epicstaff-plugin market dev versions create weather 2.1.0 --build {RELEASE_ID}",
                f"  Details: {BUILD_PAGE}?tab=checks",
            ],
        ),
        (
            {"state": "in_review"},
            {"checks": {"policy_version": 1, "reduced": [{"kind": "licences", "mode": "off"}], "kinds": _kinds(licences=(0, 0))}},
            [
                "✓ In review · checks passed under check policy v1",
                "  Checks reduced: licences off",
                "  Findings: 0 blocking · 0 reported",
                f"  Details: {BUILD_PAGE}?tab=checks",
            ],
        ),
        (
            {"state": "ready"},
            {"checks": {"policy_version": 1, "reduced": [], "kinds": _kinds(lockfiles=(0, 2))}},
            [
                "✓ Ready for a version · checks passed under check policy v1",
                "  Findings: 0 blocking · 2 reported  (lockfiles 2)",
                f"  Next: epicstaff-plugin market dev versions create weather <version> --build {RELEASE_ID}",
                f"  Details: {BUILD_PAGE}?tab=checks",
            ],
        ),
        (
            {"state": "failed", "failure": {"code": "check_failed", "message": "the checks found 68 blocking findings"}},
            {"checks": {"policy_version": 1, "reduced": [], "kinds": _kinds(hidden_code=(8, 3), static_analysis=(60, 0))}},
            [
                "✗ Check failed · 68 blocking findings",
                "  Blocking: static analysis 60 · hidden code 8",
                f"  Fix and upload a new build. Details: {BUILD_PAGE}?tab=checks",
            ],
        ),
        (
            {"state": "failed", "failure": {"code": "check_failed", "message": "x"}, "checks": {"verdict": "fail", "counts": {"secrets": 1, "lockfiles": 0}}},
            None,
            [
                "✗ Check failed · 1 blocking finding",
                "  Blocking: secrets 1",
                f"  Fix and upload a new build. Details: {BUILD_PAGE}?tab=checks",
            ],
        ),
        (
            {"state": "failed", "failure": {"code": "upload_signature_invalid", "message": "No longer verifies."}},
            None,
            ["✗ Failed · No longer verifies.", f"  Fix and upload a new build. Details: {BUILD_PAGE}?tab=log"],
        ),
        ({"state": "checking"}, None, []),
    ],
    ids=["ready, reduced", "in review, one step off", "ready, not reduced", "check failed", "check failed without the detail", "failed", "not decided"],
)
def test_the_verdict(status, release, expected):
    status = {"release_id": RELEASE_ID, "plugin_id": "weather", **status}

    assert [_text(line) for line in verdict_lines(status, release, ORIGIN, UNICODE_SYMBOLS)] == expected
