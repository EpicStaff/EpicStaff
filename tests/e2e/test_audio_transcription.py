"""Audio to Text node: a short speech clip in storage comes out as a transcript. Opt-in, marker `audio`.

Start -> Audio Transcription -> End. The node (src/crew/services/graph/nodes/audio_transcription_node.py)
runs faster-whisper "small" on the CPU inside the sandbox, in the `audio_transcription` system
venv (built from the sandbox image's wheelhouse), loading the model baked into the sandbox
worker image. Its output is `{input name: [segment, ...]}`, each segment `{speaker, start, end,
text}`.

Skipped unless the run asked for it: `run_e2e.py --with-audio` (also part of `--full`) sets
E2E_WITH_AUDIO=1, and selecting the marker (`-- -m audio`) works too. No extra service is
started; the opt-in only keeps a slow test out of the default run.

The clip, tests/e2e/data/speech-hello-world.wav (3.8 s, 16 kHz mono), says "Hello world. The
weather is sunny today." The transcript is compared case- and punctuation-insensitively.

Where the time goes is measured, not guessed. The flow runs twice back to back and each run
records (timings.json, the log, and the `test_report_where_the_time_goes` output with `-s`):

1. `..._to_node_start_seconds`: session created -> the node's `start` message (the crew's own
   work before the node: session data, storage credentials, graph build);
2. `..._node_seconds`: the node's `start` -> `finish` message (sandbox queue, venv, loading the
   model, transcribing);
3. `..._total_seconds`: the whole run as the client sees it.

The second run shows whether the first paid a one-off cost (a venv still to build, files
cached). The model is loaded on every run, so both runs pay that. Both timestamps come from the
stack's own clock (session `created_at`, message `created_at`), so a skewed host clock cannot
distort them. Budgets are generous (30 minutes for the first run) because a CPU-bound sandbox
on a small machine can be slow; the module's runs happen in fixtures, which the per-test
timeout does not bound.
"""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow, run_flow_and_wait, runtime_name_of, wait_for_graph_end
from helpers.node_flows import (
    file_node,
    flow_files,
    messages_of_type,
    node_flow_save_payload,
    parse_timestamp,
    storage_file_id,
    upload_storage_file,
)
from helpers.polling import session_diagnostics
from helpers.timings import Timings

pytestmark = pytest.mark.audio

logger = logging.getLogger("e2e.audio")

CLIP_PATH = Path(__file__).resolve().parent / "data" / "speech-hello-world.wav"
NODE_NAME = "e2e_audio"
INPUT_NAME = "clip"
FIRST_RUN_TIMEOUT_SECONDS = 1800
SECOND_RUN_TIMEOUT_SECONDS = 900
MESSAGES_TIMEOUT_SECONDS = 60
EXPECTED_PHRASES = ("hello world", "sunny")


@dataclass(frozen=True)
class AudioRun:
    """One finished run of the audio flow and how its time split up."""

    session_id: int
    status: str
    session: dict
    total_seconds: float
    to_node_start_seconds: float
    node_seconds: float

    @property
    def segments(self) -> list[dict]:
        return self.session["status_data"]["variables"]["result"][INPUT_NAME]

    @property
    def transcript(self) -> str:
        return " ".join(segment["text"] for segment in self.segments)


def normalize(text: str) -> str:
    """Lower case, punctuation removed, whitespace collapsed."""
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


@pytest.fixture(scope="module", autouse=True)
def audio_requested(request: pytest.FixtureRequest) -> None:
    marker_expression = request.config.getoption("markexpr") or ""
    selected_by_marker = "audio" in marker_expression and "not audio" not in marker_expression
    if os.environ.get("E2E_WITH_AUDIO") != "1" and not selected_by_marker:
        pytest.skip("audio transcription is opt-in: run with `run_e2e.py --with-audio` or `-m audio`")


@pytest.fixture(scope="module")
def audio_path(user_client: ApiClient) -> str:
    stored = upload_storage_file(
        user_client, f"e2e-audio-{unique_suffix()}", CLIP_PATH.name, CLIP_PATH.read_bytes()
    )
    return stored["path"]


