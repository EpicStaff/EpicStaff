import pytest
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag_llm.config import ModelConfig
from graphrag_llm.types import LLMEmbeddingResponse
from graphrag_vectors import create_vector_store
from graphrag_vectors.lancedb import LanceDBVectorStore
from graphrag_vectors.vector_store import VectorStoreDocument
from infrastructure.graphrag import vector_stores
from infrastructure.graphrag.vector_stores import (
    S3LanceDBVectorStore,
    create_vector_store_config,
    match_vector_size_to_embedding_model,
)

FIELDS = {"title": "str", "rank": "int", "weight": "float", "flag": "bool"}


def _store(store_class, db_path):
    store = store_class(
        db_uri=str(db_path), index_name="entities", vector_size=3, fields=dict(FIELDS)
    )
    store.connect()
    return store


@pytest.fixture
def lance_temp_dir(tmp_path, monkeypatch):
    """Where lance puts its temporary files, read from TMPDIR on every call."""
    temp_dir = tmp_path / "lance_tmp"
    temp_dir.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp_dir))
    yield temp_dir


def test_create_index_leaves_no_temporary_files(tmp_path, lance_temp_dir):
    _store(S3LanceDBVectorStore, tmp_path / "ours").create_index()

    assert list(lance_temp_dir.iterdir()) == []


def test_create_index_makes_the_same_empty_table_as_graphrag(tmp_path, lance_temp_dir):
    our_store = _store(S3LanceDBVectorStore, tmp_path / "ours")
    graphrag_store = _store(LanceDBVectorStore, tmp_path / "graphrag")

    our_store.create_index()
    graphrag_store.create_index()

    assert our_store.document_collection.schema == graphrag_store.document_collection.schema
    assert our_store.document_collection.count_rows() == 0
    # graphrag's placeholder IVF_FLAT index survives the placeholder's deletion since lancedb
    # 0.41: one centroid trained on a zero vector, and every later row lands unindexed. Ours
    # has no index at all, so search is an exact scan either way.
    assert our_store.document_collection.list_indices() == []


def test_documents_loaded_after_create_index_are_found(tmp_path, lance_temp_dir):
    store = _store(S3LanceDBVectorStore, tmp_path / "ours")
    store.create_index()

    store.load_documents(
        [
            VectorStoreDocument(id="near", vector=[1.0, 0.0, 0.0], data={"title": "a"}),
            VectorStoreDocument(id="far", vector=[0.0, 0.0, 1.0], data={"title": "b"}),
        ]
    )

    results = store.similarity_search_by_vector([0.9, 0.1, 0.0], k=1)
    assert [result.document.id for result in results] == ["near"]


class _EmbeddingModelOf768:
    """Stands in for an embedding model whose vectors have 768 floats (Gemini's size)."""

    async def embedding_async(self, *, input: list[str], **kwargs) -> LLMEmbeddingResponse:
        return LLMEmbeddingResponse(
            object="list",
            model="gemini-embedding-001",
            data=[
                {"object": "embedding", "index": index, "embedding": [0.5] * 768}
                for index, _ in enumerate(input)
            ],
            usage={"prompt_tokens": len(input), "total_tokens": len(input)},
        )


async def test_a_store_sized_from_the_model_takes_and_finds_its_vectors(
    tmp_path, lance_temp_dir, monkeypatch
):
    """graphrag builds the store from the sized config and loads the model's vectors into it."""
    monkeypatch.setattr(
        vector_stores,
        "create_embedding",
        lambda model_config, *args, **kwargs: _EmbeddingModelOf768(),
    )
    embedding_model = ModelConfig(
        model_provider="gemini", model="gemini-embedding-001", api_key="unused"
    )
    config = GraphRagConfig(
        completion_models={
            "default_completion_model": ModelConfig(
                model_provider="openai", model="gpt-4o", api_key="unused"
            )
        },
        embedding_models={"default_embedding_model": embedding_model},
        vector_store=create_vector_store_config(rag_id=1, subdir="a"),
    )
    # Local files instead of the bucket; no endpoint means no S3 storage options.
    config.vector_store.db_uri = str(tmp_path / "lancedb")
    config.vector_store.endpoint = None

    await match_vector_size_to_embedding_model(config, embedding_model)

    # As graphrag's generate_text_embeddings workflow opens the store for one embedded field.
    store = create_vector_store(
        config.vector_store, config.vector_store.index_schema["entity_description"]
    )
    store.connect()
    store.create_index()
    store.load_documents(
        [
            VectorStoreDocument(id="near", vector=[1.0] + [0.0] * 767),
            VectorStoreDocument(id="far", vector=[0.0] * 767 + [1.0]),
        ]
    )

    results = store.similarity_search_by_vector([0.9, 0.1] + [0.0] * 766, k=1)
    assert [result.document.id for result in results] == ["near"]
