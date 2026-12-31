import httpx
import pytest

from ai_models.models import EmbeddingConfig
from knowledge.models import SourceCollection
from knowledge.models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    NaiveRag,
    NaiveRagDocumentConfig,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr, error_codes
from tests.knowledge_content import stored_document_content

URL = "/api/process-rag-indexing/estimate/"

ESTIMATE = {
    "rag_type": "naive",
    "document_count": 2,
    "chunk_count": 5,
    "embedding": {"tokens": 1200, "exact": True, "cost_usd": 2.4e-05},
}


@pytest.fixture
def acme_client(client_as, acme):
    def _make(user):
        client = client_as(user)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        return client

    return _make


@pytest.fixture
def knowledge_calls(monkeypatch):
    """Replace only the HTTP call to knowledge_new; record what Django sent."""
    calls = []

    def fake_request(self, method, url, **kwargs):
        # litellm fetches its remote price map on first import; keep it offline and out of the record.
        if str(url).startswith("http"):
            return httpx.Response(503, request=httpx.Request(method, str(url)))
        calls.append({"method": method, "url": str(url), "json": kwargs.get("json")})
        return httpx.Response(200, json=ESTIMATE, request=httpx.Request(method, str(url)))

    monkeypatch.setattr(httpx.Client, "request", fake_request)
    return calls


def _rag(org, rag_type):
    collection = SourceCollection.objects.create(collection_name="estimate", org=org)
    base = BaseRagType.objects.create(rag_type=rag_type, source_collection=collection)
    if rag_type == BaseRagType.RagType.NAIVE:
        return NaiveRag.objects.create(base_rag_type=base).naive_rag_id
    return GraphRag.objects.create(base_rag_type=base).graph_rag_id


@pytest.mark.django_db
def test_naive_estimate_forwards_to_knowledge_and_returns_response_unchanged(
    acme_client, admin_acme, acme, knowledge_calls
):
    rag_id = _rag(acme, BaseRagType.RagType.NAIVE)

    response = acme_client(admin_acme).post(
        URL,
        {"rag_id": rag_id, "rag_type": "naive", "document_config_ids": [3, 4]},
        format="json",
    )

    assert response.status_code == 200
    assert response.json() == ESTIMATE
    assert len(knowledge_calls) == 1
    assert knowledge_calls[0]["method"] == "post"
    assert knowledge_calls[0]["url"] == f"rags/naive/{rag_id}/index-estimate/"
    assert sorted(knowledge_calls[0]["json"]["document_ids"]) == [3, 4]
    assert knowledge_calls[0]["json"]["chunking_overrides"] == []