@pytest.fixture(scope="module")
def audio_flow(user_client: ApiClient, audio_path: str) -> CreatedFlow:
    """The clip is a Flow files row with View (all an Audio node needs), picked by the node."""
    clip_id = storage_file_id(user_client, audio_path)
    return create_flow(
        user_client,
        f"e2e-audio-{unique_suffix()}",
        node_flow_save_payload(
            "audio_transcription_node_list",
            file_node(NODE_NAME, {INPUT_NAME: "variables.clip"}, file_picks=[clip_id]),
            storage_file_permissions=flow_files([clip_id], ["list", "read"]),
        ),
    )


def run_audio_flow(
    client: ApiClient, flow: CreatedFlow, audio_path: str, timeout: float
) -> AudioRun:
    run = run_flow_and_wait(client, flow.graph_id, {INPUT_NAME: audio_path}, timeout)
    assert run.status == "end", session_diagnostics(client, run.session_id)
    session = client.get(f"/api/sessions/{run.session_id}/").json()
    messages = wait_for_graph_end(client, run.session_id, MESSAGES_TIMEOUT_SECONDS)
    node_name = runtime_name_of(flow, "audio_transcription_node_list")
    [start] = messages_of_type(messages, "start", node_name)
    [finish] = messages_of_type(messages, "finish", node_name)
    session_created = parse_timestamp(session["created_at"])
    node_started = parse_timestamp(start["created_at"])
    node_finished = parse_timestamp(finish["created_at"])
    return AudioRun(
        session_id=run.session_id,
        status=run.status,
        session=session,
        total_seconds=run.run_seconds,
        to_node_start_seconds=(node_started - session_created).total_seconds(),
        node_seconds=(node_finished - node_started).total_seconds(),
    )


@pytest.fixture(scope="module")
def first_run(
    user_client: ApiClient, audio_flow: CreatedFlow, audio_path: str, timings: Timings
) -> AudioRun:
    run = run_audio_flow(user_client, audio_flow, audio_path, FIRST_RUN_TIMEOUT_SECONDS)
    record_timings(timings, "audio_first_run", run)
    return run


@pytest.fixture(scope="module")
def second_run(
    user_client: ApiClient,
    audio_flow: CreatedFlow,
    audio_path: str,
    first_run: AudioRun,
    timings: Timings,
) -> AudioRun:
    """The same flow right after the first: what a run costs once any one-off cost is paid."""
    run = run_audio_flow(user_client, audio_flow, audio_path, SECOND_RUN_TIMEOUT_SECONDS)
    record_timings(timings, "audio_second_run", run)
    return run


def record_timings(timings: Timings, prefix: str, run: AudioRun) -> None:
    timings.record(f"{prefix}_to_node_start_seconds", run.to_node_start_seconds)
    timings.record(f"{prefix}_node_seconds", run.node_seconds)
    timings.record(f"{prefix}_total_seconds", run.total_seconds)


def test_first_run_transcribes_the_clip(first_run: AudioRun) -> None:
    transcript = normalize(first_run.transcript)
    for phrase in EXPECTED_PHRASES:
        assert phrase in transcript, f"{phrase!r} not in {transcript!r}"


def test_segments_have_the_documented_shape(first_run: AudioRun) -> None:
    assert first_run.segments, "no speech was found in the clip"
    for segment in first_run.segments:
        assert set(segment) >= {"speaker", "start", "end", "text"}
        assert re.fullmatch(r"SPEAKER_\d\d", segment["speaker"])
        assert 0 <= segment["start"] <= segment["end"]
    assert first_run.segments[0]["speaker"] == "SPEAKER_00"


def test_second_run_gives_the_same_transcript(first_run: AudioRun, second_run: AudioRun) -> None:
    assert normalize(second_run.transcript) == normalize(first_run.transcript)


def test_report_where_the_time_goes(first_run: AudioRun, second_run: AudioRun) -> None:
    lines = [
        f"{label}: crew before the node {run.to_node_start_seconds:.1f}s, "
        f"node {run.node_seconds:.1f}s, whole run {run.total_seconds:.1f}s"
        for label, run in (("first run ", first_run), ("second run", second_run))
    ]
    lines.append(
        f"first run's one-off cost (node time, first - second): "
        f"{first_run.node_seconds - second_run.node_seconds:.1f}s"
    )
    for line in lines:
        print(line)
        logger.info(line)
    assert first_run.node_seconds > 0 and second_run.node_seconds > 0
