"""Editing an embedding config or a custom embedding model in place.

A change to what vectors the embedder produces (the config's model or
`parameters.dimensions`, the custom model's name or provider) outdates every naive and graph
RAG that holds vectors from it, so they are re-indexed before a session reads vectors from
the old model. While a RAG using it is indexing, that change is refused with 409: the run
would finish with the old vectors and mark the RAG completed. The user stops indexing or
waits for it to finish first."""

import pytest
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, Provider
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    GraphRagDocument,
    NaiveRag,
    NaiveRagDocumentConfig,
    SourceCollection,
)

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes
from tests.knowledge_content import stored_document_content
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

CONFIGS = "/api/embedding-configs/"
MODELS = "/api/embedding-models/"
INDEXING_CODE = "embedding_indexing_in_progress"


def _provider(name):
    return Provider.objects.get_or_create(name=name)[0]


def _gemini_model(name):
    return EmbeddingModel.objects.create(
        name=name, embedding_provider=_provider("google_ai"), predefined=True
    )


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


@pytest.fixture
def embedding_model(db):
    return _gemini_model("gemini-embedding-001")


@pytest.fixture
def other_embedding_model(db):
    """Another model of the same provider."""
    return _gemini_model("gemini-embedding-2")


@pytest.fixture
def custom_model(acme):
    """A custom model of acme: the only kind of model an organization can rename."""
    return EmbeddingModel.objects.create(
        name="my-embedder", embedding_provider=_provider("openai"), org=acme, is_custom=True
    )


def _config(org, model, name):
    return EmbeddingConfig.objects.create(
        custom_name=name,
        model=model,
        org=org,
        # No task_type yet, so an edit can add one without touching the vectors.
        parameters={"dimensions": 768},
    )


@pytest.fixture
def config(acme, embedding_model):
    return _config(acme, embedding_model, "in use")


def _collection(org, name):
    collection = SourceCollection.objects.create(collection_name=name, org=org)
    document = DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(b"indexed"),
        file_name=f"{name}.pdf",
        file_type="pdf",
        file_size=7,
    )
    return collection, document


def _naive_rag(org, embedder, name, *, rag_status="completed", document_status="completed"):
    collection, _document = _collection(org, name)
    rag = NaiveRag.objects.create(
        base_rag_type=BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
        ),
        embedder=embedder,
        rag_status=rag_status,
    )
    # Creating the RAG gives each collection document a config.
    rag.naive_rag_configs.update(status=document_status)
    return rag


def _graph_rag(org, embedder, name, *, rag_status="completed", document_status="completed"):
    collection, document = _collection(org, name)
    rag = GraphRag.objects.create(
        base_rag_type=BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
        ),
        embedder=embedder,
        rag_status=rag_status,
    )
    GraphRagDocument.objects.update_or_create(
        graph_rag=rag, document=document, defaults={"status": document_status}
    )
    return rag


RAG_FACTORIES = {"naive": _naive_rag, "graph": _graph_rag}


def _completed_naive_rag(org, embedder, name):
    return _naive_rag(org, embedder, name)


def _completed_graph_rag(org, embedder, name):
    return _graph_rag(org, embedder, name)


def _start_indexing(rag):
    """Record a running indexing run on the RAG, as knowledge_new does when it claims documents."""
    if isinstance(rag, NaiveRag):
        document_ids = list(rag.naive_rag_configs.values_list("pk", flat=True))
    else:
        document_ids = list(rag.graph_rag_documents.values_list("pk", flat=True))
    rag.rag_status = "processing"
    rag.indexing_document_config_ids = document_ids
    rag.save(update_fields=["rag_status", "indexing_document_config_ids"])
    return rag


def _stop_indexing(rag):
    """Finish the run as "Stop indexing" does: the RAG is cancelled and its documents released."""
    rag.rag_status = "cancelled"
    rag.indexing_document_config_ids = []
    rag.save(update_fields=["rag_status", "indexing_document_config_ids"])


