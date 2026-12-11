"""Cross-org reference rejection (security regression tests).

A write in org A must never be able to attach / reference an org B object via
a node reference or a config FK. Each is rejected exactly like a non-existent
pk (no existence leak).
"""

import pytest
from rest_framework.test import APIClient

from ai_models.models import EmbeddingModel, LLMModel
from tables.models.graph_models import Graph, SubGraphNode
from tables.models.llm_models import RealtimeModel, RealtimeTranscriptionModel
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def client_admin_a(db, django_user_model, org_a):  # full CRUD in A
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="xa@e.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role)
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return c


# ---- factories ----


def _python_tool(org, *, built_in=False, name="tool"):
    code = PythonCode.objects.create(code="x", entrypoint="main")
    return PythonCodeTool.objects.create(
        name=name,
        description="",
        python_code=code,
        built_in=built_in,
        org=org,
    )


# Hybrid models: built-ins have org=None/is_custom=False (visible to every org);
# custom rows are org-owned/is_custom=True (visible only to that org).
def _llm_model(org, *, is_custom, name="llm"):
    return LLMModel.objects.create(name=name, is_custom=is_custom, org=org)


def _embedding_model(org, *, is_custom, name="emb"):
    return EmbeddingModel.objects.create(name=name, is_custom=is_custom, org=org)


def _realtime_model(org, *, is_custom, name="rt"):
    return RealtimeModel.objects.create(name=name, is_custom=is_custom, org=org)


def _realtime_transcription_model(org, *, is_custom, name="rtt"):
    return RealtimeTranscriptionModel.objects.create(
        name=name, is_custom=is_custom, org=org
    )


def _rejected(resp):
    return resp.status_code == 400 and "does not exist" in str(resp.data)


# ---- Bulk-save (save_flow): cross-org node references ----
#
# Regression for the bulk-save request-context gap: GraphBulkSaveService now
# threads the request into every node serializer's context, so org-scoped FK
# fields (SubGraphNode.subgraph, CodeAgentNode.llm_config) resolve the active
# org and reject cross-org ids. The same-org (positive) cases prove the request
# is in fact threaded — without it the deny-on-no-request fallback would 400
# those too.


def _save_url(graph_id: int) -> str:
    return f"/api/graphs/{graph_id}/save/"


@pytest.mark.django_db
@pytest.mark.parametrize(("subgraph_owner", "expected_status"), [("org_a", 200), ("org_b", 400)])
def test_bulk_save_subgraph_must_be_the_orgs_own(
    request, client_admin_a, org_a, subgraph_owner, expected_status
):
    graph = Graph.objects.create(name="a-graph", org=org_a)
    subgraph = Graph.objects.create(name="subgraph", org=request.getfixturevalue(subgraph_owner))

    resp = client_admin_a.post(
        _save_url(graph.id),
        {
            "save_version": graph.save_version,
            "subgraph_node_list": [{"graph": graph.id, "subgraph": subgraph.id}],
        },
        format="json",
    )

    assert resp.status_code == expected_status, resp.data
    if expected_status == 400:
        assert _rejected(resp), resp.data
    stored = list(SubGraphNode.objects.filter(graph=graph).values_list("subgraph_id", flat=True))
    assert stored == ([subgraph.id] if expected_status == 200 else [])


# ---- config -> model / tool (hybrid): reject cross-org custom, allow shared built-ins ----

# case -> (url, field, factory(org, built_in), extra body)
HYBRID_REFERENCES = {
    "llm-config": (
        "/api/llm-configs/",
        "model",
        lambda org, built_in: _llm_model(org, is_custom=not built_in, name="xorg-llm"),
        {"custom_name": "c"},
    ),
    "embedding-config": (
        "/api/embedding-configs/",
        "model",
        lambda org, built_in: _embedding_model(org, is_custom=not built_in, name="xorg-emb"),
        {"custom_name": "c"},
    ),
    "realtime-config": (
        "/api/realtime-model-configs/",
        "realtime_model",
        lambda org, built_in: _realtime_model(org, is_custom=not built_in, name="xorg-rt"),
        {"custom_name": "c"},
    ),
    "realtime-transcription-config": (
        "/api/realtime-transcription-model-configs/",
        "realtime_transcription_model",
        lambda org, built_in: _realtime_transcription_model(org, is_custom=not built_in, name="xorg-rtt"),
        {"custom_name": "c"},
    ),
    "python-code-tool-config": (
        "/api/python-code-tool-configs/",
        "tool",
        lambda org, built_in: _python_tool(org, built_in=built_in, name="xorg-tool"),
        {"name": "c", "configuration": {}},
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("case", list(HYBRID_REFERENCES))
def test_config_rejects_another_orgs_custom_reference(client_admin_a, org_b, case):
    url, field, make, extra = HYBRID_REFERENCES[case]
    foreign = make(org_b, False)

    resp = client_admin_a.post(url, {**extra, field: foreign.id}, format="json")

    assert _rejected(resp), resp.data


@pytest.mark.django_db
@pytest.mark.parametrize(
    "case", ["llm-config", "embedding-config", "realtime-config", "python-code-tool-config"]
)
def test_config_accepts_a_built_in_reference(client_admin_a, case):
    url, field, make, extra = HYBRID_REFERENCES[case]
    built_in = make(None, True)

    resp = client_admin_a.post(url, {**extra, field: built_in.id}, format="json")

    assert resp.status_code == 201, resp.data