@pytest.mark.django_db
def test_an_estimate_is_still_shown_while_the_embedder_is_binned(
    acme_client, admin_acme, acme, knowledge_calls
):
    rag_id = _rag(acme, BaseRagType.RagType.NAIVE)
    embedder = EmbeddingConfig.objects.create(custom_name="Old embedder", org=acme)
    NaiveRag.objects.filter(pk=rag_id).update(embedder=embedder)
    embedder_id = embedder.pk
    embedder.delete()
    # Binned, the embedder is still the collection's own.
    assert NaiveRag.objects.get(pk=rag_id).embedder_id == embedder_id

    response = acme_client(admin_acme).post(
        URL,
        {"rag_id": rag_id, "rag_type": "naive", "document_config_ids": [3]},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json() == ESTIMATE


@pytest.mark.django_db
@pytest.mark.parametrize("rag_type", [BaseRagType.RagType.NAIVE, BaseRagType.RagType.GRAPH])
def test_estimate_of_another_orgs_rag_is_404(
    acme_client, admin_acme, beta, knowledge_calls, rag_type
):
    rag_id = _rag(beta, rag_type)

    response = acme_client(admin_acme).post(
        URL,
        {"rag_id": rag_id, "rag_type": str(rag_type), "document_config_ids": [1]},
        format="json",
    )

    assert response.status_code == 404
    assert knowledge_calls == []


@pytest.mark.django_db
@pytest.mark.parametrize("rag_type", [BaseRagType.RagType.NAIVE, BaseRagType.RagType.GRAPH])
def test_estimate_denied_without_update_permission(
    acme_client, member_only, acme, knowledge_calls, rag_type
):
    rag_id = _rag(acme, rag_type)

    response = acme_client(member_only).post(
        URL,
        {"rag_id": rag_id, "rag_type": str(rag_type), "document_config_ids": [1]},
        format="json",
    )

    assert response.status_code == 403
    assert knowledge_calls == []


@pytest.mark.django_db
def test_estimate_surfaces_knowledge_service_errors(
    acme_client, admin_acme, acme, monkeypatch
):
    rag_id = _rag(acme, BaseRagType.RagType.NAIVE)

    def failing_request(self, method, url, **kwargs):
        return httpx.Response(
            404, text="rag not found", request=httpx.Request(method, str(url))
        )

    monkeypatch.setattr(httpx.Client, "request", failing_request)

    response = acme_client(admin_acme).post(
        URL,
        {"rag_id": rag_id, "rag_type": "naive", "document_config_ids": [1]},
        format="json",
    )

    assert response.status_code == 404
    # The upstream's own text stays in the log; the caller gets the fixed one.
    assert error_codes(response.json()) == ["upstream_resource_not_found"]
    assert "rag not found" not in response.content.decode()


@pytest.mark.django_db
def test_graph_estimate_is_rejected_without_calling_knowledge(
    acme_client, admin_acme, acme, knowledge_calls
):
    rag_id = _rag(acme, BaseRagType.RagType.GRAPH)

    response = acme_client(admin_acme).post(
        URL,
        {"rag_id": rag_id, "rag_type": "graph", "document_config_ids": [1]},
        format="json",
    )

    assert response.status_code == 400
    assert knowledge_calls == []


def _naive_rag_with_config(org, file_type="pdf", **config_fields):
    """A naive RAG in `org` with one stored config; returns (rag_id, config)."""
    rag_id = _rag(org, BaseRagType.RagType.NAIVE)
    rag = NaiveRag.objects.get(naive_rag_id=rag_id)
    document = DocumentMetadata.objects.create(
        source_collection=rag.base_rag_type.source_collection,
        document_content=stored_document_content(b"text"),
        file_name=f"doc.{file_type}",
        file_type=file_type,
        file_size=4,
    )
    stored = {"chunk_strategy": "token", "chunk_size": 1000, "chunk_overlap": 150}
    config = NaiveRagDocumentConfig.objects.create(
        naive_rag=rag, document=document, **{**stored, **config_fields}
    )
    return rag_id, config


def _estimate_body(rag_id, config, **override_fields):
    body = {
        "rag_id": rag_id,
        "rag_type": "naive",
        "document_config_ids": [config.naive_rag_document_id],
    }
    if override_fields:
        body["document_configs"] = [
            {"document_config_id": config.naive_rag_document_id, **override_fields}
        ]
    return body


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_fields", "override_fields", "expected_forwarded"),
    [
        (
            {"additional_params": {"keep": 1}},
            {"chunk_size": 500},
            {"chunk_strategy": "token", "chunk_size": 500, "chunk_overlap": 150, "extra": {"keep": 1}},
        ),
        (
            {},
            {"chunk_strategy": "character", "additional_params": {"regex": "x"}},
            {"chunk_strategy": "character", "chunk_size": 1000, "chunk_overlap": 150, "extra": {"regex": "x"}},
        ),
    ],
    ids=["size-merged-with-stored", "strategy-and-params-replaced"],
)
def test_estimate_forwards_the_override_merged_with_the_stored_config_and_saves_nothing(
    acme_client,
    admin_acme,
    acme,
    knowledge_calls,
    stored_fields,
    override_fields,
    expected_forwarded,
):
    rag_id, config = _naive_rag_with_config(acme, **stored_fields)

    response = acme_client(admin_acme).post(
        URL, _estimate_body(rag_id, config, **override_fields), format="json"
    )

    assert response.status_code == 200
    assert knowledge_calls[0]["json"]["chunking_overrides"] == [
        {"document_id": config.naive_rag_document_id, "chunking_config": expected_forwarded}
    ]
    config.refresh_from_db()
    assert (config.chunk_strategy, config.chunk_size, config.status) == ("token", 1000, "new")


