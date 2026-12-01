"""Aggregation: how the sources become the two surfaces.

The load-bearing property is that counts() and summary() agree — usage_count on
the list must always equal the detail endpoint's total for the same secret, or the
table chip and the dialog headline contradict each other. They now reach that answer
by different routes (one union query vs. a full UsageHit sweep), so the agreement
tests below are what hold the two dedup rules together.
"""

import pytest

from tables.models import (
    McpTool,
    OpenAIRealtimeConfig,
    PythonCode,
    PythonCodeTool,
)
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonNode,
    TelegramTriggerNode,
)
from tables.models.llm_models import RealtimeConfig, RealtimeModel
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from rbac.access.effective import EffectivePermissions
from tables.services.secrets import secret_service
from tables.services.secrets.usage_service import secret_usage_service

DECLARING_CODE = 'def main(**kwargs):\n    return get_secret("USAGE_KEY")\n'


def _all_readable():
    """An EffectivePermissions that can read every resource type, matching the pre-RBAC behaviour these tests describe."""
    from rbac.access.effective import EffectivePermissions

    return EffectivePermissions(is_superadmin=True, role=None, by_resource={})


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretUsageService")


@pytest.fixture
def secret(org):
    return secret_service.create(text="sk-agg", org=org, name="USAGE_KEY")


