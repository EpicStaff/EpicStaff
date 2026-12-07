"""The live display of `market dev upload` on an interactive terminal: a byte bar while the
package streams up, then, with `--wait`, one timeline line of the build's steps.

    ⬆ Uploading  ███████░░░░░░░░  12.4 / 38.1 MB  33%  2.1 MB/s  ~12s
    ✓ Uploaded  38.1 MB in 18s
    ✓ Uploaded ─── ✓ Verifying ─── ⠹ Checking 2m 10s ─── ○ Ready

It is shown only on standard error when that is a terminal, without `--json` or `--no-input`,
and `TERM` is not `dumb`; otherwise the command prints its plain lines. With `--json` the same
sources (the bytes read for the request, each state the market answers with) become events
instead: `upload_progress` (`UploadEvents`) and `build_state` (`status_display`).
`NO_COLOR` turns the colours off, and a terminal that is not UTF-8 gets ASCII symbols. The line
is redrawn in place from a background thread, about ten times a second, with the cursor hidden;
the cursor is shown again however the display ends.
"""

import codecs
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import TracebackType
from typing import BinaryIO, Protocol, Self, TextIO

from epicstaff_plugin.cli.events import UPLOAD_PROGRESS_SECONDS

FRAME_SECONDS = 0.1
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"
CLEAR_LINE = "\r\x1b[K"
GREEN = "32"
RED = "31"
CYAN = "36"
DIM = "2"
DEFAULT_WIDTH = 80
MIN_BAR_WIDTH = 10
MAX_BAR_WIDTH = 40
SPEED_AFTER_SECONDS = 0.5

Segment = tuple[str, str | None]
"""A piece of a line and its colour (an SGR code), or None for none."""


@dataclass(frozen=True)
class Symbols:
    upload: str
    done: str
    failed: str
    pending: str
    stopped: str
    link: str
    bar_full: str
    bar_empty: str
    separator: str
    spinner: tuple[str, ...]


UNICODE_SYMBOLS = Symbols(
    upload="⬆",
    done="✓",
    failed="✗",
    pending="○",
    stopped="…",
    link="───",
    bar_full="█",
    bar_empty="░",
    separator=" · ",
    spinner=tuple("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"),
)
ASCII_SYMBOLS = Symbols(
    upload="^",
    done="+",
    failed="x",
    pending="o",
    stopped="...",
    link="---",
    bar_full="#",
    bar_empty="-",
    separator="; ",
    spinner=tuple("|/-\\"),
)


@dataclass(frozen=True)
class LiveTerminal:
    """Where the live line goes, and what that terminal can show."""

    stream: TextIO
    color: bool
    symbols: Symbols
    width: Callable[[], int] = field(default=lambda: DEFAULT_WIDTH)

    def paint(self, segments: list[Segment]) -> str:
        """The segments as one line, cut to the terminal's width so a redraw never wraps."""
        room = max(self.width() - 1, 1)
        cut: list[Segment] = []
        for text, colour in segments:
            if room <= 0:
                break
            cut.append((text[:room], colour))
            room -= len(cut[-1][0])
        return colored(cut, color=self.color)


def colored(segments: list[Segment], *, color: bool) -> str:
    return "".join(
        f"\x1b[{colour}m{text}\x1b[0m" if colour and color and text else text
        for text, colour in segments
    )


def symbols_for(stream: TextIO) -> Symbols:
    """Unicode symbols when `stream` writes UTF-8, ASCII ones otherwise."""
    return UNICODE_SYMBOLS if _is_utf8(getattr(stream, "encoding", None)) else ASCII_SYMBOLS


def live_terminal(
    stream: TextIO, *, machine_output: bool, environment: Mapping[str, str] | None = None
) -> LiveTerminal | None:
    """The live terminal behind `stream`, or None when the plain lines must be printed."""
    environment = os.environ if environment is None else environment
    if machine_output or environment.get("TERM") == "dumb":
        return None
    try:
        if not stream.isatty():
            return None
    except (AttributeError, ValueError):
        return None
    return LiveTerminal(
        stream=stream,
        color=not environment.get("NO_COLOR"),
        symbols=symbols_for(stream),
        width=lambda: _width_of(stream),
    )


