"""Tests for the async output_schema validation in app.output.validation_worker.

output_schema is written by an org member and validated against model output on
the single event loop that serves every organization's runs. Validation must
not freeze that loop (a catastrophic-backtracking ``pattern``), must be bounded
by a timeout, and must never fetch a remote ``$ref``.
"""

from __future__ import annotations

import asyncio
import copy
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from app.exceptions import AgentServiceError, InvalidOutputSchemaError
from app.output import validation_child
from app.output.validation_worker import validate_output

TIMEOUT_S = 5

# ``^(a+)+$`` backtracks exponentially on a run of "a" that does not match:
# 40 characters take far longer than any timeout used here.
CATASTROPHIC_SCHEMA = {
    "type": "object",
    "properties": {"code": {"type": "string", "pattern": "^(a+)+$"}},
}
CATASTROPHIC_OUTPUT = {"code": "a" * 40 + "!"}


# ---------------------------------------------------------------------------
# Timeout without blocking the event loop
# ---------------------------------------------------------------------------


@pytest.fixture
def started_children(monkeypatch):
    """Records each child process validation starts; the real processes still run."""
    children: list[asyncio.subprocess.Process] = []
    real_create_subprocess_exec = asyncio.create_subprocess_exec

    async def recording_create_subprocess_exec(*args, **kwargs):
        child = await real_create_subprocess_exec(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording_create_subprocess_exec)
    return children


async def test_catastrophic_pattern_times_out_while_the_event_loop_keeps_running(started_children):
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    ticker_task = asyncio.create_task(ticker())
    started = time.monotonic()
    try:
        with pytest.raises(InvalidOutputSchemaError):
            await validate_output(CATASTROPHIC_OUTPUT, CATASTROPHIC_SCHEMA, timeout_s=0.5)
        elapsed = time.monotonic() - started
    finally:
        ticker_task.cancel()

    assert elapsed < 2
    # 0.5 s of a free loop gives about 10 ticks; a blocked loop gives 0 or 1.
    assert ticks >= 5
    # The overrunning child is killed, not left backtracking in the background.
    assert len(started_children) == 1
    assert started_children[0].returncode is not None


async def test_cancelled_validation_kills_its_child(started_children):
    """A run cancelled mid-validation must not leave its child backtracking."""
    validation = asyncio.create_task(
        validate_output(CATASTROPHIC_OUTPUT, CATASTROPHIC_SCHEMA, timeout_s=60)
    )
    deadline = time.monotonic() + 30
    while not started_children and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    # Give the child time to start and get into the pattern.
    await asyncio.sleep(1)

    validation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await validation

    assert len(started_children) == 1
    assert started_children[0].returncode is not None


async def test_child_that_does_not_report_ready_is_a_service_error_and_is_killed(
    started_children, monkeypatch
):
    """A child whose first line is not the ready handshake (e.g. it crashed on import)
    is the agent's fault, not the schema's, and is not left running."""
    record_child = asyncio.create_subprocess_exec

    async def start_a_child_that_says_something_else(*args, **kwargs):
        return await record_child(
            sys.executable,
            "-c",
            "import time; print('not ready', flush=True); time.sleep(60)",
            **kwargs,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_a_child_that_says_something_else)

    with pytest.raises(AgentServiceError, match="did not report ready") as raised:
        await validate_output({"x": 1}, {"type": "object"}, timeout_s=TIMEOUT_S)

    assert not isinstance(raised.value, InvalidOutputSchemaError)
    assert len(started_children) == 1
    assert started_children[0].returncode is not None


async def test_child_that_crashes_on_startup_is_a_service_error_with_its_stderr(
    started_children, monkeypatch, tmp_path
):
    """A child that dies before the handshake (e.g. a broken import) must surface as
    "did not report ready" with the child's stderr, even when the child has already
    exited and its transport is closed by the time the worker reacts."""
    crashing_child = tmp_path / "crashing_child.py"
    crashing_child.write_text("import sys\nsys.stderr.write('boom')\nsys.exit(1)\n")
    monkeypatch.setattr(validation_child, "__file__", str(crashing_child))

    # Let the loop run after the child's EOF so its exit is processed and the
    # transport closed before the worker handles the missing handshake.
    real_readline = asyncio.StreamReader.readline

    async def readline_then_yield(self):
        line = await real_readline(self)
        await asyncio.sleep(0.5)
        return line

    monkeypatch.setattr(asyncio.StreamReader, "readline", readline_then_yield)

    with pytest.raises(AgentServiceError, match="did not report ready") as raised:
        await validate_output({"x": 1}, {"type": "object"}, timeout_s=TIMEOUT_S)

    assert not isinstance(raised.value, InvalidOutputSchemaError)
    assert "boom" in str(raised.value)
    assert len(started_children) == 1
    assert started_children[0].returncode is not None


