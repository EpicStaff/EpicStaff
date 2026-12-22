"""Aggregation: how the sources become the two surfaces.

The load-bearing property is that counts() and summary() agree — usage_count on
the list must always equal the detail endpoint's total for the same secret, or the
table chip and the dialog headline contradict each other. They now reach that answer
by different routes (one union query vs. a full UsageHit sweep), so the agreement
tests below are what hold the two dedup rules together.
"""

import pytest

from tables.models import PythonCode
from realtime.models import (
    ElevenLabsRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeChannel,
    TwilioChannel,
)
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonNode,
    TelegramTriggerNode,
)
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from rbac.access.effective import EffectivePermissions
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service
from tables.services.secrets.usage_service import secret_usage_service
from tools.models import McpTool, PythonCodeTool

DECLARING_CODE = 'def main(**kwargs):\n    return get_secret("USAGE_KEY")\n'


def _all_readable():
    """An EffectivePermissions that can read every resource type."""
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

@pytest.mark.django_db
class TestScopedCounts:
    """Answering for one secret must not cost the whole org.

    The list endpoint renders every secret and wants the batch; retrieve and create
    render one. Both go through counts() with a different id set rather than through
    two implementations that have to agree.
    """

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

    @pytest.mark.parametrize(
        "create_namesake",
        [
            pytest.param(
                lambda org, secret: ElevenLabsRealtimeConfig.objects.create(
                    custom_name="same name", org=org, api_key_secret=secret
                ).pk,
                id="voice-config",
            ),
            pytest.param(
                lambda org, secret: TwilioChannel.objects.create(
                    channel=RealtimeChannel.objects.create(name="same name", org=org),
                    account_sid="ACnamesake",
                    auth_token_secret=secret,
                ).channel_id,
                id="twilio-channel",
            ),
        ],
    )
    def test_two_namesakes_of_one_type_are_two_usages(self, org, secret, create_namesake):
        """Voice configs and Twilio channels have no unique name, so two of them may
        share one. Each is a resource the secret's deletion would break: each gets its
        own item, told apart by its id, and each is counted."""
        expected_ids = sorted(create_namesake(org, secret) for _ in range(2))

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["readable_total"] == 2
        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 2
        )
        assert secret_usage_service.totals(org_id=org.id, secret_ids={secret.pk}) == {
            secret.pk: 2
        }
        items = [item for category in summary["categories"] for item in category["items"]]
        assert sorted(item["id"] for item in items) == expected_ids
        assert {item["name"] for item in items} == {"same name"}

    def test_one_voice_config_using_the_secret_for_both_keys_is_two_usages(
        self, org, secret
    ):
        """The realtime key and the transcription key are two settings of one config;
        the dialog lists both, each pointing at the same config."""
        config = OpenAIRealtimeConfig.objects.create(
            custom_name="voice cfg",
            org=org,
            api_key_secret=secret,
            transcription_api_key_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"] == [
            {"id": config.pk, "name": "voice cfg", "type": "openai_realtime_config"},
            {
                "id": config.pk,
                "name": "voice cfg",
                "type": "openai_realtime_transcription_config",
            },
        ]
        assert summary["readable_total"] == 2
        assert secret_usage_service.totals(org_id=org.id, secret_ids={secret.pk}) == {
            secret.pk: 2
        }

    def test_webhook_trigger_auth_is_identified_by_its_trigger(self, org, secret):
        """The client opens a webhook's auth through its trigger. The trigger's id is
        set far from the auth row's own, so the two cannot match by accident."""
        trigger = WebhookTrigger.objects.create(pk=987_654, path="hook", org=org)
        WebhookTriggerAuth.objects.create(
            trigger=trigger, kind=WebhookTriggerAuthKind.WEBHOOK, secret=secret
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"] == [
            {"id": 987_654, "name": "hook", "type": "webhook_trigger_auth"}
        ]

    def test_different_config_types_sharing_a_name_report_separately(self, org, secret):
        """Four models fold into the one llm_configs category and per-model
        uniqueness cannot prevent a collision across them, so the type is what
        keeps two genuinely different resources from reporting as one."""
        llm_config = LLMConfig.objects.create(
            custom_name="prod",
            model=LLMModel.objects.create(
                name="gpt-4o-cross", llm_provider=None, org=org
            ),
            org=org,
            api_key_secret=secret,
        )
        embedding_config = EmbeddingConfig.objects.create(
            custom_name="prod",
            model=EmbeddingModel.objects.create(name="embed-cross", org=org),
            org=org,
            api_key_secret=secret,
        )

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())

        assert summary["categories"][0]["items"] == [
            {"id": embedding_config.pk, "name": "prod", "type": "embedding_config"},
            {"id": llm_config.pk, "name": "prod", "type": "llm_config"},
        ]
        assert summary["readable_total"] == 2
        assert (
            secret_usage_service.counts(org_id=org.id, effective=_all_readable())[
                secret.pk
            ].readable
            == 2
        )


