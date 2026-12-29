"""`id_search` partial match on session id — GET /api/sessions/ and POST /api/sessions/export-jobs/."""

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from tables.models import Graph
from import_export.models import TransferJob
from tables.models.session_models import Session
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST_URL = reverse("session-list")
EXPORT_ALL_URL = "/api/sessions/export-jobs/"

# Ids are set explicitly so the substring relations are known. They sit far above
# anything the sequence hands out during a test, so no auto id can match by accident.
SEARCH = "987654"
EXACT_ID = 987654
PREFIXED_ID = 1987654
SUFFIXED_ID = 9876540
SHORTER_ID = 98765
UNRELATED_ID = 123456
OTHER_GRAPH_ID = 3987654
BETA_ID = 2987654

MATCHING_IN_ACME_GRAPH = {EXACT_ID, PREFIXED_ID, SUFFIXED_ID}
ALL_ACME = MATCHING_IN_ACME_GRAPH | {SHORTER_ID, UNRELATED_ID, OTHER_GRAPH_ID}


def _session(graph, session_id):
    # Session.save() only stamps status_updated_at when pk is None, so a row created
    # with an explicit id must carry it itself.
    return Session.objects.create(
        id=session_id,
        graph=graph,
        status=Session.SessionStatus.END,
        status_updated_at=timezone.now(),
        variables={},
    )


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="id-search-flow", org=acme)


@pytest.fixture
def sessions(acme, beta, acme_graph):
    """Acme sessions around SEARCH, one in another acme graph, and a matching beta session."""
    other_acme_graph = Graph.objects.create(name="id-search-other-flow", org=acme)
    beta_graph = Graph.objects.create(name="id-search-beta-flow", org=beta)
    for session_id in (EXACT_ID, PREFIXED_ID, SUFFIXED_ID, SHORTER_ID, UNRELATED_ID):
        _session(acme_graph, session_id)
    _session(other_acme_graph, OTHER_GRAPH_ID)
    _session(beta_graph, BETA_ID)


def _listed_ids(response):
    assert response.status_code == status.HTTP_200_OK, response.content
    return {row["id"] for row in response.data["results"]}


def _exported_ids(response):
    # The filters are resolved to ids when the job is created; the job exports those.
    assert response.status_code == status.HTTP_202_ACCEPTED, response.content
    return set(TransferJob.objects.get(pk=response.json()["job_id"]).request["ids"])


@pytest.mark.django_db
class TestSessionListIdSearch:
    @pytest.mark.parametrize(
        "params, expected_ids",
        [
            pytest.param({"id_search": SEARCH, "detailed": "true"}, MATCHING_IN_ACME_GRAPH | {OTHER_GRAPH_ID}, id="partial-detailed"),
            pytest.param({"id_search": f"  {SEARCH} ", "detailed": "false"}, MATCHING_IN_ACME_GRAPH | {OTHER_GRAPH_ID}, id="partial-padded"),
            pytest.param({"id_search": "   "}, ALL_ACME, id="blank-does-not-filter"),
            pytest.param({"id_search": "9876a"}, set(), id="non-digit"),
            pytest.param({"id_search": "-987654"}, set(), id="negative"),
            pytest.param({"id_search": str(BETA_ID)}, set(), id="other-org"),
        ],
    )
    def test_id_search_lists_sessions_whose_id_contains_the_digits(
        self, acme_client, sessions, params, expected_ids
    ):
        response = acme_client.get(LIST_URL, params)

        assert _listed_ids(response) == expected_ids

    def test_combines_with_graph_id(self, acme_client, sessions, acme_graph):
        response = acme_client.get(LIST_URL, {"id_search": SEARCH, "graph_id": acme_graph.pk})

        assert _listed_ids(response) == MATCHING_IN_ACME_GRAPH


@pytest.mark.django_db
class TestSessionExportAllIdSearch:
    def test_partial_match_exports_every_session_whose_id_contains_the_value(
        self, acme_client, sessions
    ):
        response = acme_client.post(EXPORT_ALL_URL, {"id_search": SEARCH}, format="json")

        assert _exported_ids(response) == MATCHING_IN_ACME_GRAPH | {OTHER_GRAPH_ID}

    def test_blank_value_does_not_filter(self, acme_client, sessions):
        response = acme_client.post(EXPORT_ALL_URL, {"id_search": "   "}, format="json")

        assert _exported_ids(response) == ALL_ACME

    def test_combines_with_graph_id(self, acme_client, sessions, acme_graph):
        response = acme_client.post(
            EXPORT_ALL_URL, {"id_search": SEARCH, "graph_id": acme_graph.pk}, format="json"
        )

        assert _exported_ids(response) == MATCHING_IN_ACME_GRAPH

    @pytest.mark.parametrize("raw_value", ["9876a", str(BETA_ID)], ids=["non-digit", "other-org"])
    def test_nothing_matching_exports_nothing(self, acme_client, sessions, raw_value):
        response = acme_client.post(EXPORT_ALL_URL, {"id_search": raw_value}, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