@pytest.mark.django_db
class TestCounts:
    def test_every_org_secret_gets_an_entry_including_zero(self, org, secret):
        """Never sparse: a missing key and a genuine zero must not be confusable,
        or a broken sweep silently renders as "unused"."""
        unused = secret_service.create(text="sk-unused", org=org, name="UNUSED_KEY")

        counts = secret_usage_service.counts(org_id=org.id, effective=_all_readable())

        assert set(counts) == {secret.pk, unused.pk}
        assert counts[secret.pk].readable == 0
        assert counts[unused.pk].readable == 0

    def test_a_flow_counts_once_however_many_nodes_use_the_secret(self, org, secret):
        graph = Graph.objects.create(name="Multi-node flow", org=org)
        # Each node gets its own declared PythonCode: the declaration is per
        # PythonCode, and these three nodes do not share one.
        for node_name in ("first", "second", "third"):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name=node_name, python_code=python_code
            )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 1
        )

    def test_counts_sum_across_categories(self, org, secret):
        graph = Graph.objects.create(name="Counted flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="counted tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )
        LLMConfig.objects.create(
            custom_name="counted cfg",
            model=LLMModel.objects.create(
                name="gpt-4o-counted", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 3
        )

    def test_an_org_with_no_secrets_returns_an_empty_map(self, db):
        empty = Organization.objects.create(name="Org SecretUsageService Empty")

        assert (
            secret_usage_service.counts(org_id=empty.id, effective=_all_readable())
            == {}
        )

    def test_the_same_name_in_another_org_does_not_bleed(self, org, secret):
        """Names are org-scoped by UniqueConstraint(org, name), so an identically
        named secret elsewhere is a different credential entirely."""
        other = Organization.objects.create(name="Org SecretUsageService Other")
        other_secret = secret_service.create(
            text="sk-other", org=other, name="USAGE_KEY"
        )
        other_graph = Graph.objects.create(name="Other flow", org=other)
        # The other org's node genuinely declares its own same-named secret —
        # otherwise this test would pass trivially, since an undeclared node is
        # invisible to usage regardless of org.
        other_code = PythonCode.objects.create(code=DECLARING_CODE)
        other_code.secrets.set([other_secret])
        PythonNode.objects.create(
            graph=other_graph, node_name="other node", python_code=other_code
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 0
        )


@pytest.mark.django_db
class TestScopedCounts:
    """Answering for one secret must not cost the whole org.

    The list endpoint renders every secret and wants the batch; retrieve and create
    render one. Both go through counts() with a different id set rather than through
    two implementations that have to agree.
    """

    def test_an_explicit_id_set_costs_one_query(
        self, org, secret, django_assert_num_queries
    ):
        """One, not two: a caller holding the ids has nothing to look up, so the
        seed query counts() otherwise needs is skipped entirely."""
        for index in range(5):
            secret_service.create(text=f"sk-s{index}", org=org, name=f"SCOPED_{index}")

        with django_assert_num_queries(1):
            counts = secret_usage_service.counts(
                org_id=org.id, effective=_all_readable(), secret_ids={secret.pk}
            )

        # Only what was asked for, even though the org holds six secrets.
        assert set(counts) == {secret.pk}

    def test_count_for_costs_one_query(self, org, secret, django_assert_num_queries):
        with django_assert_num_queries(1):
            assert (
                secret_usage_service.count_for(
                    secret=secret, effective=_all_readable()
                ).readable
                == 0
            )

    def test_an_empty_id_set_costs_nothing(self, org, django_assert_num_queries):
        with django_assert_num_queries(0):
            assert (
                secret_usage_service.counts(
                    org_id=org.id, effective=_all_readable(), secret_ids=set()
                )
                == {}
            )

    def test_count_for_agrees_with_the_org_wide_map(self, org, secret):
        """The invariant that makes the two modes interchangeable. Asserted across
        several categories at once, because the scoped union has to reproduce the
        batch union's dedup, not just its filtering."""
        graph = Graph.objects.create(name="Scoped flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="scoped tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )
        LLMConfig.objects.create(
            custom_name="scoped cfg",
            model=LLMModel.objects.create(
                name="gpt-4o-scoped", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )
        unused = secret_service.create(text="sk-su", org=org, name="SCOPED_UNUSED")

        whole = secret_usage_service.counts(org_id=org.id, effective=_all_readable())

        count_for_secret = secret_usage_service.count_for(
            secret=secret, effective=_all_readable()
        )
        assert count_for_secret.readable == whole[secret.pk].readable == 3
        count_for_unused = secret_usage_service.count_for(
            secret=unused, effective=_all_readable()
        )
        assert count_for_unused.readable == whole[unused.pk].readable == 0

    def test_a_flow_still_counts_once_when_scoped_to_one_secret(self, org, secret):
        """Narrowing the id set must not change the dedup rule."""
        graph = Graph.objects.create(name="Scoped multi-node", org=org)
        for node_name in ("first", "second", "third"):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name=node_name, python_code=python_code
            )

        assert (
            secret_usage_service.count_for(
                secret=secret, effective=_all_readable()
            ).readable
            == 1
        )

    def test_scoping_does_not_weaken_org_isolation(self, org, secret):
        """The id set narrows; it must not replace the per-source org filter. A
        same-named secret elsewhere declaring its own node stays invisible."""
        other = Organization.objects.create(name="Org SecretUsageService ScopedOther")
        other_secret = secret_service.create(
            text="sk-other-scoped", org=other, name="USAGE_KEY"
        )
        other_graph = Graph.objects.create(name="Other scoped flow", org=other)
        other_code = PythonCode.objects.create(code=DECLARING_CODE)
        other_code.secrets.set([other_secret])
        PythonNode.objects.create(
            graph=other_graph, node_name="other node", python_code=other_code
        )

        assert (
            secret_usage_service.count_for(
                secret=secret, effective=_all_readable()
            ).readable
            == 0
        )
        assert (
            secret_usage_service.count_for(
                secret=other_secret, effective=_all_readable()
            ).readable
            == 1
        )


@pytest.mark.django_db
class TestSummary:
    def test_unused_secret_returns_zero_and_no_categories(self, org, secret):
        assert secret_usage_service.summary(
            secret=secret, effective=_all_readable()
        ) == {
            "readable_total": 0,
            "hidden_total": 0,
            "categories": [],
        }

    def test_a_category_with_no_items_is_omitted(self, org, secret):
        """Emitting only non-empty categories is also why the frontend's
        ngrok_config and voice_twilio never appear: nothing produces hits."""
        McpTool.objects.create(
            name="only tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert [category["key"] for category in summary["categories"]] == ["tools"]

    def test_categories_come_in_a_fixed_order(self, org, secret):
        graph = Graph.objects.create(name="Ordered flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="ordered tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )
        LLMConfig.objects.create(
            custom_name="ordered cfg",
            model=LLMModel.objects.create(
                name="gpt-4o-ordered", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert [category["key"] for category in summary["categories"]] == [
            "flows",
            "tools",
            "llm_configs",
        ]

    def test_cdt_pre_and_post_are_reported_as_separate_blocks(self, org, secret):
        """Two independent declarations on one node, so the dialog must say which
        block uses the secret rather than just naming the node.

        The flow is still one item and the total is still 1 — the count answers "how
        many resources break if I delete this", and both blocks live in the same flow.
        """
        graph = Graph.objects.create(name="CDT agg flow", org=org)
        pre_code = PythonCode.objects.create(code=DECLARING_CODE)
        pre_code.secrets.set([secret])
        post_code = PythonCode.objects.create(code=DECLARING_CODE)
        post_code.secrets.set([secret])
        node = ClassificationDecisionTableNode.objects.create(
            graph=graph,
            node_name="classify",
            pre_python_code=pre_code,
            post_python_code=post_code,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        flows = summary["categories"][0]

        assert flows["key"] == "flows"
        assert len(flows["items"]) == 1
        # Both entries carry the same node id: one node, two blocks. The client
        # groups by id, so the pair must not be told apart by identity.
        assert flows["items"][0]["nodes"] == [
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "classify",
                "node_type": "classification-decision-table",
                "code_field": "post_python_code",
            },
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "classify",
                "node_type": "classification-decision-table",
                "code_field": "pre_python_code",
            },
        ]
        assert summary["readable_total"] == 1

    def test_a_cdt_declaring_in_only_one_block_reports_only_that_block(
        self, org, secret
    ):
        """The case that makes the field worth having: post is untouched, so the
        dialog points at pre alone instead of at the node in general."""
        graph = Graph.objects.create(name="CDT pre only", org=org)
        pre_code = PythonCode.objects.create(code=DECLARING_CODE)
        pre_code.secrets.set([secret])
        node = ClassificationDecisionTableNode.objects.create(
            graph=graph,
            node_name="classify",
            pre_python_code=pre_code,
            post_python_code=PythonCode.objects.create(code=DECLARING_CODE),
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"][0]["nodes"] == [
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "classify",
                "node_type": "classification-decision-table",
                "code_field": "pre_python_code",
            }
        ]

    def test_a_single_code_block_node_reports_its_own_field(self, org, secret):
        """Every flow node carries the key, so the frontend never has to branch on
        node type to know whether to look for it. A python node has one block, and
        names it."""
        graph = Graph.objects.create(name="Plain python flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        node = PythonNode.objects.create(
            graph=graph, node_name="charge", python_code=python_code
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"][0]["nodes"] == [
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "charge",
                "node_type": "python",
                "code_field": "python_code",
            }
        ]

    def test_an_fk_site_reports_a_null_code_field(self, org, secret):
        """A Telegram trigger node references the secret by FK, declaring nothing in
        code, so there is no block to name."""
        graph = Graph.objects.create(name="TG flow", org=org)
        node = TelegramTriggerNode.objects.create(
            graph=graph, node_name="tg", telegram_bot_api_key_secret=secret
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"][0]["nodes"] == [
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "tg",
                "node_type": "telegram-trigger",
                "code_field": None,
            }
        ]

    def test_one_flow_with_several_nodes_is_one_item_with_several_nodes(
        self, org, secret
    ):
        graph = Graph.objects.create(name="Grouped flow", org=org)
        for node_name in ("alpha", "beta"):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name=node_name, python_code=python_code
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        items = summary["categories"][0]["items"]

        assert len(items) == 1
        assert items[0]["id"] == graph.pk
        assert items[0]["name"] == "Grouped flow"
        assert sorted(node["name"] for node in items[0]["nodes"]) == ["alpha", "beta"]
        assert summary["readable_total"] == 1

    def test_two_same_named_nodes_in_one_flow_are_reported_separately(
        self, org, secret
    ):
        """Node names are not unique within a graph, so two nodes that share a
        name, a type and the secret are still two places to fix before deleting
        it. The flow itself still counts once."""
        graph = Graph.objects.create(name="Twin nodes flow", org=org)
        twins = []
        for _ in range(2):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            twins.append(
                PythonNode.objects.create(
                    graph=graph, node_name="charge", python_code=python_code
                )
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        items = summary["categories"][0]["items"]

        assert len(items) == 1
        assert [(node["id"], node["node_number"]) for node in items[0]["nodes"]] == [
            (twins[0].pk, 1),
            (twins[1].pk, 2),
        ]
        assert {node["name"] for node in items[0]["nodes"]} == {"charge"}
        assert summary["readable_total"] == 1

    def test_two_configs_of_one_type_sharing_a_name_dedupe(self, org, secret):
        """RealtimeConfig has no per-org uniqueness on custom_name, so this is
        genuinely reachable. Within one type an item is still identified by name
        alone and the dialog tracks by (type, name), so these must collapse or
        Angular raises NG0955.

        Note the cost, unchanged: two distinct resources reported as one, so the
        count under-reports. Telling them apart would need the item to carry an
        id, which nothing downstream can use yet.
        """
        realtime_model = RealtimeModel.objects.create(name="rt-dupe", org=org)
        for _ in range(2):
            RealtimeConfig.objects.create(
                custom_name="same name",
                realtime_model=realtime_model,
                org=org,
                api_key_secret=secret,
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"] == [
            {"name": "same name", "type": "realtime_config"}
        ]
        assert summary["readable_total"] == 1

    def test_different_config_types_sharing_a_name_report_separately(self, org, secret):
        """Four models fold into the one llm_configs category and per-model
        uniqueness cannot prevent a collision across them, so the type is what
        keeps two genuinely different resources from reporting as one."""
        LLMConfig.objects.create(
            custom_name="prod",
            model=LLMModel.objects.create(
                name="gpt-4o-cross", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )
        EmbeddingConfig.objects.create(
            custom_name="prod",
            model=EmbeddingModel.objects.create(name="embed-cross", org=org),
            org=org,
            api_key_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"] == [
            {"name": "prod", "type": "embedding_config"},
            {"name": "prod", "type": "llm_config"},
        ]
        assert summary["readable_total"] == 2

    def test_total_equals_the_sum_of_category_item_counts(self, org, secret):
        graph = Graph.objects.create(name="Total flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="total tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["readable_total"] == sum(
            len(category["items"]) for category in summary["categories"]
        )

    def test_summary_total_matches_counts_for_the_same_secret(self, org, secret):
        """The invariant that keeps the table chip and the dialog headline honest."""
        graph = Graph.objects.create(name="Agreement flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="agreement tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        counts = secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
            secret.pk
        ]
        assert summary["readable_total"] == counts.readable + counts.hidden


@pytest.mark.django_db
class TestSummaryQueryCost:
    """summary() unions by column shape instead of querying each source in turn.

    Two shapes (named / node), so two union queries, plus the count_for() call
    summary() makes for hidden_total.
    """

    def _used_everywhere(self, *, org, secret):
        """One secret referenced in both shapes at once."""
        graph = Graph.objects.create(name="Shape flow", org=org)
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonNode.objects.create(
            graph=graph, node_name="node", python_code=python_code
        )
        McpTool.objects.create(
            name="shape tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )
        return graph

    def test_four_queries_for_a_secret_used_in_both_shapes(
        self, org, secret, django_assert_num_queries
    ):
        """The third asks which of the flows found the caller may view; the fourth is the
        count_for() call summary() makes to get hidden_total."""
        self._used_everywhere(org=org, secret=secret)

        with django_assert_num_queries(4):
            summary = secret_usage_service.summary(
                secret=secret, effective=_all_readable()
            )

        assert summary["readable_total"] == 2

    def test_three_queries_for_an_unused_secret(
        self, org, secret, django_assert_num_queries
    ):
        """The old per-source loop paid twelve even to answer "nothing", and the third of these three queries is still the count_for() call for hidden_total."""
        with django_assert_num_queries(3):
            assert secret_usage_service.summary(
                secret=secret, effective=_all_readable()
            ) == {
                "readable_total": 0,
                "hidden_total": 0,
                "categories": [],
            }


@pytest.mark.django_db
class TestSummaryIsDeterministic:
    """A UNION guarantees no row order, so the payload must be sorted explicitly.

    Before the union, hits arrived in registry order and the items inherited it. Now
    ordering has to be imposed, or the same secret's dialog reorders between refreshes.
    """

    def test_repeated_calls_return_an_identical_payload(self, org, secret):
        graph_b = Graph.objects.create(name="B flow", org=org)
        graph_a = Graph.objects.create(name="A flow", org=org)
        for graph, node_name in ((graph_b, "zeta"), (graph_a, "alpha")):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name=node_name, python_code=python_code
            )
        for name in ("z tool", "a tool"):
            McpTool.objects.create(
                name=name,
                transport="https://example.com/sse",
                tool_name="search",
                org=org,
                auth_secret=secret,
            )

        first = secret_usage_service.summary(secret=secret, effective=_all_readable())

        for _ in range(5):
            assert (
                secret_usage_service.summary(secret=secret, effective=_all_readable())
                == first
            )

    def test_flows_and_named_items_come_back_sorted_by_name(self, org, secret):
        graph_b = Graph.objects.create(name="B flow", org=org)
        graph_a = Graph.objects.create(name="A flow", org=org)
        for graph in (graph_b, graph_a):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name="n", python_code=python_code
            )
        for name in ("z tool", "a tool"):
            McpTool.objects.create(
                name=name,
                transport="https://example.com/sse",
                tool_name="search",
                org=org,
                auth_secret=secret,
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        by_key = {
            category["key"]: category["items"] for category in summary["categories"]
        }

        assert [flow["name"] for flow in by_key["flows"]] == ["A flow", "B flow"]
        assert by_key["tools"] == [
            {"name": "a tool", "type": "mcp_tool"},
            {"name": "z tool", "type": "mcp_tool"},
        ]

    def test_nodes_within_a_flow_come_back_sorted(self, org, secret):
        graph = Graph.objects.create(name="Sorted nodes flow", org=org)
        for node_name in ("zeta", "alpha", "mid"):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name=node_name, python_code=python_code
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        nodes = summary["categories"][0]["items"][0]["nodes"]

        assert [node["name"] for node in nodes] == ["alpha", "mid", "zeta"]

    def test_same_named_nodes_come_back_sorted_by_node_number(self, org, secret):
        """Creation order and id order deliberately disagree with the numbers here,
        so only a sort on node_number yields this order."""
        graph = Graph.objects.create(name="Numbered twins flow", org=org)
        for node_number in (7, 3):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph,
                node_name="twin",
                python_code=python_code,
                node_number=node_number,
            )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        nodes = summary["categories"][0]["items"][0]["nodes"]

        assert [node["node_number"] for node in nodes] == [3, 7]

    def test_a_node_without_a_number_sorts_after_numbered_namesakes(
        self, org, secret
    ):
        """node_number is nullable; a missing one must not break the sort."""
        graph = Graph.objects.create(name="Unnumbered twin flow", org=org)
        created = []
        for _ in range(2):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            created.append(
                PythonNode.objects.create(
                    graph=graph, node_name="twin", python_code=python_code
                )
            )
        # The model always assigns a number on insert; only a raw update can clear it.
        PythonNode.objects.filter(pk=created[0].pk).update(node_number=None)

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        nodes = summary["categories"][0]["items"][0]["nodes"]

        assert [(node["id"], node["node_number"]) for node in nodes] == [
            (created[1].pk, 2),
            (created[0].pk, None),
        ]

    def test_unnumbered_namesakes_come_back_in_id_order(self, org, secret):
        """With name, number, type and block all equal, only the id is left to
        order by. Ids are assigned in descending order of creation so neither
        creation nor insertion order can be what decides."""
        graph = Graph.objects.create(name="Unnumbered namesakes flow", org=org)
        created = []
        for node_id in (900_000_003, 900_000_002, 900_000_001):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            created.append(
                PythonNode.objects.create(
                    id=node_id, graph=graph, node_name="twin", python_code=python_code
                )
            )
        PythonNode.objects.filter(pk__in=[node.pk for node in created]).update(
            node_number=None
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        nodes = summary["categories"][0]["items"][0]["nodes"]

        assert [node["id"] for node in nodes] == [900_000_001, 900_000_002, 900_000_003]
        assert {node["node_number"] for node in nodes} == {None}


@pytest.mark.django_db
class TestCountsQueryCost:
    """The reason counts() stopped going through collect().

    Before this, the list endpoint paid twelve source sweeps plus node-name
    resolution (a UNION query and one SELECT per node table) to render a column of
    integers it could get from two.
    """

    def test_two_queries_regardless_of_how_many_secrets_the_org_holds(
        self, org, secret, django_assert_num_queries
    ):
        for index in range(10):
            secret_service.create(text=f"sk-{index}", org=org, name=f"BULK_{index}")

        # One for the id set, one combined query for every reference.
        with django_assert_num_queries(2):
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())

    def test_an_empty_org_costs_one_query(self, db, django_assert_num_queries):
        """No secrets means nothing can reference them, so the union never runs."""
        empty = Organization.objects.create(name="Org SecretUsageService NoQueries")

        with django_assert_num_queries(1):
            assert (
                secret_usage_service.counts(org_id=empty.id, effective=_all_readable())
                == {}
            )


@pytest.mark.django_db
class TestCountsDedupInSql:
    """Dedup moved from a Python set into UNION's DISTINCT, so each collapsing rule
    is a new code path even where summary() already asserted the same outcome."""

    def test_two_configs_of_one_type_sharing_a_name_count_once(self, org, secret):
        realtime_model = RealtimeModel.objects.create(name="rt-sql-dupe", org=org)
        for _ in range(2):
            RealtimeConfig.objects.create(
                custom_name="same name",
                realtime_model=realtime_model,
                org=org,
                api_key_secret=secret,
            )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 1
        )

    def test_different_config_types_sharing_a_name_count_separately(self, org, secret):
        """The type in the key is what keeps the four models of the category
        apart; without it these two resources would count as one."""
        LLMConfig.objects.create(
            custom_name="prod",
            model=LLMModel.objects.create(
                name="gpt-4o-sql-cross", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )
        EmbeddingConfig.objects.create(
            custom_name="prod",
            model=EmbeddingModel.objects.create(name="embed-sql-cross", org=org),
            org=org,
            api_key_secret=secret,
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 2
        )

    def test_two_tool_types_sharing_a_name_count_separately(self, org, secret):
        """The tools category folds two models the same way, and McpTool does not
        constrain its name at all — so it is exposed to the same collision."""
        McpTool.objects.create(
            name="shared tool",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )
        python_code = PythonCode.objects.create(code=DECLARING_CODE)
        python_code.secrets.set([secret])
        PythonCodeTool.objects.create(
            name="shared tool", org=org, python_code=python_code
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 2
        )

    def test_two_different_sources_in_one_flow_count_once(self, org, secret):
        """Cross-source, not just cross-row: a PythonNode and a classification
        decision table are separate registry entries and separate union branches, so
        collapsing them relies on the key being the graph rather than the node."""
        graph = Graph.objects.create(name="Cross source flow", org=org)
        node_code = PythonCode.objects.create(code=DECLARING_CODE)
        node_code.secrets.set([secret])
        PythonNode.objects.create(graph=graph, node_name="route", python_code=node_code)
        table_code = PythonCode.objects.create(code=DECLARING_CODE)
        table_code.secrets.set([secret])
        ClassificationDecisionTableNode.objects.create(
            graph=graph, node_name="classify", pre_python_code=table_code
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 1
        )

    def test_a_config_and_a_tool_sharing_a_name_count_separately(self, org, secret):
        """The other direction: the prefix must not over-collapse across categories."""
        LLMConfig.objects.create(
            custom_name="shared",
            model=LLMModel.objects.create(
                name="gpt-4o-sql-sep", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )
        McpTool.objects.create(
            name="shared",
            transport="https://example.com/sse",
            tool_name="search",
            org=org,
            auth_secret=secret,
        )

        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 2
        )


@pytest.mark.django_db
class TestProviderSpecificRealtimeConfigUsage:
    """A secret used only by an OpenAIRealtimeConfig must land in readable or hidden, never silently as zero."""

    # OpenAIRealtimeConfig.api_key_secret was unregistered until this task: it used to
    # report {"readable": 0, "hidden": 0}, which the frontend renders as "Not used"
    # even though the FK is on_delete=SET_NULL and deleting the secret would silently
    # break the config. This is the one behavioural check for the four
    # newly-registered realtime FKs; the other three are covered by
    # test_secret_usage_source_coverage.py rather than duplicated here.

    @staticmethod
    def _effective(*, can_read_llm_configs: bool) -> EffectivePermissions:
        by_resource = (
            {ResourceType.LLM_CONFIGS.value: int(Permission.READ)}
            if can_read_llm_configs
            else {}
        )
        return EffectivePermissions(
            is_superadmin=False, role=None, by_resource=by_resource
        )

    def test_readable_for_a_caller_with_llm_configs_read(self, org, secret):
        OpenAIRealtimeConfig.objects.create(
            custom_name="voice cfg", org=org, api_key_secret=secret
        )

        counts = secret_usage_service.count_for(
            secret=secret, effective=self._effective(can_read_llm_configs=True)
        )

        assert counts.readable == 1
        assert counts.hidden == 0

    def test_hidden_for_a_caller_without_llm_configs_read(self, org, secret):
        OpenAIRealtimeConfig.objects.create(
            custom_name="voice cfg", org=org, api_key_secret=secret
        )

        counts = secret_usage_service.count_for(
            secret=secret, effective=self._effective(can_read_llm_configs=False)
        )

        assert counts.readable == 0
        assert counts.hidden == 1
