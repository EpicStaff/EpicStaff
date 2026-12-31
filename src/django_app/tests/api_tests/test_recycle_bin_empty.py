"""POST /api/recycle-bin/empty/: one request empties every bin of the active org. Superadmin only."""

from unittest.mock import patch

import pytest
from ai_models.models import EmbeddingModel, LLMModel
from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.test import APIClient
from tables.models import Graph, Secret
from tables.services.recycle_bin.empty_service import empty_order
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.recycle_bin.registry import bin_resources
from tables.services.secrets import secret_service
from tests.api_tests.recycle_bin_cases import MODEL_CONFIG_CASES
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.realtime_flag import realtime_switched

pytestmark = pytest.mark.django_db

EMPTY_URL = "/api/recycle-bin/empty/"


def _client_in(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _binned_flow(org, name="Orders"):
    graph = Graph.objects.create(org=org, name=name)
    graph.delete()
    return graph.pk


def _binned_secret(org, name="api-key"):
    secret = secret_service.create(text="value-for-tests-only", org=org, name=name)
    secret.delete()
    return secret.pk


def test_empty_removes_every_bin_and_never_another_org(superadmin_in_acme, acme, beta):
    flow_id, secret_id = _binned_flow(acme), _binned_secret(acme)
    other_org_flow_id = _binned_flow(beta, name="Theirs")

    response = superadmin_in_acme.post(EMPTY_URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {"purged_count": 2, "failed": [], "remaining": 0}
    assert not Graph.all_objects.filter(pk=flow_id).exists()
    assert not Secret.all_objects.filter(pk=secret_id).exists()
    assert Graph.all_objects.filter(pk=other_org_flow_id).exists()


def test_an_org_admin_cannot_empty_the_bin(acme_admin_client, acme):
    flow_id, secret_id = _binned_flow(acme), _binned_secret(acme)

    response = acme_admin_client.post(EMPTY_URL)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["errors"][0]["detail"] == IsSuperadmin.message
    assert Graph.deleted_objects.filter(pk=flow_id).exists()
    assert Secret.deleted_objects.filter(pk=secret_id).exists()


def test_a_superadmin_without_an_active_org_is_400_and_nothing_goes(client_as, superadmin, acme, beta):
    flow_ids = [_binned_flow(acme), _binned_flow(beta, name="Theirs")]

    response = client_as(superadmin).post(EMPTY_URL)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["errors"][0]["code"] == "org_context_required"
    assert Graph.deleted_objects.filter(pk__in=flow_ids).count() == 2


def test_a_superadmin_cannot_empty_an_inactive_orgs_bin(client_as, superadmin, acme):
    flow_id = _binned_flow(acme)
    acme.is_active = False
    acme.save(update_fields=["is_active"])

    response = _client_in(client_as, superadmin, acme).post(EMPTY_URL)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert Graph.deleted_objects.filter(pk=flow_id).exists()


def test_a_failed_item_is_reported_with_its_bin_and_the_rest_go(superadmin_in_acme, acme):
    flow_id, secret_id = _binned_flow(acme), _binned_secret(acme, name="stuck-key")
    real_purge = PurgeService.purge

    def purge(root, *, actor):
        if isinstance(root, Secret):
            raise APIException("This secret can't be deleted right now.")
        return real_purge(root, actor=actor)

    with patch("tables.services.recycle_bin.bulk_service.PurgeService.purge", side_effect=purge):
        response = superadmin_in_acme.post(EMPTY_URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {
        "purged_count": 1,
        "failed": [
            {
                "source": "secret",
                "id": secret_id,
                "name": "stuck-key",
                "message": "This secret can't be deleted right now.",
            }
        ],
        # The failed secret is still in the bin.
        "remaining": 1,
    }
    assert not Graph.all_objects.filter(pk=flow_id).exists()
    assert Secret.all_objects.filter(pk=secret_id).exists()


def test_empty_names_every_bin_the_registry_has():
    assert set(empty_order()) == set(bin_resources()) | {RecycleBinSource.STORAGE}


@pytest.mark.parametrize("key_owner", ["org_admin", "superadmin", "system"])
def test_api_keys_cannot_empty_the_bin(key_owner, admin_acme, superadmin, acme, issue_api_key):
    owners = {"org_admin": admin_acme, "superadmin": superadmin, "system": None}
    raw, _ = issue_api_key(user=owners[key_owner])
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw, HTTP_X_ORGANIZATION_ID=str(acme.id))
    flow_id = _binned_flow(acme)

    response = client.post(EMPTY_URL)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.json()["errors"][0]["detail"] == DenyApiKeyAuth.message
    assert Graph.all_objects.filter(pk=flow_id).exists()


def test_a_large_bin_is_emptied_over_several_calls(superadmin_in_acme, acme):
    flow_ids = [_binned_flow(acme, name=f"Flow {number}") for number in range(3)]

    # No time left: each call does one item, then says how many remain.
    with patch("tables.services.recycle_bin.empty_service.EMPTY_TIME_BUDGET_SECONDS", 0):
        answers = [superadmin_in_acme.post(EMPTY_URL).json() for _ in range(3)]

    assert [(a["purged_count"], a["remaining"]) for a in answers] == [(1, 2), (1, 1), (1, 0)]
    assert not Graph.all_objects.filter(pk__in=flow_ids).exists()


def _is_binned_in(client, case) -> bool:
    return client.get(f"{case.url}recycle-bin/").json()["results"] != []


def test_empty_removes_every_model_config_and_frees_its_custom_model(superadmin_in_acme, acme):
    models = {
        "llm_config": LLMModel.objects.create(org=acme, name="own-llm", is_custom=True),
        "embedding_config": EmbeddingModel.objects.create(org=acme, name="own-embed", is_custom=True),
    }
    for case in MODEL_CONFIG_CASES:
        config = case.make(acme, f"Old {case.key}")
        if case.key in models:
            type(config).objects.filter(pk=config.pk).update(model=models[case.key])
        response = superadmin_in_acme.delete(f"{case.url}{config.pk}/")
        assert response.status_code == 204, response.content

    response = superadmin_in_acme.post(EMPTY_URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {"purged_count": 6, "failed": [], "remaining": 0}
    assert not any(_is_binned_in(superadmin_in_acme, case) for case in MODEL_CONFIG_CASES)
    # A binned config restricts its custom model; with the config gone, the model can go.
    assert superadmin_in_acme.delete(f"/api/llm-models/{models['llm_config'].pk}/").status_code == 204
    assert (
        superadmin_in_acme.delete(f"/api/embedding-models/{models['embedding_config'].pk}/").status_code
        == 204
    )


def test_with_voice_off_empty_leaves_the_binned_voice_configs(superadmin_in_acme, acme):
    for case in MODEL_CONFIG_CASES:
        config = case.make(acme, f"Old {case.key}")
        assert superadmin_in_acme.delete(f"{case.url}{config.pk}/").status_code == 204

    with realtime_switched(False):
        response = superadmin_in_acme.post(EMPTY_URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {"purged_count": 3, "failed": [], "remaining": 0}
    left = {case.key for case in MODEL_CONFIG_CASES if _is_binned_in(superadmin_in_acme, case)}
    assert left == {"openai_realtime_config", "elevenlabs_realtime_config", "gemini_realtime_config"}


def test_model_configs_empty_after_the_collections_and_before_the_key_value_tables():
    neighbours = {"collection", "key_value_table"} | {case.key for case in MODEL_CONFIG_CASES}

    order = [source for source in empty_order() if source in neighbours]

    assert order[:4] == ["collection", "decision_config", "llm_config", "embedding_config"]
    assert set(order[4:7]) == {
        "openai_realtime_config",
        "elevenlabs_realtime_config",
        "gemini_realtime_config",
    }
    assert order[7:] == ["key_value_table"]