# Far more than asyncio buffers from a pipe before it pauses reading it (~128 KiB).
_FLOODED_STDERR_BYTES = 1_000_000


async def test_child_that_floods_stderr_without_reporting_ready_is_killed_without_hanging(
    started_children, monkeypatch, tmp_path
):
    """A child that fills its stderr pipe and never sends the handshake must still end in
    "did not report ready": the worker kills it and returns, instead of waiting forever
    on a pipe the event loop has stopped reading."""
    flooding_child = tmp_path / "flooding_child.py"
    flooding_child.write_text(
        "import sys, threading, time\n"
        f"threading.Thread(target=lambda: (sys.stderr.write('x' * {_FLOODED_STDERR_BYTES}), "
        "sys.stderr.flush()), daemon=True).start()\n"
        # Let the stderr pipe fill before the worker reacts to the missing handshake.
        "time.sleep(1)\n"
        "print('not ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(validation_child, "__file__", str(flooding_child))

    # Bounded, so a worker that hangs on the pipe fails this test instead of hanging CI.
    with pytest.raises(AgentServiceError, match="did not report ready") as raised:
        await asyncio.wait_for(
            validate_output({"x": 1}, {"type": "object"}, timeout_s=TIMEOUT_S), timeout=20
        )

    assert not isinstance(raised.value, InvalidOutputSchemaError)
    assert len(started_children) == 1
    assert started_children[0].returncode is not None


# ---------------------------------------------------------------------------
# Schemas and output nested past the stack limit
# ---------------------------------------------------------------------------


def _nested_all_of(depth: int) -> dict:
    schema: dict = {"type": "integer"}
    for _ in range(depth):
        schema = {"allOf": [schema]}
    return schema


@pytest.mark.parametrize(
    ("obj", "schema"),
    [
        (1, {"$defs": {"x": {"$ref": "#/$defs/x"}}, "$ref": "#/$defs/x"}),
        (5, {"anyOf": [{"type": "null"}, {"$ref": "#"}]}),
        (1, _nested_all_of(600)),
    ],
    ids=["ref-to-itself", "any-of-ref-to-root", "600-level-all-of"],
)
async def test_schema_nested_past_the_stack_limit_is_unusable(obj, schema):
    """A looping $ref or a very deep schema is the schema's fault: the run fails on it
    instead of retrying the model, and the user is told why."""
    with pytest.raises(InvalidOutputSchemaError) as raised:
        await validate_output(obj, schema, timeout_s=TIMEOUT_S)

    assert str(raised.value) == validation_child.NESTED_TOO_DEEPLY


TREE_SCHEMA = {
    "$defs": {
        "node": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "children": {"type": "array", "items": {"$ref": "#/$defs/node"}},
            },
            "required": ["name"],
        }
    },
    "$ref": "#/$defs/node",
}


async def test_recursive_tree_schema_accepts_output_of_ordinary_depth():
    """A recursive schema that terminates is legitimate and must not be mistaken for a loop."""
    tree: dict = {"name": "leaf"}
    for level in range(20):
        tree = {"name": f"level-{level}", "children": [tree]}

    outcome = await validate_output(tree, TREE_SCHEMA, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.parsed, outcome.error) == (True, tree, None)


# ---------------------------------------------------------------------------
# $ref resolution: local only, never a network fetch
# ---------------------------------------------------------------------------


@pytest.fixture
def schema_server():
    """A local HTTP server that serves a schema and records every request.

    Validation runs in a child process, where a monkeypatched ``urlopen`` would
    not apply; a real server observes a fetch from any process.
    """
    requested_paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server naming)
            requested_paths.append(self.path)
            body = b'{"type": "string"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requested_paths
    finally:
        server.shutdown()
        server.server_close()


async def test_remote_ref_is_refused_without_being_fetched(schema_server):
    base_url, requested_paths = schema_server
    schema = {
        "type": "object",
        "properties": {"name": {"$ref": f"{base_url}/name.json"}},
    }

    with pytest.raises(InvalidOutputSchemaError):
        await validate_output({"name": "Ada"}, schema, timeout_s=TIMEOUT_S)

    assert requested_paths == []