@pytest.mark.django_db
class TestSummaryIsDeterministic:
    """A UNION guarantees no row order, so the payload must be sorted explicitly.

    Before the union, hits arrived in registry order and the items inherited it. Now
    ordering has to be imposed, or the same secret's dialog reorders between refreshes.
    """

    def test_flows_and_named_items_come_back_sorted_by_name(self, org, secret):
        graph_b = Graph.objects.create(name="B flow", org=org)
        graph_a = Graph.objects.create(name="A flow", org=org)
        for graph in (graph_b, graph_a):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            PythonNode.objects.create(
                graph=graph, node_name="n", python_code=python_code
            )
        tools = {
            name: McpTool.objects.create(
                name=name,
                transport="https://example.com/sse",
                tool_name="search",
                org=org,
                auth_secret=secret,
            )
            for name in ("z tool", "a tool")
        }

        summary = secret_usage_service.summary(secret=secret, effective=_all_readable())
        by_key = {
            category["key"]: category["items"] for category in summary["categories"]
        }

        assert [flow["name"] for flow in by_key["flows"]] == ["A flow", "B flow"]
        assert by_key["tools"] == [
            {"id": tools["a tool"].pk, "name": "a tool", "type": "mcp_tool"},
            {"id": tools["z tool"].pk, "name": "z tool", "type": "mcp_tool"},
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


@pytest.mark.django_db
class TestCountsDedupInSql:
    """Dedup moved from a Python set into UNION's DISTINCT, so each collapsing rule
    is a new code path even where summary() already asserted the same outcome."""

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
@pytest.mark.parametrize(
    "can_read_llm_configs, expected",
    [(True, (1, 0)), (False, (0, 1))],
    ids=["readable", "hidden"],
)
def test_a_provider_specific_realtime_config_is_never_reported_as_unused(
    org, secret, can_read_llm_configs, expected
):
    """The FK is on_delete=SET_NULL, so a zero here would let the secret be deleted
    while it silently breaks the config."""
    OpenAIRealtimeConfig.objects.create(
        custom_name="voice cfg", org=org, api_key_secret=secret
    )
    by_resource = (
        {ResourceType.LLM_CONFIGS.value: int(Permission.READ)}
        if can_read_llm_configs
        else {}
    )

    counts = secret_usage_service.count_for(
        secret=secret,
        effective=EffectivePermissions(
            is_superadmin=False, role=None, by_resource=by_resource
        ),
    )

    assert (counts.readable, counts.hidden) == expected


@pytest.mark.django_db
class TestMarkerTotalsOfBinnedSecrets:
    """The Recycle Bin's "Used by" counts the configs a restore would reconnect.

    A marker names its secret, so it reconnects only while the binned secret can get its
    name back: no live secret holds the name. A live namesake owns the markers instead,
    and two binned namesakes both claim them, as either could be restored first.
    """

    @pytest.fixture
    def marker_configs(self, org):
        """Two configs naming USAGE_KEY by marker, in each kind of config and field."""
        LLMConfig.objects.create(
            custom_name="header cfg",
            model=LLMModel.objects.create(name="gpt-4o-marker", llm_provider=None, org=org),
            org=org,
            extra_headers={"X-Auth": "Bearer epicstaff_secret(USAGE_KEY)"},
        )
        EmbeddingConfig.objects.create(
            custom_name="connection cfg",
            model=EmbeddingModel.objects.create(name="embed-marker", org=org),
            org=org,
            connection={"api_base": "https://x.example.com/epicstaff_secret(USAGE_KEY)"},
        )

    def test_a_binned_secret_without_a_live_namesake_counts_its_markers(
        self, org, secret, marker_configs
    ):
        secret.delete()

        assert secret_usage_service.totals(org_id=org.id, secret_ids={secret.pk}) == {
            secret.pk: 2
        }

    def test_a_live_namesake_takes_the_markers_from_a_binned_secret(
        self, org, secret, marker_configs
    ):
        secret.delete()
        live = secret_service.create(text="sk-live", org=org, name="USAGE_KEY")

        assert secret_usage_service.totals(
            org_id=org.id, secret_ids={secret.pk, live.pk}
        ) == {secret.pk: 0, live.pk: 2}
        # Asked about alone, the binned one still yields to the live namesake.
        assert secret_usage_service.totals(org_id=org.id, secret_ids={secret.pk}) == {
            secret.pk: 0
        }

    def test_two_binned_namesakes_both_count_the_markers(self, org, secret, marker_configs):
        secret.delete()
        second = secret_service.create(text="sk-second", org=org, name="USAGE_KEY")
        second.delete()

        assert secret_usage_service.totals(
            org_id=org.id, secret_ids={secret.pk, second.pk}
        ) == {secret.pk: 2, second.pk: 2}
