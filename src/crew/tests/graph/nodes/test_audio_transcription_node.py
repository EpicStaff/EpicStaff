"""The code the audio transcription node sends to the sandbox, run in-process.

The sandbox may have no route to Hugging Face, so the code must transcribe with the
model the worker image carries and never resolve one by name. The stand-in
faster-whisper below loads the way the real one does: a directory is read as a model,
anything else is looked up on Hugging Face, which it refuses like a blocked network.
It also refuses a load without ``local_files_only=True``, the node's second guard
against a Hugging Face lookup, which the real library does not check for a directory.
"""

import os
import sys
import types

import pytest

from services.graph.events import StopEvent
from services.graph.nodes import audio_transcription_node
from services.graph.nodes.audio_transcription_node import AudioTranscriptionNode

NODE_FAILED_FACT = 'Audio to text node "transcribe" failed.'


class OfflineWhisperModel:
    def __init__(self, model_size_or_path, device="auto", compute_type="default", **kwargs):
        if not os.path.isdir(model_size_or_path):
            raise ConnectionError(
                f"Hugging Face is unreachable: cannot download {model_size_or_path!r}"
            )
        if kwargs.get("local_files_only") is not True:
            raise ConnectionError("Hugging Face is unreachable: local_files_only was not set")

    def transcribe(self, audio, **kwargs):
        def word(start, end, text):
            return types.SimpleNamespace(start=start, end=end, word=text)

        segments = [
            types.SimpleNamespace(words=[word(0.0, 0.5, " Hello"), word(0.6, 1.0, " world")]),
            # A pause longer than the node's silence threshold starts the next speaker.
            types.SimpleNamespace(words=[word(3.0, 3.4, " Bye")]),
        ]
        return iter(segments), types.SimpleNamespace(language="en")


class FakeAudioSegment:
    @classmethod
    def from_file(cls, path):
        return cls()

    def export(self, path, format):
        with open(path, "wb") as wav_file:
            wav_file.write(b"RIFF")


@pytest.fixture
def sandbox_libraries(monkeypatch):
    storage_module = types.ModuleType("epicstaff_storage")
    storage_module.StoragePermissionError = type("StoragePermissionError", (Exception,), {})
    storage_module.storage = types.SimpleNamespace(read_bytes=lambda path: b"ID3 audio")
    pydub_module = types.ModuleType("pydub")
    pydub_module.AudioSegment = FakeAudioSegment
    whisper_module = types.ModuleType("faster_whisper")
    whisper_module.WhisperModel = OfflineWhisperModel
    for name, module in (
        ("epicstaff_storage", storage_module),
        ("pydub", pydub_module),
        ("faster_whisper", whisper_module),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    yield


def _run_node_code(**inputs):
    node = AudioTranscriptionNode(
        session_id=1,
        node_name="transcribe",
        stop_event=StopEvent(),
        input_map={name: f"variables.{name}" for name in inputs},
        output_variable_path="variables.out",
        python_code_executor_service=None,
    )
    namespace: dict = {}
    exec(node.python_code_data.code, namespace)  # noqa: S102
    return namespace[node.python_code_data.entrypoint](**inputs)


def test_transcribes_with_the_model_baked_into_the_image(
    sandbox_libraries, monkeypatch, tmp_path
):
    monkeypatch.setattr(audio_transcription_node, "WHISPER_MODEL_DIR", str(tmp_path))

    result = _run_node_code(audio="sessions/1/call.mp3")

    assert [
        (segment["speaker"], segment["start"], segment["end"], segment["text"])
        for segment in result["audio"]
    ] == [
        ("SPEAKER_00", 0.0, 1.0, "Hello world"),
        ("SPEAKER_01", 3.0, 3.4, "Bye"),
    ]


def test_a_missing_model_states_that_the_node_failed_and_names_the_cause_in_the_debug_text(
    sandbox_libraries, monkeypatch, tmp_path
):
    missing_dir = str(tmp_path / "absent")
    monkeypatch.setattr(audio_transcription_node, "WHISPER_MODEL_DIR", missing_dir)

    result = _run_node_code(audio="sessions/1/call.mp3")

    assert result["node.failure"] == NODE_FAILED_FACT
    assert (
        f"The Whisper model is missing from {missing_dir}: rebuild the sandbox worker image."
        in result["node.debug"]
    )
