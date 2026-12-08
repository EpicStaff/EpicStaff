import pytest

from tables.models import Crew, Graph
from tables.import_export.enums import EntityType
from tables.import_export.services.import_service import ImportSettings
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.mark.django_db
class TestGraphRoundTrip:
    def test_export_import_roundtrip(
        self, rich_seeded_db, export_service, import_service
    ):
        graph = rich_seeded_db["graph"]

        export_data = export_service.export_entities(
            EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        graph_count_before = Graph.objects.count()
        crew_count_before = Crew.objects.count()

        id_mapper, _ = import_service.import_data(export_data, EntityType.GRAPH)

        assert Graph.objects.count() == graph_count_before + 1
        # CrewNode has no import_export strategy anymore (CrewAI execution
        # removed); the source graph's crew_node is skipped on import rather
        # than reviving a Crew dependency.
        assert Crew.objects.count() == crew_count_before

        new_graph_id = id_mapper.get_new_ids(EntityType.GRAPH)[0]
        new_graph = Graph.objects.get(id=new_graph_id)

        assert new_graph.name == "graph1 #2"
        assert new_graph.crew_node_list.count() == 0
        assert new_graph.edge_list.count() == 0

    def test_graph_preserve_uuids(self, rich_seeded_db, export_service, import_service):
        graph = rich_seeded_db["graph"]
        original_uuid = graph.uuid

        export_data = export_service.export_entities(
            EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data
        # An active flow keeps its uuid unless replaced, so free it the way a delete would.
        graph.delete()

        id_mapper, _ = import_service.import_data(
            export_data, EntityType.GRAPH, settings=ImportSettings(preserve_uuids=True)
        )

        new_graph_id = id_mapper.get_new_ids(EntityType.GRAPH)[0]
        new_graph = Graph.objects.get(id=new_graph_id)
        assert str(new_graph.uuid) == str(original_uuid)
