"""Service-layer readers of Secret FKs hand the decrypted value to the external API."""

import pytest

from ai_models.models import LLMConfig, Provider
from tables.models.graph_models import Graph, TelegramTriggerNode
from rbac.models import Organization
from tables.services.telegram_trigger_service import TelegramTriggerService


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretCallSites")


@pytest.fixture
def fresh_telegram_service():
    """TelegramTriggerService is a SingletonMeta, so a cached instance from an
    earlier construction would silently keep its original dependencies. Drop it
    so each test gets a service built with its own stubs."""
    from utils.singleton_meta import SingletonMeta

    previous = SingletonMeta._instances.get(TelegramTriggerService)

    def _build(**kwargs):
        SingletonMeta._instances.pop(TelegramTriggerService, None)
        return TelegramTriggerService(**kwargs)

    yield _build

    # Restore, not just clear: other tests call TelegramTriggerService() with no
    # arguments and rely on an already-cached instance being there.
    if previous is None:
        SingletonMeta._instances.pop(TelegramTriggerService, None)
    else:
        SingletonMeta._instances[TelegramTriggerService] = previous


@pytest.mark.django_db
class TestTelegramRegistrationReadsSecret:
    def test_registration_sends_the_decrypted_key_to_telegram(
        self, org, monkeypatch, fresh_telegram_service, server_with_public_https
    ):
        from types import SimpleNamespace

        from tables.models.webhook_models import (
            WebhookTrigger,
            WebhookTriggerAuthKind,
        )
        from tables.services.secrets import secret_service
        from tables.services.webhook_trigger_service import WebhookTriggerService

        graph = Graph.objects.create(name="telegram-with-secret", org=org)
        webhook_trigger = WebhookTrigger.objects.create(
            path="telegram-secret-path",
            org=org,
        )
        # register_telegram_trigger requires a user-configured
        # WebhookTriggerAuth (kind=telegram) -- the secret behind the
        # `X-Telegram-Bot-Api-Secret-Token` header -- distinct from the bot
        # API key asserted on below.
        WebhookTriggerService().set_trigger_auth_secret(
            webhook_trigger,
            secret=secret_service.create(
                text="telegram-secret-token-xxxxxxxxxx",
                org=org,
                name="telegram-secret-path-secret",
            ),
            kind=WebhookTriggerAuthKind.TELEGRAM,
        )
        node = TelegramTriggerNode.objects.create(
            graph=graph,
            node_name="telegram_with_secret",
            webhook_trigger=webhook_trigger,
            telegram_bot_api_key_secret=secret_service.create(
                text="bot-token-zzz9", org=org, name="telegram-registration-key"
            ),
        )

        service = fresh_telegram_service(
            session_manager_service=SimpleNamespace(),
            webhook_trigger_service=SimpleNamespace(
                # register_telegram_trigger's WebhookTriggerAuth post_save
                # signal pushes the credential before calling Telegram --
                # needs this on the stub too.
                register_webhooks=lambda: True,
            ),
        )

        seen = {}

        def fake_call(method, api_key, endpoint, params=None, single_attempt=False):
            seen.update(
                method=method, api_key=api_key, endpoint=endpoint, params=params
            )
            return {"ok": True}

        monkeypatch.setattr(service, "_call_telegram_api", fake_call)

        service.register_telegram_trigger(telegram_trigger_instance=node)

        assert seen["endpoint"] == "setWebhook"
        assert (
            seen["api_key"] == "bot-token-zzz9"
        ), "Telegram was handed something other than the decrypted bot token"


@pytest.mark.django_db
class TestLiteLLMClientSendsTheResolvedKey:
    @pytest.mark.parametrize("api_key", ["sk-litellm-resolved", None])
    def test_litellm_client_sends_the_resolved_key_and_nothing_when_there_is_none(self, org, monkeypatch, api_key):
        import asyncio

        from ai_models.models import LLMModel
        from tables.services.llm_clients import get_llm_client, litellm_client
        from tables.services.secrets import secret_service

        provider, _ = Provider.objects.get_or_create(name="openai")
        model = LLMModel.objects.create(name="gpt-4o-lite-test", llm_provider=provider)
        secret = (
            secret_service.create(text=api_key, org=org, name="litellm-key") if api_key else None
        )
        config = LLMConfig.objects.create(
            custom_name="lite-test", model=model, org=org, api_key_secret=secret
        )
        client = get_llm_client(config, principal=None)
        sent = {}

        class _Sent(Exception):
            pass

        async def acompletion(**kwargs):
            sent.update(kwargs)
            raise _Sent

        monkeypatch.setattr(litellm_client.litellm, "acompletion", acompletion)

        async def call_the_llm():
            with pytest.raises(_Sent):
                async for _ in client.stream_completion(
                    messages=[{"role": "user", "content": "hi"}], tools=[]
                ):
                    pass

        asyncio.run(call_the_llm())

        if api_key:
            assert sent["api_key"] == api_key
        else:
            assert "api_key" not in sent
