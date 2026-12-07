from dataclasses import replace

import pytest

from src.shared.models import trigger_config_id
from tables.models import Graph, PythonCode, WebhookTrigger
from tables.models.graph_models import WebhookTriggerNode
from tables.models.session_models import SessionTrigger
from tables.services.trigger_test_run.webhook_trigger_strategy import (
    WebhookTriggerTestRunStrategy,
)
from tables.services.webhook_trigger_service import WebhookTriggerService


@pytest.mark.django_db
def test_test_run_starts_the_session_the_real_inbound_handler_starts(default_org, mocker):
    # The strategy mirrors `handle_webhook_trigger`; renaming the run variable
    # or changing the trigger in only one of them must fail here.
    graph = Graph.objects.create(name="webhook-test-run-strategy", org=default_org)
    webhook_node = WebhookTriggerNode.objects.create(
        graph=graph,
        node_name="Hook",
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        webhook_trigger=WebhookTrigger.objects.create(
            path="strategy-handler-link", org=default_org
        ),
    )
    webhook_trigger_service = WebhookTriggerService()
    # Starting a session publishes to Redis; only its inputs are under test.
    run_session = mocker.patch.object(
        webhook_trigger_service.session_manager_service, "run_session"
    )
    payload = {"order": 1, "items": [{"sku": "A-1"}]}
    strategy = WebhookTriggerTestRunStrategy()
    config_id = trigger_config_id(default_org.id, "strategy-handler-link")

    webhook_trigger_service.handle_webhook_trigger(
        path="strategy-handler-link", payload=payload, config_id=config_id
    )

    handler_kwargs = run_session.call_args.kwargs
    assert handler_kwargs["graph_id"] == graph.id
    assert handler_kwargs["variables"] == {"trigger_payload": payload}
    assert strategy.build_variables(payload) == {"trigger_payload": payload}
    handler_trigger = handler_kwargs["trigger"]
    assert handler_trigger.trigger_type == SessionTrigger.TriggerType.WEBHOOK
    assert handler_trigger.webhook_trigger_node_id == webhook_node.id
    assert handler_trigger.node_name == "Hook"
    assert handler_trigger.extra == {"path": "strategy-handler-link", "config_id": config_id}
    # A test run does not come through the webhook service, so only the config id differs.
    test_run_trigger = strategy.build_trigger(webhook_node, payload)
    assert handler_trigger == replace(
        test_run_trigger, extra={**test_run_trigger.extra, "config_id": config_id}
    )