def _indexing_rag(kind, org, embedder, name):
    return _start_indexing(RAG_FACTORIES[kind](org, embedder, name))


def _state(rag):
    """The RAG's status, outdated reason codes and its document statuses, as stored."""
    rag.refresh_from_db()
    if isinstance(rag, NaiveRag):
        documents = rag.naive_rag_configs.values_list("status", flat=True)
    else:
        documents = rag.graph_rag_documents.values_list("status", flat=True)
    return rag.rag_status, set(rag.outdated_reasons), set(documents)


OUTDATED = ("outdated", {"changed_embedding_config"}, {"outdated"})
UNCHANGED = ("completed", set(), {"completed"})
STILL_INDEXING = ("processing", set(), {"completed"})

# Config edits that give the config other vectors.
VECTOR_EDITS = {
    "model": lambda other_model: {"model": other_model.id},
    "dimensions": lambda other_model: {"parameters": {"dimensions": 256}},
}


def _config_row(config):
    config.refresh_from_db()
    return config.model_id, config.parameters


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        ("model", OUTDATED),
        ("dimensions", OUTDATED),
        ("model-to-null", OUTDATED),
        ("custom-name", UNCHANGED),
        ("task-type", UNCHANGED),
    ],
)
def test_editing_the_config_outdates_its_rags_only_when_the_vectors_change(
    client, acme, config, other_embedding_model, edit, expected
):
    body = {
        "model": {"model": other_embedding_model.id},
        "dimensions": {"parameters": {"dimensions": 256}},
        # Without a model no parameter is supported, so the client clears them too.
        "model-to-null": {"model": None, "parameters": {}},
        "custom-name": {"custom_name": "renamed"},
        "task-type": {"parameters": {"task_type": "retrieval_document", "dimensions": 768}},
    }[edit]
    naive_rag = _completed_naive_rag(acme, config, "naive")
    graph_rag = _completed_graph_rag(acme, config, "graph")

    response = client.patch(f"{CONFIGS}{config.id}/", body, format="json")

    assert response.status_code == 200, response.data
    assert (_state(naive_rag), _state(graph_rag)) == (expected, expected)


def test_a_rag_on_another_config_is_untouched_by_a_model_change(
    client, acme, config, embedding_model, other_embedding_model
):
    _completed_naive_rag(acme, config, "edited")
    bystander_naive = _completed_naive_rag(acme, _config(acme, embedding_model, "other"), "naive")
    bystander_graph = _completed_graph_rag(acme, _config(acme, embedding_model, "third"), "graph")

    response = client.patch(
        f"{CONFIGS}{config.id}/", {"model": other_embedding_model.id}, format="json"
    )

    assert response.status_code == 200, response.data
    assert (_state(bystander_naive), _state(bystander_graph)) == (UNCHANGED, UNCHANGED)


@pytest.mark.parametrize(
    ("rag_status", "document_status"),
    [("new", "new"), ("failed", "failed")],
    ids=["never-indexed", "every-document-failed"],
)
@pytest.mark.parametrize("kind", ["naive", "graph"])
def test_a_rag_holding_no_vectors_is_not_outdated_by_a_model_change(
    client, acme, config, other_embedding_model, kind, rag_status, document_status
):
    rag = RAG_FACTORIES[kind](
        acme, config, "empty", rag_status=rag_status, document_status=document_status
    )

    response = client.patch(
        f"{CONFIGS}{config.id}/", {"model": other_embedding_model.id}, format="json"
    )

    assert response.status_code == 200, response.data
    assert _state(rag) == (rag_status, set(), {document_status})


