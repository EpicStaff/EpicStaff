"""A note's backgroundColor is drawn as a CSS background, so only #RRGGBB is stored.

Both write paths refuse a bad colour with 400 and store nothing: the REST endpoint
and bulk save. Import and restore normalise instead (see test_note_color_import.py
and test_note_color_restore.py).
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import GraphNote
from tests.error_envelope import details_by_attr
from tests.fixtures import *  # noqa: F401,F403

BAD_COLOR = "url(https://attacker.example/pixel.png)"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "color",
    [
        BAD_COLOR,
        "#ffffd1;background:url(https://attacker.example/pixel.png)",
        "red",
        "#fff",
        123,
    ],
)
def test_rest_create_rejects_anything_but_hex_colour(auth_client, graph, color):
    response = auth_client.post(
        reverse("graphnote-list"),
        {"graph": graph.id, "content": "n", "metadata": {"backgroundColor": color}},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert not GraphNote.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("color", ["#685FFF", None])
def test_rest_create_stores_hex_colour_and_null(auth_client, graph, color):
    response = auth_client.post(
        reverse("graphnote-list"),
        {"graph": graph.id, "content": "n", "metadata": {"backgroundColor": color}},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert GraphNote.objects.get(graph=graph).metadata == {"backgroundColor": color}


@pytest.mark.django_db
def test_rest_patch_rejects_unsafe_colour_and_keeps_stored_one(auth_client, graph):
    note = GraphNote.objects.create(
        graph=graph, content="n", metadata={"backgroundColor": "#ffffd1"}
    )

    response = auth_client.patch(
        reverse("graphnote-detail", args=[note.pk]),
        {"metadata": {"backgroundColor": BAD_COLOR}},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    note.refresh_from_db()
    assert note.metadata == {"backgroundColor": "#ffffd1"}


@pytest.mark.django_db
def test_bulk_save_rejects_unsafe_colour_and_stores_no_note(auth_client, graph):
    response = auth_client.post(
        reverse("graphs-save-flow", args=[graph.id]),
        {
            "save_version": graph.save_version,
            "graph_note_list": [
                {"graph": graph.id, "content": "ok", "metadata": {"backgroundColor": "#685FFF"}},
                {"graph": graph.id, "content": "bad", "metadata": {"backgroundColor": BAD_COLOR}},
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    # Only the bad note (index 1) is reported, on its metadata field.
    assert {
        ".".join(attr.split(".")[:3]) for attr in details_by_attr(response.data)
    } == {"graph_note_list.1.metadata"}
    assert not GraphNote.objects.filter(graph=graph).exists()
