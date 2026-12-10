"""Each usage source reports its resource and filters by the resource's org.

Sources are looked up from USAGE_SOURCES rather than constructed locally: the
registry derives half its entries from PYTHON_CODE_SITES, so a wrong secret_path or
org_path is a live failure mode. Sources the aggregation tests and the usage API
tests already reach (LLM config, MCP tool, python node, telegram node, decision
table) are not repeated here.
"""

import pytest

from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from rbac.models import Organization
from tables.models import (
    PythonCode,
    PythonCodeTool,
    RealtimeConfig,
    RealtimeTranscriptionConfig,
)
from tables.models.graph_models import (
    Graph,
    PythonNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.llm_models import RealtimeModel, RealtimeTranscriptionModel
from tables.models.webhook_models import (
    RealtimeChannel,
    TwilioChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service
from tables.services.secrets.python_code_sites import NODE_TYPE_WEBHOOK_TRIGGER
from tables.services.secrets.usage_sources import (
    CATEGORY_CHANNELS,
    CATEGORY_LLM_CONFIGS,
    CATEGORY_TOOLS,
    HITS_ASSEMBLERS,
    READABLE_ALWAYS,
    SHAPE_PROJECTIONS,
    USAGE_SOURCES,
)

DECLARING_CODE = 'def main(**kwargs):\n    return get_secret("USAGE_KEY")\n'


def _source(model):
    matches = [source for source in USAGE_SOURCES if source.model is model]
    assert len(matches) == 1, f"expected one registry source for {model.__name__}"
    return matches[0]


def _hits(*, model, org, secret):
    """One source's hits, through the same projection and assembler the service uses."""
    source = _source(model)
    shape = source.detail_shape
    rows = getattr(source, SHAPE_PROJECTIONS[shape])(
        org_id=org.id, secret_ids={secret.pk}, readability=READABLE_ALWAYS
    )
    return HITS_ASSEMBLERS[shape](rows=rows)


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretUsageSources")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org SecretUsageSources Other")


@pytest.fixture
def secret(org):
    return secret_service.create(text="sk-usage-1", org=org, name="USAGE_KEY")


def _declared_code(secret):
    python_code = PythonCode.objects.create(code=DECLARING_CODE)
    python_code.secrets.set([secret])
    return python_code


def _llm_config(org, secret):
    LLMConfig.objects.create(
        custom_name="cfg",
        model=LLMModel.objects.create(name="gpt-4o-usage", llm_provider=None, org=org),
        org=org,
        api_key_secret=secret,
    )


def _embedding_config(org, secret):
    EmbeddingConfig.objects.create(
        custom_name="cfg",
        model=EmbeddingModel.objects.create(name="embed-usage", org=org),
        org=org,
        api_key_secret=secret,
    )


def _realtime_config(org, secret):
    RealtimeConfig.objects.create(
        custom_name="cfg",
        realtime_model=RealtimeModel.objects.create(name="rt-usage", org=org),
        org=org,
        api_key_secret=secret,
    )


def _realtime_transcription_config(org, secret):
    RealtimeTranscriptionConfig.objects.create(
        custom_name="cfg",
        realtime_transcription_model=RealtimeTranscriptionModel.objects.create(
            name="rtt-usage", org=org
        ),
        org=org,
        api_key_secret=secret,
    )


def _twilio_channel(org, secret):
    TwilioChannel.objects.create(
        channel=RealtimeChannel.objects.create(name="cfg", org=org),
        account_sid="ACusage",
        auth_token_secret=secret,
    )


def _trigger_auth(org, secret):
    WebhookTriggerAuth.objects.create(
        trigger=WebhookTrigger.objects.create(path="cfg", org=org),
        kind=WebhookTriggerAuthKind.WEBHOOK,
        secret=secret,
    )


def _telegram_node(org, secret):
    TelegramTriggerNode.objects.create(
        node_name="notify",
        graph=Graph.objects.create(name="cfg", org=org),
        telegram_bot_api_key_secret=secret,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "model, build, category",
    [
        pytest.param(LLMConfig, _llm_config, CATEGORY_LLM_CONFIGS, id="llm-config"),
        pytest.param(EmbeddingConfig, _embedding_config, CATEGORY_LLM_CONFIGS, id="embedding-config"),
        pytest.param(RealtimeConfig, _realtime_config, CATEGORY_LLM_CONFIGS, id="realtime-config"),
        pytest.param(
            RealtimeTranscriptionConfig,
            _realtime_transcription_config,
            CATEGORY_LLM_CONFIGS,
            id="realtime-transcription-config",
        ),
        pytest.param(TwilioChannel, _twilio_channel, CATEGORY_CHANNELS, id="twilio-channel-by-parent-name"),
        pytest.param(WebhookTriggerAuth, _trigger_auth, CATEGORY_CHANNELS, id="trigger-auth-by-path"),
    ],
)
def test_source_reports_its_resource_by_name(org, secret, model, build, category):
    build(org, secret)

    hits = _hits(model=model, org=org, secret=secret)

    assert [(hit.category, hit.resource_name) for hit in hits] == [(category, "cfg")]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "model, build",
    [
        pytest.param(LLMConfig, _llm_config, id="llm-config"),
        pytest.param(TelegramTriggerNode, _telegram_node, id="flow-node"),
        pytest.param(TwilioChannel, _twilio_channel, id="twilio-channel"),
        pytest.param(WebhookTriggerAuth, _trigger_auth, id="trigger-auth"),
    ],
)
def test_a_resource_in_another_org_is_not_reported(org, other_org, secret, model, build):
    """Scoping is on the resource too, not only the secret."""
    build(other_org, secret)

    assert _hits(model=model, org=org, secret=secret) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "code, declared, reported",
    [
        pytest.param(DECLARING_CODE, False, 0, id="named-in-code-but-not-declared"),
        pytest.param("def main(**kwargs):\n    return 1\n", True, 1, id="declared-but-not-referenced"),
    ],
)
def test_usage_means_declared_not_named_in_code(org, secret, code, declared, reported):
    """Over-reporting is the safe direction for a deletion guard."""
    python_code = PythonCode.objects.create(code=code)
    if declared:
        python_code.secrets.set([secret])
    PythonNode.objects.create(
        graph=Graph.objects.create(name="Python flow", org=org),
        node_name="node",
        python_code=python_code,
    )

    assert len(_hits(model=PythonNode, org=org, secret=secret)) == reported


@pytest.mark.django_db
def test_webhook_trigger_node_is_reported_as_a_flow_node(org, secret):
    graph = Graph.objects.create(name="Webhook flow", org=org)
    WebhookTriggerNode.objects.create(
        graph=graph, node_name="on_hook", python_code=_declared_code(secret)
    )

    hits = _hits(model=WebhookTriggerNode, org=org, secret=secret)

    assert [(hit.resource_id, hit.node_name, hit.node_type) for hit in hits] == [
        (graph.pk, "on_hook", NODE_TYPE_WEBHOOK_TRIGGER)
    ]


@pytest.mark.django_db
def test_built_in_tool_counts_for_the_querying_org(org, secret):
    """Built-ins are global (org=NULL) but resolve the querying org's secret at run
    time, so deleting it really would break this org's use of them."""
    PythonCodeTool.objects.create(
        name="Built-in fetcher",
        description="built in",
        org=None,
        built_in=True,
        python_code=_declared_code(secret),
    )

    hits = _hits(model=PythonCodeTool, org=org, secret=secret)

    assert [(hit.category, hit.resource_name) for hit in hits] == [
        (CATEGORY_TOOLS, "Built-in fetcher")
    ]