@pytest.mark.parametrize("edit", VECTOR_EDITS)
@pytest.mark.parametrize("kind", ["naive", "graph"])
def test_a_vector_edit_is_refused_while_a_rag_on_the_config_is_indexing(
    client, acme, config, other_embedding_model, kind, edit
):
    rag = _indexing_rag(kind, acme, config, "busy")
    row_before = _config_row(config)

    response = client.patch(
        f"{CONFIGS}{config.id}/", VECTOR_EDITS[edit](other_embedding_model), format="json"
    )

    assert response.status_code == 409, response.json()
    body = response.json()
    assert error_codes(body) == [INDEXING_CODE]
    assert body["errors"][0]["context"] == {"collections": ["busy"]}
    assert _config_row(config) == row_before
    assert _state(rag) == STILL_INDEXING


def test_the_refusal_names_exactly_the_indexing_collections_and_outdates_nothing(
    client, acme, config, other_embedding_model
):
    _indexing_rag("naive", acme, config, "zeta")
    _indexing_rag("graph", acme, config, "alpha")
    idle_rag = _completed_naive_rag(acme, config, "middle")

    response = client.patch(
        f"{CONFIGS}{config.id}/", {"model": other_embedding_model.id}, format="json"
    )

    assert response.status_code == 409, response.json()
    assert response.json()["errors"][0]["context"] == {"collections": ["alpha", "zeta"]}
    # The whole edit is refused: a RAG that is not indexing is not outdated either.
    assert _state(idle_rag) == UNCHANGED


@pytest.mark.parametrize(
    "body",
    [
        {"custom_name": "renamed"},
        {"parameters": {"task_type": "retrieval_document", "dimensions": 768}},
        {"tags": [{"name": "team-a"}]},
        {"is_visible": False},
    ],
    ids=["custom-name", "task-type", "tags", "is-visible"],
)
def test_an_edit_that_keeps_the_vectors_succeeds_while_indexing(client, acme, config, body):
    rag = _indexing_rag("naive", acme, config, "busy")

    response = client.patch(f"{CONFIGS}{config.id}/", body, format="json")

    assert response.status_code == 200, response.json()
    assert _state(rag) == STILL_INDEXING


@pytest.mark.parametrize("kind", ["naive", "graph"])
def test_after_indexing_is_stopped_the_model_change_succeeds_and_outdates_the_rag(
    client, acme, config, other_embedding_model, kind
):
    rag = _indexing_rag(kind, acme, config, "stopped")
    _stop_indexing(rag)

    response = client.patch(
        f"{CONFIGS}{config.id}/", {"model": other_embedding_model.id}, format="json"
    )

    assert response.status_code == 200, response.json()
    assert _config_row(config)[0] == other_embedding_model.id
    assert _state(rag) == OUTDATED


# --- Custom embedding models: a rename or provider move changes every config's vectors ---


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        ("name", OUTDATED),
        ("embedding-provider", OUTDATED),
        ("is-visible", UNCHANGED),
        ("tags", UNCHANGED),
    ],
)
def test_editing_a_custom_model_outdates_the_rags_of_its_configs_only_when_the_vectors_change(
    client, acme, custom_model, embedding_model, edit, expected
):
    body = {
        "name": {"name": "my-embedder-v2"},
        "embedding-provider": {"embedding_provider": _provider("google_ai").id},
        "is-visible": {"is_visible": False},
        "tags": {"tags": [{"name": "team-a"}]},
    }[edit]
    naive_rag = _completed_naive_rag(acme, _config(acme, custom_model, "first"), "naive")
    graph_rag = _completed_graph_rag(acme, _config(acme, custom_model, "second"), "graph")
    bystander = _completed_naive_rag(acme, _config(acme, embedding_model, "other"), "bystander")

    response = client.patch(f"{MODELS}{custom_model.id}/", body, format="json")

    assert response.status_code == 200, response.json()
    assert (_state(naive_rag), _state(graph_rag), _state(bystander)) == (
        expected,
        expected,
        UNCHANGED,
    )


