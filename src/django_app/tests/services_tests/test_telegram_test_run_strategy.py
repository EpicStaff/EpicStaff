import pytest
from django.utils import timezone

from src.shared.models import trigger_config_id
from tables.exceptions import InvalidTestRunPayloadError
from tables.models import Graph, WebhookTrigger
from tables.models.graph_models import TelegramTriggerNode, TelegramTriggerNodeField
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.trigger_test_run.telegram_trigger_strategy import (
    TelegramTriggerTestRunStrategy,
)


@pytest.fixture
def telegram_node(default_org, mock_telegram_service):
    graph = Graph.objects.create(name="telegram-test-run-strategy", org=default_org)
    return TelegramTriggerNode.objects.create(graph=graph, node_name="Bot")


@pytest.fixture
def node_with_fields(telegram_node):
    for parent, field_name in (
        ("message", "text"),
        ("message", "chat"),
        ("callback_query", "data"),
    ):
        TelegramTriggerNodeField.objects.create(
            telegram_trigger_node=telegram_node,
            parent=parent,
            field_name=field_name,
            variable_path=f"variables.{field_name}",
        )
    return telegram_node


def _messages(node, payload) -> list[str]:
    with pytest.raises(InvalidTestRunPayloadError) as raised:
        TelegramTriggerTestRunStrategy().validate_payload(node, payload)
    return raised.value.detail["payload"]


def _offending_keys(messages: list[str]) -> list[str]:
    """The quoted payload key each refusal names, in the order reported."""
    return [message.split("'")[1] for message in messages]


@pytest.mark.django_db
class TestTelegramPayloadValidation:
    def test_node_with_only_soft_deleted_fields_refuses_even_an_empty_payload(
        self, telegram_node
    ):
        TelegramTriggerNodeField.objects.create(
            telegram_trigger_node=telegram_node,
            parent="message",
            field_name="text",
            variable_path="variables.text",
            active=False,
            soft_deleted_at=timezone.now(),
        )

        assert len(_messages(telegram_node, {})) == 1

    @pytest.mark.parametrize(
        "payload, offending_keys",
        [
            ({"edited_message": {"text": "x"}}, ["edited_message"]),
            ({"message": None}, ["message"]),
            ({"callback_query": {"text": "a field of another parent"}}, ["callback_query.text"]),
            ({"update_id": 1, "edited_message": {"text": "x"}}, ["edited_message"]),
            (
                {
                    "message": {"text": "ok", "photo": [], "sticker": {}},
                    "edited_message": {},
                    "callback_query": 7,
                },
                ["message.photo", "message.sticker", "edited_message", "callback_query"],
            ),
        ],
        ids=[
            "unselected-parent",
            "non-object-parent",
            "field-of-another-parent",
            "update-id-does-not-hide-unknown-parent",
            "every-error-in-one-raise",
        ],
    )
    def test_refuses_keys_outside_the_selection(self, node_with_fields, payload, offending_keys):
        assert _offending_keys(_messages(node_with_fields, payload)) == offending_keys

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"message": {"text": None, "chat": "values are never inspected"}},
            {"message": {"text": "hi", "chat": {"id": 1}}, "callback_query": {"data": "x"}},
            {"update_id": {"nested": ["values are never inspected"]}, "message": {"text": "hi"}},
        ],
        ids=["empty", "any-values", "all-fields", "update-envelope-key"],
    )
    def test_accepts_payloads_within_the_selection(self, node_with_fields, payload):
        TelegramTriggerTestRunStrategy().validate_payload(node_with_fields, payload)

    def test_soft_deleted_field_is_not_selected(self, node_with_fields):
        TelegramTriggerNodeField.objects.filter(
            telegram_trigger_node=node_with_fields, field_name="chat"
        ).update(active=False, soft_deleted_at=timezone.now())

        assert _offending_keys(_messages(node_with_fields, {"message": {"chat": {"id": 1}}})) == [
            "message.chat"
        ]


@pytest.mark.django_db
class TestTelegramRunInputs:
    def test_run_inputs_match_what_the_real_inbound_handler_passes(
        self, default_org, node_with_fields, mocker
    ):
        # The strategy mirrors `handle_telegram_trigger`; renaming the run variable
        # or changing the trigger in only one of them must fail here.
        node_with_fields.webhook_trigger = WebhookTrigger.objects.create(
            path="telegram-strategy-handler-link",
            org=default_org,
        )
        node_with_fields.save()
        telegram_trigger_service = TelegramTriggerService()
        run_session = mocker.patch.object(
            telegram_trigger_service.session_manager_service, "run_session"
        )
        payload = {"update_id": 5, "message": {"text": "hi", "chat": {"id": 77}}}
        strategy = TelegramTriggerTestRunStrategy()

        telegram_trigger_service.handle_telegram_trigger(
            path="telegram-strategy-handler-link",
            payload=payload,
            config_id=trigger_config_id(default_org.id, "telegram-strategy-handler-link"),
        )

        run_session.assert_called_once()
        handler_kwargs = run_session.call_args.kwargs
        assert handler_kwargs["graph_id"] == node_with_fields.graph_id
        assert handler_kwargs["variables"] == strategy.build_variables(payload)
        assert handler_kwargs["trigger"] == strategy.build_trigger(node_with_fields, payload)
