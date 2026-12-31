"""GraphCopyService keeps a knowledge node's settings on the copy."""

import pytest

from tables.models import Graph, KnowledgeNode
from tables.services.copy_services.graph_copy_service import GraphCopyService


@pytest.mark.django_db
def test_copied_knowledge_node_keeps_continue_on_search_error(default_org):
    source_graph = Graph.objects.create(org=default_org, name="knowledge-copy-source")
    KnowledgeNode.objects.create(
        graph=source_graph, node_name="kb", query="q", continue_on_search_error=True
    )

    new_graph = GraphCopyService().copy(source_graph, org_id=default_org.id).instance

    copied_node = new_graph.knowledge_node_list.get()
    assert (copied_node.node_name, copied_node.continue_on_search_error) == ("kb", True)