LOCAL_REF_SCHEMA = {
    "type": "object",
    "$defs": {"count": {"type": "integer", "minimum": 0}},
    "properties": {"count": {"$ref": "#/$defs/count"}},
    "required": ["count"],
}


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        ({"count": 3}, (True, {"count": 3}, None)),
        ({"count": -1}, (False, None, "-1 is less than the minimum of 0")),
    ],
    ids=["valid", "mismatch"],
)
async def test_local_defs_ref_is_resolved(obj, expected):
    outcome = await validate_output(obj, LOCAL_REF_SCHEMA, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.parsed, outcome.error) == expected


# ---------------------------------------------------------------------------
# Validation results
# ---------------------------------------------------------------------------


async def test_valid_data_is_returned_as_parsed():
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]}

    outcome = await validate_output({"x": 42}, schema, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.parsed, outcome.error, outcome.repaired) == (True, {"x": 42}, None, False)


async def test_meta_invalid_schema_raises_invalid_output_schema_error():
    """A schema failing jsonschema's meta-validation is a broken schema, not a bad answer."""
    schema = {"type": "object", "properties": "garbage"}

    with pytest.raises(InvalidOutputSchemaError):
        await validate_output({"x": 1}, schema, timeout_s=TIMEOUT_S)


@pytest.mark.parametrize(
    ("obj", "expected_error"),
    [
        ({"x": "a", "y": 1}, "1 is not of type 'string'"),
        ({}, "'x' is a required property"),
        ({"x": 1, "y": 2}, "2 is not of type 'string'"),
    ],
    ids=["two-errors", "missing-required", "y-wrong"],
)
async def test_invalid_data_reports_the_jsonschema_best_match_message(obj, expected_error):
    """The error is the single best-match message the corrective prompt quotes to the model."""
    schema = {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "string"}}, "required": ["x"]}

    outcome = await validate_output(obj, schema, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.parsed, outcome.error) == (False, None, expected_error)


# ---------------------------------------------------------------------------
# JSON-encoded objects and arrays
# ---------------------------------------------------------------------------

METADATA_SCHEMA = {
    "type": "object",
    "properties": {
        "metadata": {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]},
        "tags": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "object"}},
        "optional": {"type": ["object", "null"]},
        "note": {"type": ["object", "string"]},
    },
    "required": ["metadata"],
}


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        ({"metadata": '{"a": 1}'}, {"metadata": {"a": 1}}),
        ({"metadata": {"a": 1}, "tags": '["x", "y"]'}, {"metadata": {"a": 1}, "tags": ["x", "y"]}),
        ({"metadata": {"a": 1}, "rows": ['{"b": 2}']}, {"metadata": {"a": 1}, "rows": [{"b": 2}]}),
        ({"metadata": {"a": 1}, "optional": '{"c": 3}'}, {"metadata": {"a": 1}, "optional": {"c": 3}}),
        (
            {"metadata": '{"a": 1}', "note": '{"d": 4}', "unknown": "[5]"},
            {"metadata": {"a": 1}, "note": '{"d": 4}', "unknown": "[5]"},
        ),
    ],
    ids=["nested-object", "array", "object-in-array", "nullable-object", "string-allowed-or-unknown-kept"],
)
async def test_json_encoded_containers_are_decoded(obj, expected):
    original = copy.deepcopy(obj)

    outcome = await validate_output(obj, METADATA_SCHEMA, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.repaired, outcome.parsed) == (True, True, expected)
    assert obj == original


@pytest.mark.parametrize(
    ("metadata", "expected_error"),
    [
        ("{not json", "'{not json' is not of type 'object'"),
        ("[1]", "'[1]' is not of type 'object'"),
        ('{"a": "one"}', '\'{"a": "one"}\' is not of type \'object\''),
    ],
    ids=["invalid-json", "wrong-container", "decoded-still-invalid"],
)
async def test_original_error_is_reported_when_decoding_does_not_help(metadata, expected_error):
    outcome = await validate_output({"metadata": metadata}, METADATA_SCHEMA, timeout_s=TIMEOUT_S)

    assert (outcome.ok, outcome.repaired, outcome.parsed, outcome.error) == (False, False, None, expected_error)