def _is_utf8(encoding: str | None) -> bool:
    if not encoding:
        return False
    try:
        return codecs.lookup(encoding).name == "utf-8"
    except LookupError:
        return False


def _width_of(stream: TextIO) -> int:
    try:
        return os.get_terminal_size(stream.fileno()).columns or DEFAULT_WIDTH
    except (AttributeError, OSError, ValueError):
        return DEFAULT_WIDTH


# --- text -----------------------------------------------------------------------------------------


def duration(seconds: float) -> str:
    whole = max(int(seconds), 0)
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m {whole % 60}s"
    return f"{whole // 3600}h {whole % 3600 // 60}m"


def _unit(size: float) -> tuple[str, float]:
    if size >= 1_000_000:
        return "MB", 1_000_000
    if size >= 1_000:
        return "KB", 1_000
    return "B", 1


def _amount(size: float, scale: float) -> str:
    return f"{size:.0f}" if scale == 1 else f"{size / scale:.1f}"


def size_text(size: float) -> str:
    unit, scale = _unit(size)
    return f"{_amount(size, scale)} {unit}"


# --- the upload's bar -----------------------------------------------------------------------------


def upload_frame(
    symbols: Symbols, sent: int, total: int, seconds: float, width: int
) -> list[Segment]:
    unit, scale = _unit(total)
    percent = sent * 100 // total if total else 100
    tail = f"  {_amount(sent, scale)} / {_amount(total, scale)} {unit}  {percent}%"
    if seconds >= SPEED_AFTER_SECONDS and sent > 0:
        speed = sent / seconds
        tail += f"  {size_text(speed)}/s"
        if sent < total:
            tail += f"  ~{duration((total - sent) / speed)}"
    segments: list[Segment] = [(symbols.upload, CYAN), (" Uploading", None)]
    room = width - 1 - len(symbols.upload) - len(" Uploading") - 2 - len(tail)
    bar = min(room, MAX_BAR_WIDTH)
    if bar >= MIN_BAR_WIDTH:
        filled = min(sent * bar // total, bar) if total else bar
        segments += [
            ("  ", None),
            (symbols.bar_full * filled, CYAN),
            (symbols.bar_empty * (bar - filled), DIM),
        ]
    segments.append((tail, None))
    return segments


def uploaded_frame(symbols: Symbols, total: int, seconds: float) -> list[Segment]:
    return [(symbols.done, GREEN), (f" Uploaded  {size_text(total)} in {duration(seconds)}", None)]


# --- the build's timeline -------------------------------------------------------------------------


STEPS = ("Uploaded", "Verifying", "Checking", "Ready")
VERIFYING, CHECKING, ALL_DONE = 1, 2, len(STEPS)
_STEP_OF_STATE = {"verifying": VERIFYING, "checking": CHECKING, "ready": ALL_DONE}
_AFTER_READY = {"in_review": "In review", "approved": "Approved", "published": "Published"}


@dataclass(frozen=True)
class Timeline:
    current: int
    """The step in progress, or `ALL_DONE` when every step is done."""
    failed: bool = False
    """The current step failed (at `ALL_DONE`: the build was refused after it was ready)."""
    ending: str | None = None
    """What ends the line: the failure, a state after ready, or a state this tool does not know."""


CHECK_FAILED = "check_failed"
"""The failure code of a build whose checks found blocking findings; any other failed in
verifying (it did not build)."""


def timeline_after(state: str, previous: Timeline, failure_code: str | None = None) -> Timeline:
    """Where the market's `state` puts the timeline. A `failed` build failed at checking when its
    failure is `check_failed`, at verifying with another failure, and at the step it was last
    seen in when the market names none; a state this tool does not know keeps the step and is
    shown as it is."""
    if state in _STEP_OF_STATE:
        return Timeline(_STEP_OF_STATE[state])
    if state in _AFTER_READY:
        return Timeline(ALL_DONE, ending=_AFTER_READY[state])
    if state == "failed":
        if failure_code == CHECK_FAILED:
            step = CHECKING
        elif failure_code:
            step = VERIFYING
        else:
            step = previous.current if previous.current in (VERIFYING, CHECKING) else VERIFYING
        return Timeline(step, failed=True, ending="Check failed" if step == CHECKING else "Failed")
    if state == "rejected":
        return Timeline(ALL_DONE, failed=True, ending="Rejected")
    return Timeline(previous.current, ending=state or None)


def timeline_frame(
    symbols: Symbols, timeline: Timeline, *, tick: int | None, step_seconds: float
) -> list[Segment]:
    """The timeline line; `tick` animates the current step's spinner, None draws the last frame
    of a wait that ended before the step did."""
    segments: list[Segment] = []
    for index, name in enumerate(STEPS):
        if index:
            segments.append((f" {symbols.link} ", DIM))
        if index < timeline.current:
            segments += [(symbols.done, GREEN), (f" {name}", None)]
        elif index > timeline.current:
            segments += [(symbols.pending, DIM), (f" {name}", DIM)]
        elif timeline.failed:
            segments += [(symbols.failed, RED), (f" {name}", None)]
        else:
            mark = symbols.stopped if tick is None else symbols.spinner[tick % len(symbols.spinner)]
            segments += [(mark, None if tick is None else CYAN)]
            segments.append((f" {name} {duration(step_seconds)}", None))
    if timeline.ending:
        if not timeline.failed:
            segments.append((f"  {timeline.ending}", None))
        elif timeline.current == ALL_DONE:
            segments.append((f"  {symbols.failed} {timeline.ending}", RED))
        else:
            segments.append((f"  {timeline.ending}", RED))
    return segments


# --- drawing --------------------------------------------------------------------------------------


class LiveLine:
    """One line redrawn in place from a background thread, cursor hidden while it lives.

    On leaving it the line is replaced by its final frame (when one is set and no exception is
    leaving), or cleared, and the cursor is always shown again.
    """

    def __init__(self, terminal: LiveTerminal, frame: Callable[[int], list[Segment]]):
        self._terminal = terminal
        self._frame = frame
        self._final: Callable[[], list[Segment]] | None = None
        self._tick = 0
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._animate, daemon=True)

    def __enter__(self) -> Self:
        self._write(HIDE_CURSOR)
        try:
            self.draw()
            self._thread.start()
        except BaseException:
            self._write(SHOW_CURSOR)
            raise
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            self._stopped.set()
            if self._thread.is_alive():
                self._thread.join()
            with self._lock:
                last = CLEAR_LINE
                if self._final is not None and exception_type is None:
                    last += self._terminal.paint(self._final()) + "\n"
                self._write(last)
        finally:
            self._write(SHOW_CURSOR)

    def finish_with(self, final: Callable[[], list[Segment]]) -> None:
        """The frame left on the screen when the display ends without an exception."""
        self._final = final

    def draw(self) -> None:
        with self._lock:
            self._tick += 1
            self._write(CLEAR_LINE + self._terminal.paint(self._frame(self._tick)))

    def print_above(self, message: str) -> None:
        """A line printed above the live one, which is drawn again below it."""
        with self._lock:
            self._write(f"{CLEAR_LINE}{message}\n{self._terminal.paint(self._frame(self._tick))}")

    def _animate(self) -> None:
        while not self._stopped.wait(FRAME_SECONDS):
            self.draw()

    def _write(self, text: str) -> None:
        stream = self._terminal.stream
        stream.write(text)
        stream.flush()


