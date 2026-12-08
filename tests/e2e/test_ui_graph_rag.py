"""Browser journeys for an indexed GraphRAG: its Data Tables and Graph Visualization tabs.

The collection is indexed through the API (shared fixture `indexed_graph_collection`, the mock LLM
extracting the entities E2E VAULT and E2E KEEPER with one relationship); the browser opens the
collection, opens its GraphRAG from the RAG list and reads what the extraction produced. The tabs
stay disabled until the RAG has indexing usage, so they also show that the run was recorded.
"""

import pytest
from playwright.sync_api import Page, expect

from fixtures.graph_rag import GraphCollection

pytestmark = pytest.mark.ui

KNOWLEDGE_SOURCES_PATH = "/storage/knowledge-sources"
ENTITY_TITLES = ("E2E VAULT", "E2E KEEPER")


@pytest.fixture
def graph_dialog(editor_page: Page, indexed_graph_collection: GraphCollection):
    """The GraphRAG configuration dialog of the indexed collection, opened from its RAG list."""
    page = editor_page
    page.goto(KNOWLEDGE_SOURCES_PATH)
    page.get_by_text(indexed_graph_collection.collection_name, exact=True).first.click()
    page.get_by_test_id("collection-rag-graph").click()
    dialog = page.get_by_test_id("graph-rag-configuration-dialog")
    expect(dialog).to_be_visible()
    return dialog


def test_data_tables_list_the_extracted_entities(graph_dialog) -> None:
    graph_dialog.get_by_test_id("graph-rag-tab-data-tables").locator("button").click()
    graph_dialog.get_by_test_id("graph-rag-table-entities").click()

    rows = graph_dialog.get_by_test_id("graph-rag-grid-row")
    for title in ENTITY_TITLES:
        expect(rows.filter(has_text=title)).to_have_count(1)
    expect(rows).to_have_count(len(ENTITY_TITLES))


def test_data_tables_show_the_community_report_with_the_token(
    graph_dialog, indexed_graph_collection: GraphCollection
) -> None:
    graph_dialog.get_by_test_id("graph-rag-tab-data-tables").locator("button").click()
    graph_dialog.get_by_test_id("graph-rag-table-community_reports").click()

    rows = graph_dialog.get_by_test_id("graph-rag-grid-row")
    expect(rows.filter(has_text=indexed_graph_collection.token)).to_have_count(1)


def test_visualization_counts_the_entities_and_relationships(graph_dialog) -> None:
    graph_dialog.get_by_test_id("graph-rag-tab-visualization").locator("button").click()

    expect(graph_dialog.get_by_test_id("graph-rag-entity-total")).to_have_text(str(len(ENTITY_TITLES)))
    expect(graph_dialog.get_by_test_id("graph-rag-relationship-count")).to_have_text("1")
