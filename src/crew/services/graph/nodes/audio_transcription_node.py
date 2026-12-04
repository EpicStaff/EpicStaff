from services.graph.nodes.python_node import PythonNode
from src.shared.models import PythonCodeData
from src.shared.models.storage_scope import StorageCredentials

# The Whisper model the sandbox worker image carries (src/sandbox_new/Dockerfile.worker
# downloads it at a fixed revision when the image is built). The node loads it from here
# and never by name: a name makes faster-whisper fetch the model from Hugging Face on
# every run, which fails when the sandbox blocks the network, and fetches whatever
# revision the model repository holds at that moment.
WHISPER_MODEL_DIR = "/usr/share/epicstaff/models/faster-whisper-small"


class AudioTranscriptionNode(PythonNode):
    TYPE = "AUDIO_TRANSCRIPTION"

    def __init__(
        self,
        session_id,
        node_name,
        input_map,
        stop_event,
        output_variable_path,
        python_code_executor_service,
        storage_allowed_paths: list[str] | None = None,
        storage_org_prefix: str | None = None,
        org_id: int | None = None,
        storage_credentials: StorageCredentials | None = None,
    ):
        if not input_map:
            raise ValueError("AudioTranscriptionNode input cannot be empty.")

        arg_names = input_map.keys()
        code_data = PythonCodeData(
            system_venv="audio_transcription",
            code=self._get_code(arg_names),
            entrypoint="main",
            use_storage=True,
            storage_allowed_paths=storage_allowed_paths,
            storage_org_prefix=storage_org_prefix,
            session_id=session_id,
            org_id=org_id,
        )

        super().__init__(
            session_id=session_id,
            node_name=node_name,
            stop_event=stop_event,
            input_map=input_map,
            output_variable_path=output_variable_path,
            python_code_executor_service=python_code_executor_service,
            python_code_data=code_data,
            storage_credentials=storage_credentials,
        )

    def _get_code(self, arg_names: list[str]):
        return f"""

import os
import tempfile
from epicstaff_storage import storage
from pydub import AudioSegment

WHISPER_MODEL_DIR = {WHISPER_MODEL_DIR!r}


def transcribe_audio(file_data_path: str):
    from faster_whisper import WhisperModel
    audio_bytes = storage.read_bytes(file_data_path)

    with tempfile.NamedTemporaryFile(delete=False) as tmp_file:
        tmp_file.write(audio_bytes)
        input_path = tmp_file.name

    try:
        audio = AudioSegment.from_file(input_path)
        wav_path = tempfile.mktemp(suffix=".wav")
        audio.export(wav_path, format="wav")
    except Exception as e:
        raise ValueError(f"Failed to process audio/video file: {{e}}")
    finally:
        os.remove(input_path)

    try:
        if not os.path.isdir(WHISPER_MODEL_DIR):
            raise RuntimeError(
                f"The Whisper model is missing from {{WHISPER_MODEL_DIR}}: rebuild the sandbox worker image."
            )
        model = WhisperModel(
            WHISPER_MODEL_DIR, device="cpu", compute_type="int8", local_files_only=True
        )

        segments, info = model.transcribe(
            wav_path,
            word_timestamps=True,
            vad_filter=True
        )

        all_words = []
        for seg in segments:
            if hasattr(seg, 'words') and seg.words:
                for word in seg.words:
                    all_words.append({{
                        "start": word.start,
                        "end": word.end,
                        "word": word.word
                    }})

        results = []
        if all_words:
            current_speaker = 0
            current_segment = {{
                "speaker": f"SPEAKER_{{current_speaker:02d}}",
                "start": all_words[0]["start"],
                "words": [all_words[0]["word"]]
            }}

            silence_threshold = 1.5

            for i in range(1, len(all_words)):
                prev_word = all_words[i - 1]
                curr_word = all_words[i]

                pause = curr_word["start"] - prev_word["end"]

                if pause > silence_threshold:
                    current_segment["end"] = prev_word["end"]
                    current_segment["text"] = "".join(current_segment["words"]).strip()
                    results.append(current_segment)

                    current_speaker = (current_speaker + 1) % 2
                    current_segment = {{
                        "speaker": f"SPEAKER_{{current_speaker:02d}}",
                        "start": curr_word["start"],
                        "words": [curr_word["word"]]
                    }}
                else:
                    current_segment["words"].append(curr_word["word"])

            current_segment["end"] = all_words[-1]["end"]
            current_segment["text"] = "".join(current_segment["words"]).strip()
            results.append(current_segment)

        return results
    finally:
        os.remove(wav_path)


def get_transcription(**files):
    content = dict()
    for key, file_data_path in files.items():
        content[key] = transcribe_audio(file_data_path)
    return content


def main({", ".join(arg_names)}):
    content = get_transcription({", ".join(f"{a}={a}" for a in arg_names)})
    return content
"""