@pytest.mark.django_db
def test_estimate_override_of_a_config_in_another_orgs_rag_is_400_like_a_missing_one(
    acme_client, admin_acme, acme, beta, knowledge_calls
):
    rag_id, _ = _naive_rag_with_config(acme)
    _, foreign_config = _naive_rag_with_config(beta)

    response = acme_client(admin_acme).post(
        URL,
        {
            "rag_id": rag_id,
            "rag_type": "naive",
            "document_config_ids": [foreign_config.naive_rag_document_id],
            "document_configs": [
                {"document_config_id": foreign_config.naive_rag_document_id, "chunk_size": 500}
            ],
        },
        format="json",
    )

    assert response.status_code == 400
    assert details_by_attr(response.json()) == {
        "document_configs": [
            f"Configs not found or don't belong to NaiveRag {rag_id}: "
            f"[{foreign_config.naive_rag_document_id}]"
        ]
    }
    assert knowledge_calls == []
    foreign_config.refresh_from_db()
    assert foreign_config.chunk_size == 1000


@pytest.mark.django_db
def test_estimate_names_the_invalid_document_when_only_one_override_is_invalid(
    acme_client, admin_acme, acme, knowledge_calls
):
    rag_id, valid_config = _naive_rag_with_config(acme)
    rag = NaiveRag.objects.get(naive_rag_id=rag_id)
    invalid_config = NaiveRagDocumentConfig.objects.create(
        naive_rag=rag,
        document=DocumentMetadata.objects.create(
            source_collection=rag.base_rag_type.source_collection,
            document_content=stored_document_content(b"text"),
            file_name="other.pdf",
            file_type="pdf",
            file_size=4,
        ),
        chunk_strategy="token",
        chunk_size=1000,
        chunk_overlap=150,
    )
    valid_id = valid_config.naive_rag_document_id
    invalid_id = invalid_config.naive_rag_document_id

    response = acme_client(admin_acme).post(
        URL,
        {
            "rag_id": rag_id,
            "rag_type": "naive",
            "document_config_ids": [valid_id, invalid_id],
            "document_configs": [
                {"document_config_id": valid_id, "chunk_size": 500},
                {"document_config_id": invalid_id, "chunk_size": 100},
            ],
        },
        format="json",
    )

    assert response.status_code == 400
    # The invalid override is named by its position in `document_configs`: the second one.
    assert list(details_by_attr(response.json())) == ["document_configs.1.chunk_overlap"]
    assert knowledge_calls == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "override_fields",
    [
        # Stored overlap is 150, so a size of 100 is only invalid once merged with it.
        {"chunk_size": 100},
        # The stored document is a pdf.
        {"chunk_strategy": "markdown"},
        {"additional_params": [1, 2]},
    ],
    ids=["overlap-over-half-of-merged-size", "strategy-not-allowed-for-file-type", "non-object-params"],
)
def test_estimate_refuses_an_invalid_merged_config_without_calling_knowledge(
    acme_client, admin_acme, acme, knowledge_calls, override_fields
):
    rag_id, config = _naive_rag_with_config(acme, file_type="pdf")

    response = acme_client(admin_acme).post(
        URL, _estimate_body(rag_id, config, **override_fields), format="json"
    )

    assert response.status_code == 400
    assert knowledge_calls == []


@pytest.mark.django_db
@pytest.mark.parametrize("malformation", ["override-outside-document-config-ids", "duplicate-override-ids"])
def test_estimate_refuses_an_override_list_that_does_not_match_the_documents(
    acme_client, admin_acme, acme, knowledge_calls, malformation
):
    rag_id, config = _naive_rag_with_config(acme)
    body = _estimate_body(rag_id, config, chunk_size=500)
    if malformation == "duplicate-override-ids":
        body["document_configs"] *= 2
    else:
        body["document_config_ids"] = [config.naive_rag_document_id + 1]

    response = acme_client(admin_acme).post(URL, body, format="json")

    assert response.status_code == 400
    assert knowledge_calls == []
