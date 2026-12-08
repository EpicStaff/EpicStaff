"""KnowledgeNode search configs and RAG selection: what create and update store, the
partial-merge semantics of an update, the value rules that refuse a write, and the
run-time gate that keeps an incomplete node from starting a session.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import Graph, KnowledgeNode
from tables.models.knowledge_models import (
    BaseRagType,
    GraphRag,
    NaiveRag,
    SourceCollection,
)
from tables.models.knowledge_models import (
    KnowledgeNodeNaiveRagSearchConfig,
    KnowledgeNodeGraphRagBasicSearchConfig,
    KnowledgeNodeGraphRagDriftSearchConfig,
    KnowledgeNodeGraphRagLocalSearchConfig,
)


@pytest.fixture
def auth_client(api_client, regular_user, default_org):
    api_client.force_authenticate(user=regular_user)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


@pytest.fixture
def graph(default_org):
    return Graph.objects.create(org=default_org, name="KB Flow")


@pytest.fixture
def collection(default_org):
    return SourceCollection.objects.create(org=default_org, collection_name="KB")


@pytest.fixture
def naive_rag_type(collection):
    return BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )


@pytest.fixture
def other_collection_rag_type(default_org):
    other = SourceCollection.objects.create(org=default_org, collection_name="Other")
    return BaseRagType.objects.create(
        source_collection=other, rag_type=BaseRagType.RagType.NAIVE
    )


@pytest.fixture
def node(graph):
    """Bare KnowledgeNode, no configs yet."""
    return KnowledgeNode.objects.create(graph=graph)


def list_url():
    return reverse("knowledgenode-list")


def detail_url(node_id):
    return reverse("knowledgenode-detail", args=[node_id])


@pytest.mark.django_db
class TestKnowledgeNodeCreate:
    def test_create_with_naive_config(self, auth_client, graph):
        data = {
            "graph": graph.id,
            "search_configs": {
                "naive": {"search_limit": 7, "similarity_threshold": 0.5}
            },
        }
        resp = auth_client.post(list_url(), data, format="json")
        assert resp.status_code == status.HTTP_201_CREATED
        naive = resp.json()["search_configs"]["naive"]
        assert naive["search_limit"] == 7
        assert naive["similarity_threshold"] == 0.5

        node = KnowledgeNode.objects.get(id=resp.json()["id"])
        cfg = KnowledgeNodeNaiveRagSearchConfig.objects.get(knowledge_node=node)
        assert cfg.search_limit == 7
        assert float(cfg.similarity_threshold) == 0.5

    def test_create_with_graph_basic_config(self, auth_client, graph):
        data = {
            "graph": graph.id,
            "search_configs": {
                "graph": {
                    "search_method": "basic",
                    "basic": {"k": 8, "max_context_tokens": 8000},
                }
            },
        }
        resp = auth_client.post(list_url(), data, format="json")
        assert resp.status_code == status.HTTP_201_CREATED
        gr = resp.json()["search_configs"]["graph"]
        assert gr["search_method"] == "basic"
        assert gr["basic"]["k"] == 8
        assert gr["local"] is None

        node = KnowledgeNode.objects.get(id=resp.json()["id"])
        assert node.search_method == "basic"
        assert (
            KnowledgeNodeGraphRagBasicSearchConfig.objects.get(knowledge_node=node).k
            == 8
        )

    def test_create_with_both_rag_types(self, auth_client, graph):
        data = {
            "graph": graph.id,
            "search_configs": {
                "naive": {"search_limit": 4},
                "graph": {"search_method": "basic", "basic": {"k": 5}},
            },
        }
        resp = auth_client.post(list_url(), data, format="json")
        assert resp.status_code == status.HTTP_201_CREATED
        cfg = resp.json()["search_configs"]
        assert cfg["naive"]["search_limit"] == 4
        assert cfg["graph"]["basic"]["k"] == 5

    @pytest.mark.parametrize(
        ("with_collection", "rag_type", "rag_in_collection"),
        [(False, "naive", True), (True, None, True), (True, "naive", False)],
        ids=["rag-id-without-collection", "rag-id-without-type", "rag-of-another-collection"],
    )
    def test_incomplete_or_foreign_rag_selection_is_400(
        self,
        auth_client,
        graph,
        collection,
        naive_rag_type,
        other_collection_rag_type,
        with_collection,
        rag_type,
        rag_in_collection,
    ):
        rag = NaiveRag.objects.create(
            base_rag_type=naive_rag_type if rag_in_collection else other_collection_rag_type
        )
        data = {"graph": graph.id, "rag_id": rag.naive_rag_id}
        if with_collection:
            data["source_collection"] = collection.collection_id
        if rag_type:
            data["rag_type"] = rag_type

        resp = auth_client.post(list_url(), data, format="json")

        assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert not KnowledgeNode.objects.filter(graph=graph).exists()

    def test_rag_type_only_remembers_kind(self, auth_client, graph):
        # rag_type without a concrete rag_id is allowed: it persists the last
        # selected kind so the flow reopens on the right naive/graph tab.
        resp = auth_client.post(
            list_url(),
            {"graph": graph.id, "rag_type": "naive"},
            format="json",
        )
        assert resp.status_code == status.HTTP_201_CREATED, resp.content
        node = KnowledgeNode.objects.get(id=resp.json()["id"])
        assert node.rag_type == "naive"
        assert node.rag_id is None

    @pytest.mark.parametrize("rag_type", ["naive", "graph"])
    def test_rag_selection_persists_as_sent(
        self, auth_client, graph, collection, rag_type
    ):
        # naive and graph ids may collide (separate sequences); rag_type disambiguates.
        base_rag_type = BaseRagType.objects.create(source_collection=collection, rag_type=rag_type)
        if rag_type == "naive":
            rag_id = NaiveRag.objects.create(base_rag_type=base_rag_type).naive_rag_id
        else:
            rag_id = GraphRag.objects.create(base_rag_type=base_rag_type).graph_rag_id
        data = {
            "graph": graph.id,
            "source_collection": collection.collection_id,
            "rag_type": rag_type,
            "rag_id": rag_id,
        }
        resp = auth_client.post(list_url(), data, format="json")
        assert resp.status_code == status.HTTP_201_CREATED, resp.content
        body = resp.json()
        assert (body["rag_type"], body["rag_id"]) == (rag_type, rag_id)
        node = KnowledgeNode.objects.get(id=body["id"])
        assert (node.rag_type, node.rag_id) == (rag_type, rag_id)


@pytest.mark.django_db
class TestKnowledgeNodeUpdate:
    @pytest.fixture
    def node_with_naive(self, node):
        KnowledgeNodeNaiveRagSearchConfig.objects.create(
            knowledge_node=node, search_limit=3, similarity_threshold=0.2
        )
        return node

    @pytest.fixture
    def node_with_graph(self, node):
        node.search_method = "basic"
        node.save(update_fields=["search_method"])
        KnowledgeNodeGraphRagBasicSearchConfig.objects.create(knowledge_node=node, k=10)
        KnowledgeNodeGraphRagLocalSearchConfig.objects.create(
            knowledge_node=node, top_k_entities=10
        )
        return node

    def test_patch_naive_limit_keeps_threshold(self, auth_client, node_with_naive):
        resp = auth_client.patch(
            detail_url(node_with_naive.id),
            {"search_configs": {"naive": {"search_limit": 15}}},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        naive = resp.json()["search_configs"]["naive"]
        assert naive["search_limit"] == 15
        assert naive["similarity_threshold"] == 0.2

    def test_patch_basic_k_keeps_local_and_method(self, auth_client, node_with_graph):
        resp = auth_client.patch(
            detail_url(node_with_graph.id),
            {"search_configs": {"graph": {"basic": {"k": 25}}}},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        gr = resp.json()["search_configs"]["graph"]
        assert gr["basic"]["k"] == 25
        assert gr["search_method"] == "basic"
        assert gr["local"]["top_k_entities"] == 10

    def test_patch_switch_search_method(self, auth_client, node_with_graph):
        resp = auth_client.patch(
            detail_url(node_with_graph.id),
            {"search_configs": {"graph": {"search_method": "local"}}},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["search_configs"]["graph"]["search_method"] == "local"
        node_with_graph.refresh_from_db()
        assert node_with_graph.search_method == "local"

    def test_put_merges_not_wipes_configs(self, auth_client, graph, node_with_naive):
        resp = auth_client.put(
            detail_url(node_with_naive.id),
            {
                "graph": graph.id,
                "search_configs": {
                    "graph": {"search_method": "basic", "basic": {"k": 9}}
                },
            },
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["search_configs"]["naive"]["search_limit"] == 3

    def test_content_hash_precondition(self, auth_client, node_with_naive):
        current = auth_client.get(detail_url(node_with_naive.id)).json()["content_hash"]

        stale = auth_client.patch(
            detail_url(node_with_naive.id),
            {"query": "x", "content_hash": "deadbeef"},
            format="json",
        )
        assert stale.status_code == status.HTTP_409_CONFLICT

        ok = auth_client.patch(
            detail_url(node_with_naive.id),
            {"query": "y", "content_hash": current},
            format="json",
        )
        assert ok.status_code == status.HTTP_200_OK

        no_hash = auth_client.patch(
            detail_url(node_with_naive.id), {"query": "z"}, format="json"
        )
        assert no_hash.status_code == status.HTTP_200_OK


@pytest.mark.django_db
class TestKnowledgeNodeRunValidation:
    """Run-time completeness gate (validate_runnable). Save stays permissive;
    an incompletely configured node must not be allowed to start a session."""

    @pytest.fixture
    def validator(self):
        from tables.validators.knowledge_node_validator import KnowledgeNodeValidator

        return KnowledgeNodeValidator()

    @pytest.fixture
    def runnable_node(self, graph, collection, naive_rag_type):
        impl = NaiveRag.objects.create(base_rag_type=naive_rag_type)
        return KnowledgeNode.objects.create(
            graph=graph,
            source_collection=collection,
            rag_type="naive",
            rag_id=impl.naive_rag_id,
            query="find me",
        )

    def _error(self):
        from tables.exceptions import KnowledgeNodeRunValidationError

        return KnowledgeNodeRunValidationError

    def test_fully_configured_passes(self, validator, runnable_node):
        validator.validate_runnable([runnable_node])  # no raise

    def test_missing_collection_blocks_even_with_query(self, validator, graph):
        node = KnowledgeNode.objects.create(
            graph=graph, node_name="Search", node_number=1, rag_type="naive", rag_id=1, query="q"
        )
        with pytest.raises(self._error()) as exc:
            validator.validate_runnable([node])
        assert str(exc.value.detail) == (
            'Knowledge Retriever node "Search #1" has no collection, RAG or query.'
        )

    def test_incomplete_rag_blocks(self, validator, graph, collection):
        node = KnowledgeNode.objects.create(
            graph=graph,
            node_name="Search",
            node_number=1,
            source_collection=collection,
            rag_type="naive",
            query="q",
        )  # rag_id missing
        with pytest.raises(self._error()) as exc:
            validator.validate_runnable([node])
        assert str(exc.value.detail) == (
            'Knowledge Retriever node "Search #1" has no collection, RAG or query.'
        )

    def test_empty_query_blocks(self, validator, graph, collection, naive_rag_type):
        impl = NaiveRag.objects.create(base_rag_type=naive_rag_type)
        node = KnowledgeNode.objects.create(
            graph=graph,
            node_name="Search",
            node_number=1,
            source_collection=collection,
            rag_type="naive",
            rag_id=impl.naive_rag_id,
            query="",
            input_map={"text": "some_var"},
        )
        with pytest.raises(self._error()) as exc:
            validator.validate_runnable([node])
        assert str(exc.value.detail) == (
            'Knowledge Retriever node "Search #1" has no collection, RAG or query.'
        )

    def test_all_offending_nodes_reported_together(self, validator, graph):
        first = KnowledgeNode.objects.create(
            graph=graph, node_name="First", node_number=1, query="q"
        )  # no collection/rag
        second = KnowledgeNode.objects.create(
            graph=graph, node_name="Second", node_number=2
        )  # empty everything
        with pytest.raises(self._error()) as exc:
            validator.validate_runnable([first, second])
        assert str(exc.value.detail) == (
            'Knowledge Retriever node "First #1" has no collection, RAG or query. '
            'Knowledge Retriever node "Second #2" has no collection, RAG or query.'
        )


@pytest.mark.django_db
class TestKnowledgeNodeSearchConfigBounds:
    @pytest.mark.parametrize(
        "search_configs",
        [
            {},
            {"naive": {"search_limit": 0}},
            {"naive": {"search_limit": 1001}},
            {"naive": {"similarity_threshold": "nan"}},
            {"graph": {"local": {"text_unit_prop": 0.6, "community_prop": 0.5}}},
            {"graph": {"drift": {"local_search_temperature": "inf"}}},
            {
                "graph": {
                    "drift": {
                        "local_search_text_unit_prop": 0.9,
                        "local_search_community_prop": 0.2,
                    }
                }
            },
        ],
        ids=[
            "no-rag-type",
            "search-limit-zero",
            "search-limit-over-max",
            "similarity-not-finite",
            "local-proportions-over-one",
            "drift-temperature-not-finite",
            "drift-proportions-over-one",
        ],
    )
    def test_out_of_range_values_fail_and_store_nothing(self, auth_client, graph, search_configs):
        resp = auth_client.post(
            list_url(), {"graph": graph.id, "search_configs": search_configs}, format="json"
        )

        assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.json()
        assert not KnowledgeNode.objects.filter(graph=graph).exists()

    @pytest.mark.parametrize(
        "search_configs",
        [
            {"naive": {"search_limit": 1000}},
            {"graph": {"local": {"text_unit_prop": 0.7, "community_prop": 0.3}}},
            {"graph": {"drift": {"reduce_max_tokens": None, "local_search_n": 10}}},
        ],
        ids=["search-limit-max", "local-proportions-sum-to-one", "drift-nullable-tokens"],
    )
    def test_boundary_values_pass(self, auth_client, graph, search_configs):
        resp = auth_client.post(
            list_url(), {"graph": graph.id, "search_configs": search_configs}, format="json"
        )

        assert resp.status_code == status.HTTP_201_CREATED, resp.json()


@pytest.mark.django_db
class TestKnowledgeNodeProportionSumAfterMerge:
    @pytest.fixture
    def node_with_proportions(self, node):
        KnowledgeNodeGraphRagLocalSearchConfig.objects.create(
            knowledge_node=node, text_unit_prop=0.5, community_prop=0.1
        )
        KnowledgeNodeGraphRagDriftSearchConfig.objects.create(
            knowledge_node=node,
            local_search_text_unit_prop=0.5,
            local_search_community_prop=0.1,
        )
        return node

    @pytest.mark.parametrize(
        "config_model,search_configs,stored_field",
        [
            (
                KnowledgeNodeGraphRagLocalSearchConfig,
                {"graph": {"local": {"community_prop": 0.9}}},
                "community_prop",
            ),
            (
                KnowledgeNodeGraphRagDriftSearchConfig,
                {"graph": {"drift": {"local_search_community_prop": 0.9}}},
                "local_search_community_prop",
            ),
        ],
    )
    def test_partial_patch_exceeding_one_with_stored_value_fails(
        self, auth_client, node_with_proportions, config_model, search_configs, stored_field
    ):
        resp = auth_client.patch(
            detail_url(node_with_proportions.id),
            {"node_name": "renamed", "search_configs": search_configs},
            format="json",
        )

        assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.json()
        assert resp.json()["errors"][0]["code"] == "invalid"
        node_with_proportions.refresh_from_db()
        assert node_with_proportions.node_name != "renamed"
        stored = config_model.objects.get(knowledge_node=node_with_proportions)
        assert getattr(stored, stored_field) == 0.1

    def test_partial_patch_within_one_with_stored_value_passes(
        self, auth_client, node_with_proportions
    ):
        resp = auth_client.patch(
            detail_url(node_with_proportions.id),
            {"search_configs": {"graph": {"local": {"community_prop": 0.5}}}},
            format="json",
        )

        assert resp.status_code == status.HTTP_200_OK, resp.json()
        local = resp.json()["search_configs"]["graph"]["local"]
        assert local["text_unit_prop"] == 0.5
        assert local["community_prop"] == 0.5

    def test_new_row_is_checked_against_model_defaults(self, auth_client, graph):
        resp = auth_client.post(
            list_url(),
            {"graph": graph.id, "search_configs": {"graph": {"local": {"community_prop": 0.6}}}},
            format="json",
        )

        assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.json()
        assert not KnowledgeNode.objects.filter(graph=graph).exists()