@pytest.mark.parametrize(
    "edit", ["name", "embedding-provider"], ids=["name", "embedding-provider"]
)
def test_a_custom_model_rename_is_refused_while_a_rag_on_it_is_indexing(
    client, acme, custom_model, edit
):
    body = {
        "name": {"name": "my-embedder-v2"},
        "embedding-provider": {"embedding_provider": _provider("google_ai").id},
    }[edit]
    rag = _indexing_rag("graph", acme, _config(acme, custom_model, "first"), "busy")
    idle_rag = _completed_naive_rag(acme, _config(acme, custom_model, "second"), "idle")

    response = client.patch(f"{MODELS}{custom_model.id}/", body, format="json")

    assert response.status_code == 409, response.json()
    body = response.json()
    assert error_codes(body) == [INDEXING_CODE]
    assert body["errors"][0]["context"] == {"collections": ["busy"]}
    custom_model.refresh_from_db()
    assert (custom_model.name, custom_model.embedding_provider.name) == ("my-embedder", "openai")
    assert (_state(rag), _state(idle_rag)) == (STILL_INDEXING, UNCHANGED)


@pytest.mark.parametrize(
    ("acme_indexing", "expected_collections"),
    [(False, []), (True, ["Acme busy"])],
    ids=["only-another-org-indexing", "both-orgs-indexing"],
)
def test_a_rename_refused_by_another_orgs_indexing_rag_never_names_its_collection(
    client, acme, beta, custom_model, acme_indexing, expected_collections
):
    # Stored before configs were scoped: another organization's config uses acme's custom
    # model, and that organization is indexing a RAG with it.
    _indexing_rag("naive", beta, _config(beta, custom_model, "beta config"), "Beta secret project")
    if acme_indexing:
        _indexing_rag("graph", acme, _config(acme, custom_model, "acme config"), "Acme busy")

    response = client.patch(f"{MODELS}{custom_model.id}/", {"name": "renamed"}, format="json")

    assert response.status_code == 409, response.json()
    assert error_codes(response.json()) == [INDEXING_CODE]
    assert response.json()["errors"][0]["context"] == {"collections": expected_collections}
    assert b"Beta secret project" not in response.content
    custom_model.refresh_from_db()
    assert custom_model.name == "my-embedder"


def test_a_custom_model_rename_outdates_another_orgs_rag_holding_its_vectors(
    client, acme, beta, custom_model
):
    # Stored before configs were scoped: another organization's config uses acme's custom
    # model. The rename changes that config's vectors too.
    beta_rag = _completed_naive_rag(beta, _config(beta, custom_model, "beta config"), "beta")

    response = client.patch(f"{MODELS}{custom_model.id}/", {"name": "renamed"}, format="json")

    assert response.status_code == 200, response.json()
    assert _state(beta_rag) == OUTDATED


# --- Switching a RAG to another embedder ---


def _switch_embedder(client, acme, kind, rag, embedder):
    collection_id = rag.base_rag_type.source_collection.collection_id
    if kind == "naive":
        return client.post(
            f"/api/naive-rag/collections/{collection_id}/naive-rag/",
            {"embedder_id": embedder.id},
            format="json",
        )
    llm = LLMConfig.objects.create(custom_name="graph llm", org=acme)
    return client.post(
        f"/api/graph-rag/collections/{collection_id}/graph-rag/",
        {"embedder_id": embedder.id, "llm_id": llm.id},
        format="json",
    )


@pytest.mark.parametrize("kind", ["naive", "graph"])
def test_switching_a_rag_to_an_embedder_with_other_vectors_is_refused_while_it_is_indexing(
    client, acme, config, other_embedding_model, kind
):
    rag = _indexing_rag(kind, acme, config, "busy")
    other_config = _config(acme, other_embedding_model, "other vectors")

    response = _switch_embedder(client, acme, kind, rag, other_config)

    assert response.status_code == 409, response.json()
    assert error_codes(response.json()) == [INDEXING_CODE]
    assert response.json()["errors"][0]["context"] == {"collections": ["busy"]}
    rag.refresh_from_db()
    assert rag.embedder_id == config.id
    assert _state(rag) == STILL_INDEXING
