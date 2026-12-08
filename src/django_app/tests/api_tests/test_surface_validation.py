"""Knowledge search configs on a surface are refused when out of range, so a stored
config never reaches the knowledge service with a value it cannot run."""

import pytest

from agents.models import Surface
from tables.models.knowledge_models.collection_models import BaseRagType, SourceCollection
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_text

SURFACES_URL = "/api/surfaces/"
MAX_TOKENS = 2_000_000


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.fixture
def naive_collection(acme):
    collection = SourceCollection.objects.create(org=acme, collection_name="naive-kb")
    BaseRagType.objects.create(source_collection=collection, rag_type=BaseRagType.RagType.NAIVE)
    return collection


@pytest.fixture
def graph_collection(acme):
    collection = SourceCollection.objects.create(org=acme, collection_name="graph-kb")
    BaseRagType.objects.create(source_collection=collection, rag_type=BaseRagType.RagType.GRAPH)
    return collection


@pytest.fixture
def post_config(client, naive_collection, graph_collection):
    def _post(config_key, config):
        collection = naive_collection if config_key == "naive_search_config" else graph_collection
        return client.post(
            SURFACES_URL,
            {
                "name": "knowledge-surface",
                "knowledge": [{"collection": collection.pk, config_key: config}],
            },
            format="json",
        )

    return _post


def _assert_invalid(response, *field_names):
    assert response.status_code == 400, response.data
    for field_name in field_names:
        # Named by the error's path, or by its text for a rule across two fields.
        assert field_name in error_text(response.data)


@pytest.mark.django_db
class TestSurfaceKnowledgeBounds:
    @pytest.mark.parametrize(
        "config_key,field_name,minimum,maximum,step",
        [
            ("naive_search_config", "search_limit", 1, 1000, 1),
            ("graph_basic_search_config", "max_context_tokens", 100, MAX_TOKENS, 1),
            ("graph_drift_search_config", "reduce_temperature", 0.0, 2.0, 0.01),
        ],
    )
    def test_bounds_are_inclusive_and_values_outside_are_rejected(
        self, post_config, config_key, field_name, minimum, maximum, step
    ):
        for value in (minimum - step, maximum + step):
            _assert_invalid(post_config(config_key, {field_name: value}), field_name)
        assert not Surface.objects.exists()

        for value in (minimum, maximum):
            response = post_config(config_key, {field_name: value})

            assert response.status_code == 201, (value, response.data)
            assert response.data["knowledge"][0][config_key][field_name] == value
            Surface.objects.all().delete()

    @pytest.mark.parametrize(
        "config_key,field_name,value",
        [
            ("naive_search_config", "similarity_threshold", "nan"),
            ("graph_drift_search_config", "reduce_temperature", "inf"),
            ("graph_drift_search_config", "local_search_top_p", "-inf"),
        ],
    )
    def test_non_finite_values_are_rejected(self, post_config, config_key, field_name, value):
        _assert_invalid(post_config(config_key, {field_name: value}), field_name)

        assert not Surface.objects.exists()


@pytest.mark.django_db
class TestSurfaceKnowledgeProportionSum:
    @pytest.mark.parametrize(
        "config_key,first_field,second_field,first_value,second_value,accepted",
        [
            ("graph_local_search_config", "text_unit_prop", "community_prop", 0.6, 0.5, False),
            ("graph_local_search_config", "text_unit_prop", "community_prop", 0.5, 0.5, True),
            (
                "graph_drift_search_config",
                "local_search_text_unit_prop",
                "local_search_community_prop",
                0.6,
                0.5,
                False,
            ),
        ],
    )
    def test_proportions_may_not_sum_past_one(
        self, post_config, config_key, first_field, second_field, first_value, second_value, accepted
    ):
        response = post_config(config_key, {first_field: first_value, second_field: second_value})

        if accepted:
            assert response.status_code == 201, response.data
        else:
            _assert_invalid(response, first_field, second_field)
            assert not Surface.objects.exists()

    @pytest.mark.parametrize(
        "config_key,config,accepted",
        [
            ("graph_local_search_config", {"text_unit_prop": 0.9}, False),
            ("graph_drift_search_config", {"local_search_community_prop": 0.2}, False),
            ("graph_local_search_config", {"text_unit_prop": 0.85}, True),
        ],
    )
    def test_patch_counts_an_omitted_partner_with_its_default(
        self, client, acme, graph_collection, config_key, config, accepted
    ):
        surface = Surface.objects.create(org=acme, name="surface")

        response = client.patch(
            f"{SURFACES_URL}{surface.id}/",
            {"knowledge": [{"collection": graph_collection.pk, config_key: config}]},
            format="json",
        )

        if accepted:
            assert response.status_code == 200, response.data
            stored_config = response.data["knowledge"][0][config_key]
            assert (stored_config["text_unit_prop"], stored_config["community_prop"]) == (0.85, 0.15)
        else:
            _assert_invalid(response, *config)
            assert not surface.knowledge.exists()