class CountingReader:
    """A binary file that reports how far it has been read, and passes everything else through:
    the bytes read, its length (`fileno`, `seek`, `tell`) and so the request's length."""

    def __init__(self, file: BinaryIO, read_up_to: Callable[[int], None]):
        self._file = file
        self._read_up_to = read_up_to

    def read(self, size: int = -1) -> bytes:
        chunk = self._file.read(size)
        self._read_up_to(self._file.tell())
        return chunk

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        return self._file.seek(offset, whence)

    def tell(self) -> int:
        return self._file.tell()

    def fileno(self) -> int:
        return self._file.fileno()


class UploadProgress:
    """The byte bar of one upload; `reader` wraps the file that is sent."""

    def __init__(
        self, terminal: LiveTerminal, total: int, clock: Callable[[], float] = time.monotonic
    ):
        self._terminal = terminal
        self._total = total
        self._clock = clock
        self._sent = 0
        self._started = clock()
        self._line = LiveLine(terminal, self._frame)

    def reader(self, file: BinaryIO) -> CountingReader:
        return CountingReader(file, self._read_up_to)

    def __enter__(self) -> Self:
        self._started = self._clock()
        self._line.finish_with(
            lambda: uploaded_frame(
                self._terminal.symbols, self._total, self._clock() - self._started
            )
        )
        self._line.__enter__()
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._line.__exit__(exception_type, exception, traceback)

    def _read_up_to(self, position: int) -> None:
        self._sent = position

    def _frame(self, tick: int) -> list[Segment]:
        return upload_frame(
            self._terminal.symbols,
            min(self._sent, self._total),
            self._total,
            self._clock() - self._started,
            self._terminal.width(),
        )


