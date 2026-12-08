"""What a long command reports while it works: one event source, two renderers.

With `--json` (or `EPICSTAFF_PLUGIN_OUTPUT=json`) every event is one JSON object on its own line
of standard error, `{"event": "<name>", ...fields}`, while standard output still carries only the
final document. Without it an event is shown to a person by the text its kind gives, or not at
all when the command already shows it another way (the live upload bar, `dev`'s start text).

An event's name and fields are stable as error codes are: new events and new fields may be added,
none is renamed or removed. A line on standard error that is not such an object comes from another
program (`pip`, uvicorn, the plugin's backend) and is not part of the contract.
"""

import json
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TextIO

from epicstaff_plugin.cli.human import shown

UPLOAD_PROGRESS_SECONDS = 0.5
"""At most this often an `upload_progress` event, apart from the first and the last."""


@dataclass(frozen=True)
class EventKind:
    name: str
    fields: tuple[str, ...]
    commands: tuple[str, ...]
    meaning: str
    human: Callable[[Mapping[str, Any]], str | None] | None = None
    """The line a person reads for it on standard error; None: nothing."""


def _phase_text(fields: Mapping[str, Any]) -> str | None:
    if fields.get("phase") != "download_wheels":
        return None
    return (
        f"downloading wheels for {shown(fields.get('platform'))} "
        f"({fields.get('requirements')} pinned)"
    )


def _phase_finished_text(fields: Mapping[str, Any]) -> str | None:
    if fields.get("phase") != "download_wheels":
        return None
    return f"downloaded {fields.get('wheels')} wheels for {shown(fields.get('platform'))}"


def _pending_text(fields: Mapping[str, Any]) -> str:
    return f"pending action {shown(fields.get('id'))}: {shown(fields.get('status'))}"


EVENT_KINDS: tuple[EventKind, ...] = (
    EventKind(
        "note",
        ("message",),
        ("*",),
        "a line a person reads without --json: what the command did or will do next",
    ),
    EventKind(
        "phase_started",
        ("phase", "platform", "requirements"),
        ("pack",),
        "a step began: check_source, download_wheels (per platform: platform, requirements), "
        "write_package, read_back",
        _phase_text,
    ),
    EventKind(
        "phase_finished",
        ("phase", "platform", "wheels", "files"),
        ("pack",),
        "a step ended: download_wheels gives platform and wheels, write_package files",
        _phase_finished_text,
    ),
    EventKind(
        "upload_started",
        ("file", "size"),
        ("market dev upload",),
        "the package starts streaming; size in bytes",
    ),
    EventKind(
        "upload_progress",
        ("sent", "total"),
        ("market dev upload",),
        f"bytes sent so far, at most every {UPLOAD_PROGRESS_SECONDS} seconds and once at the end",
    ),
    EventKind(
        "uploaded",
        ("release_id", "state", "status_url"),
        ("market dev upload",),
        "the market accepted the upload as a build",
    ),
    EventKind(
        "build_state",
        ("release_id", "state", "failure_code"),
        ("market dev upload",),
        "--wait: the build's state changed (verifying, checking, ready, in_review, failed, ...)",
        lambda fields: f"state: {shown(fields.get('state'))}",
    ),
    EventKind(
        "wait_stopped",
        ("reason",),
        ("market dev upload",),
        "--wait ended before a decision (exit 3): the time ran out, or the market stopped "
        "answering",
    ),
    EventKind(
        "build_verdict",
        ("release_id", "state"),
        ("market dev upload",),
        "--wait: the build reached a state the developer or a person decides from",
    ),
    EventKind(
        "pending_action_created",
        ("id", "summary", "expires_at"),
        ("market *",),
        "a token's request became a pending action for its owner to approve",
    ),
    EventKind(
        "pending_action_status",
        ("id", "status"),
        ("market *",),
        "--wait: the pending action's status changed",
        _pending_text,
    ),
    EventKind(
        "backend_starting",
        ("id", "version", "installed_version", "backend_url", "plugin_url"),
        ("dev",),
        "the checks passed and uvicorn is starting",
    ),
    EventKind(
        "warning",
        ("code", "message"),
        ("dev",),
        "what needs a look while the backend runs; the same entries are data.warnings at the end",
    ),
    EventKind(
        "backend_ready",
        ("backend_url", "plugin_url"),
        ("dev",),
        "the backend's port accepts connections",
    ),
)
KINDS = {kind.name: kind for kind in EVENT_KINDS}


Listener = Callable[[dict[str, Any]], None]
"""Takes each event as the object a JSON line would hold: `{"event": "<name>", ...fields}`."""


class Events:
    """Where a command's events go: JSON lines on standard error with `--json`, else the text a
    person reads for those that have one. With a `listener` (a command run in this process, by
    the terminal UI) each event is handed to it instead, as the object the JSON line would hold."""

    def __init__(
        self, *, json_mode: bool, stream: TextIO | None = None, listener: Listener | None = None
    ):
        self.json_mode = json_mode
        self._stream = stream
        self._listener = listener
        self._lock = threading.Lock()

    def emit(self, name: str, **fields: Any) -> None:
        kind = KINDS.get(name)
        if kind is None:
            raise AssertionError(f"an event this tool does not describe: {name}")
        if self._listener is not None:
            self._listener({"event": name, **fields})
            return
        stream = self._stream or sys.stderr
        if self.json_mode:
            line = json.dumps({"event": name, **fields}, ensure_ascii=True, separators=(",", ":"))
        else:
            text = kind.human(fields) if kind.human is not None else None
            if text is None:
                return
            line = text
        with self._lock:
            stream.write(line + "\n")
            stream.flush()
