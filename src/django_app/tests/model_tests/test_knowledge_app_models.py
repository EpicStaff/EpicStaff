"""The knowledge models belong to the knowledge app and keep their database tables.

The move is state-only: services outside Django (knowledge_new) read these tables by name,
so a changed table name would break them without any migration error. The knowledge node's
search configs are settings of a flow node and stay in tables.
"""

import pytest
from django.apps import apps


@pytest.mark.parametrize(
    ("model_name", "table_name"),
    [
        ("SourceCollection", "tables_sourcecollection"),
        ("DocumentContent", "tables_documentcontent"),
        ("DocumentMetadata", "tables_documentmetadata"),
        ("BaseRagType", "tables_baseragtype"),
        ("GraphRag", "graph_rag"),
        ("GraphRagDocument", "graph_rag_document"),
        ("GraphRagIndexConfig", "graph_rag_index_config"),
        ("NaiveRag", "tables_naiverag"),
        ("NaiveRagDocumentConfig", "tables_naiveragdocumentconfig"),
        ("NaiveRagChunk", "tables_naiveragchunk"),
        ("NaiveRagEmbedding", "tables_naiveragembedding"),
        ("NaiveRagPreviewChunk", "tables_naiveragpreviewchunk"),
    ],
)
def test_knowledge_model_lives_in_the_knowledge_app_with_its_old_table(model_name, table_name):
    assert apps.get_model("knowledge", model_name)._meta.db_table == table_name


@pytest.mark.parametrize(
    "model_name",
    [
        "KnowledgeNodeNaiveRagSearchConfig",
        "KnowledgeNodeGraphRagBasicSearchConfig",
        "KnowledgeNodeGraphRagLocalSearchConfig",
        "KnowledgeNodeGraphRagGlobalSearchConfig",
        "KnowledgeNodeGraphRagDriftSearchConfig",
    ],
)
def test_knowledge_node_search_config_stays_in_tables(model_name):
    assert apps.get_model("tables", model_name)._meta.app_label == "tables"


def test_tables_no_longer_has_the_knowledge_models():
    with pytest.raises(LookupError):
        apps.get_model("tables", "SourceCollection")
