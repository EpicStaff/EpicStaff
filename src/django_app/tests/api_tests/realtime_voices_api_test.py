"""GET `/api/realtime-voices/`: the voice catalog the realtime settings picker lists.

The catalog is the one list the realtime service also checks voices against, so its
ids and order are pinned here as the client reads them.
"""

import pytest
from django.urls import reverse

from tests.fixtures import *  # noqa: F401,F403

OPENAI_VOICE_IDS = [
    "marin",
    "cedar",
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "sage",
    "shimmer",
    "verse",
]

GEMINI_VOICE_IDS = [
    "Zephyr",
    "Puck",
    "Charon",
    "Kore",
    "Fenrir",
    "Leda",
    "Orus",
    "Aoede",
    "Callirrhoe",
    "Autonoe",
    "Enceladus",
    "Iapetus",
    "Umbriel",
    "Algieba",
    "Despina",
    "Erinome",
    "Algenib",
    "Rasalgethi",
    "Laomedeia",
    "Achernar",
    "Alnilam",
    "Schedar",
    "Gacrux",
    "Pulcherrima",
    "Achird",
    "Zubenelgenubi",
    "Vindemiatrix",
    "Sadachbia",
    "Sadaltager",
    "Sulafat",
]


@pytest.mark.django_db
def test_voices_endpoint_lists_each_providers_catalog_in_file_order(auth_client):
    response = auth_client.get(reverse("realtime-voices"))

    assert response.status_code == 200, response.data
    assert set(response.data) == {"openai", "gemini"}
    assert [voice["id"] for voice in response.data["openai"]] == OPENAI_VOICE_IDS
    assert [voice["id"] for voice in response.data["gemini"]] == GEMINI_VOICE_IDS
    # The picker shows `name`; every entry carries one.
    assert all(voice["name"] for voices in response.data.values() for voice in voices)
