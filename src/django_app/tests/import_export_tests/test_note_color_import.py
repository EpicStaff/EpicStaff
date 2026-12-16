"""Importing a flow drops a note colour that is not #RRGGBB instead of failing the flow."""

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from tables.models import Graph
from tables.models.graph_models import GraphNote
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


def _export_and_import(export_service, import_service, source: Graph) -> Graph:
    export_data = export_service.export_entities(
        EntityType.GRAPH, [source.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    id_mapper, _ = import_service.import_data(
        export_data, EntityType.GRAPH, settings=ImportSettings()
    )
    return Graph.objects.get(pk=id_mapper.get(EntityType.GRAPH, source.id))


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_metadata", "imported_metadata"),
    [
        (
            {
                "position": {"x": 10, "y": 20},
                "backgroundColor": "url(https://attacker.example/pixel.png)",
            },
            {"position": {"x": 10, "y": 20}},
        ),
        ({"backgroundColor": "#2ABA6B"}, {"backgroundColor": "#2ABA6B"}),
    ],
    ids=["unsafe-colour-dropped", "valid-colour-kept"],
)
def test_import_keeps_the_note_and_only_a_valid_colour(
    export_service, import_service, default_org, stored_metadata, imported_metadata
):
    source = Graph.objects.create(name="flow", org=default_org)
    # Written through the ORM: a file can carry any value, the API never would.
    GraphNote.objects.create(graph=source, content="legacy", metadata=stored_metadata)

    imported = _export_and_import(export_service, import_service, source)

    [note] = GraphNote.objects.filter(graph=imported)
    assert note.content == "legacy"
    assert note.metadata == imported_metadata