class UploadEvents:
    """The upload's progress as `upload_progress` events: the first read, then at most every
    `UPLOAD_PROGRESS_SECONDS`, and the last byte."""

    def __init__(
        self,
        emit: Callable[..., None],
        total: int,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._emit = emit
        self._total = total
        self._clock = clock
        self._last: float | None = None
        self._sent = -1

    def reader(self, file: BinaryIO) -> CountingReader:
        return CountingReader(file, self._read_up_to)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        pass

    def _read_up_to(self, position: int) -> None:
        sent = min(position, self._total)
        now = self._clock()
        if sent == self._sent:
            return
        if (
            sent < self._total
            and self._last is not None
            and now - self._last < UPLOAD_PROGRESS_SECONDS
        ):
            return
        self._last = now
        self._sent = sent
        self._emit("upload_progress", sent=sent, total=self._total)


class StatusDisplay(Protocol):
    def changed(self, state: str, failure_code: str | None = None) -> None: ...

    def note(self, message: str) -> None: ...

    def stopped(self) -> None:
        """The wait ended before the build's step did."""


class _EventStatus:
    """Each change as a `build_state` event: a `state: <state>` line for a person, a JSON line
    with `--json`."""

    def __init__(self, release_id: str, emit: Callable[..., None], note: Callable[[str], None]):
        self._release_id = release_id
        self._emit = emit
        self._note = note

    def changed(self, state: str, failure_code: str | None = None) -> None:
        self._emit(
            "build_state", release_id=self._release_id, state=state, failure_code=failure_code
        )

    def note(self, message: str) -> None:
        self._note(message)

    def stopped(self) -> None:
        pass


class _LiveStatus:
    def __init__(self, terminal: LiveTerminal, state: str, clock: Callable[[], float]):
        self._terminal = terminal
        self._clock = clock
        self._timeline = timeline_after(state, Timeline(VERIFYING))
        self._step_started = clock()
        self._ended_early = False
        self.line = LiveLine(terminal, self._frame)
        self.line.finish_with(lambda: self._frame(None))

    def changed(self, state: str, failure_code: str | None = None) -> None:
        timeline = timeline_after(state, self._timeline, failure_code)
        if timeline.current != self._timeline.current:
            self._step_started = self._clock()
        self._timeline = timeline

    def note(self, message: str) -> None:
        self.line.print_above(message)

    def stopped(self) -> None:
        self._ended_early = True

    def _frame(self, tick: int | None) -> list[Segment]:
        return timeline_frame(
            self._terminal.symbols,
            self._timeline,
            tick=None if self._ended_early else tick,
            step_seconds=self._clock() - self._step_started,
        )


@contextmanager
def status_display(
    terminal: LiveTerminal | None,
    state: str,
    note: Callable[[str], None],
    clock: Callable[[], float] = time.monotonic,
    *,
    release_id: str = "",
    emit: Callable[..., None] | None = None,
) -> Iterator[StatusDisplay]:
    """How `--wait` shows the build's state: the live timeline, or a `build_state` event at each
    change when `terminal` is None (`state: <state>` for a person)."""
    if terminal is None:
        if emit is None:
            raise AssertionError("a display without a terminal reports through events")
        yield _EventStatus(release_id, emit, note)
        return
    live = _LiveStatus(terminal, state, clock)
    with live.line:
        yield live
