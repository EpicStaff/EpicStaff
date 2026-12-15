"""The voices each realtime provider offers, read from `realtime_voices.json` next to this file.

The JSON file is the only voice list: Django serves it to the voice picker and checks a
saved voice against it, and the realtime service checks the voice it sends against it.
Both images copy the whole `src/shared/` directory, so the file ships with each of them.

Only OpenAI and Gemini have a catalog; an ElevenLabs voice is a free-form voice id.
"""

import copy
import functools
import json
from pathlib import Path

__all__ = ["load_realtime_voices", "voice_ids"]

_CATALOG_PATH = Path(__file__).with_name("realtime_voices.json")


@functools.cache
def _read_catalog() -> dict[str, list[dict]]:
    with _CATALOG_PATH.open(encoding="utf-8") as catalog_file:
        return json.load(catalog_file)


def load_realtime_voices() -> dict[str, list[dict]]:
    """Return the voice catalog keyed by provider (`openai`, `gemini`), in file order.

    Each voice is `{"id", "name"}` plus an optional `description`. The file is read once
    per process; every call returns a fresh copy, so a caller may modify its result
    without changing what the next caller sees.
    """
    return copy.deepcopy(_read_catalog())


@functools.cache
def voice_ids(provider: str) -> frozenset[str]:
    """Return the voice ids of one catalog provider (`openai` or `gemini`)."""
    return frozenset(voice["id"] for voice in _read_catalog()[provider])
