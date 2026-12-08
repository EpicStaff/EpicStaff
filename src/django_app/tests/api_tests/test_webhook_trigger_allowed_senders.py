"""A webhook trigger's allowed senders through the trigger API, and the config the webhook
service is sent for them.

The validation rules live in the serializer and `webhook_allowed_senders`, so they are
tested here through the endpoint, their only interface.
"""

import time

import pytest
from django.urls import reverse
from src.shared.models import TRIGGER_CONFIG_CHANNEL, WebhookConfigData

from tables.models.webhook_models import (
    WebhookSourceMode,
    WebhookTrigger,
)
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.error_envelope import error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

TRIGGERS_URL = reverse("webhooktrigger-list")
TELEGRAM_RANGES = ["149.154.160.0/20", "91.108.4.0/22"]
FIFTY_ADDRESSES = [f"10.0.0.{host}" for host in range(1, 51)]


def _detail_url(trigger: WebhookTrigger) -> str:
    return reverse("webhooktrigger-detail", args=[trigger.id])


def _trigger(org, path: str = "hook", **fields) -> WebhookTrigger:
    return WebhookTrigger.objects.create(path=path, org=org, **fields)


def _create_list_trigger(client, entries: list):
    return client.post(
        TRIGGERS_URL,
        {
            "path": "hook",
            "source_mode": "list",
            "allowed_source_cidrs": entries,
        },
        format="json",
    )


def _published_configs(redis_client_mock) -> dict[str, dict]:
    """The sender fields of each trigger in the last config set sent, by trigger path."""
    messages = [
        call.kwargs["message"]
        for call in redis_client_mock.publish.call_args_list
        if call.kwargs.get("channel") == TRIGGER_CONFIG_CHANNEL
    ]
    assert messages, "the webhook service was sent no config set"
    config_set = WebhookConfigData.model_validate_json(messages[-1])
    return {
        config.path: {
            "source_mode": config.source_mode,
            "allowed_source_cidrs": [str(network) for network in config.allowed_source_cidrs],
        }
        for config in config_set.triggers
    }


@pytest.mark.django_db
class TestAllowedSendersOnCreate:
    @pytest.mark.parametrize(
        ("entries", "stored"),
        [
            (
                [
                    "10.1.2.3/8",
                    " 2001:DB8::1 ",
                    "preset:Telegram",
                    "10.0.0.0/8",
                    "203.0.113.7",
                    "preset:telegram",
                ],
                ["10.0.0.0/8", "2001:db8::1/128", "preset:telegram", "203.0.113.7/32"],
            ),
            (["::ffff:203.0.113.0/120", "203.0.113.0/24"], ["203.0.113.0/24"]),
            (["fe80::1%eth0/64", "fe80::/64"], ["fe80::/64"]),
            (FIFTY_ADDRESSES * 4, [f"{address}/32" for address in FIFTY_ADDRESSES]),
        ],
        ids=["normalised-and-deduplicated", "ipv4-mapped", "ipv6-zone", "duplicates-not-counted"],
    )
    def test_list_entries_are_stored_normalised_and_without_duplicates(
        self, auth_client, entries, stored
    ):
        response = _create_list_trigger(auth_client, entries)

        assert response.status_code == 201, response.json()
        assert response.json()["allowed_source_cidrs"] == stored
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).allowed_source_cidrs == stored

    @pytest.mark.parametrize(
        "fields",
        [
            {"source_mode": "list"},
            {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.300", "10.0.0.0/8"]},
            {"source_mode": "list", "allowed_source_cidrs": ["preset:slack"]},
            {"source_mode": "list", "allowed_source_cidrs": [*FIFTY_ADDRESSES, "10.0.0.51"]},
            {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.0/8", "0.0.0.0/0"]},
            {"source_mode": "list", "allowed_source_cidrs": ["::/0"]},
            {"source_mode": "list", "allowed_source_cidrs": ["::ffff:0:0/96"]},
            {"source_mode": "list", "allowed_source_cidrs": ["::ffff:0:0/95"]},
            {"source_mode": "any", "allowed_source_cidrs": ["10.0.0.0/8"]},
        ],
        ids=[
            "list-without-entries",
            "invalid-entry",
            "unknown-preset",
            "fifty-one-entries",
            "every-ipv4-address",
            "every-ipv6-address",
            "every-ipv4-mapped-address",
            "partly-ipv4-mapped-range",
            "entries-with-any",
        ],
    )
    def test_refused_allowed_senders_are_a_400_and_store_nothing(self, auth_client, fields):
        response = auth_client.post(TRIGGERS_URL, {"path": "hook", **fields}, format="json")

        assert response.status_code == 400
        assert error_text(response.json()).startswith("allowed_source_cidrs")
        assert not WebhookTrigger.objects.exists()

    def test_a_huge_list_is_refused_by_its_length_without_reading_the_entries(self, auth_client):
        entries = [
            f"10.{index // 65536}.{index // 256 % 256}.{index % 256}" for index in range(40_000)
        ]

        started = time.perf_counter()
        response = _create_list_trigger(auth_client, entries)
        elapsed = time.perf_counter() - started

        assert response.status_code == 400
        assert error_text(response.json()).startswith("allowed_source_cidrs")
        # Parsing and de-duplicating these took 19 seconds before the length limit.
        assert elapsed < 3.0
        assert not WebhookTrigger.objects.exists()


@pytest.mark.django_db
class TestAllowedSendersOnUpdate:
    def test_switching_to_list_stores_the_entries(self, auth_client, default_org):
        trigger = _trigger(default_org)

        response = auth_client.patch(
            _detail_url(trigger),
            {"source_mode": "list", "allowed_source_cidrs": ["203.0.113.0/24"]},
            format="json",
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("list", ["203.0.113.0/24"])

    @pytest.mark.parametrize(
        "body",
        [{"source_mode": "list"}, {"allowed_source_cidrs": ["10.0.0.0/8"]}],
        ids=["list-without-entries", "entries-while-in-any-mode"],
    )
    def test_a_partial_update_is_checked_against_the_stored_mode(
        self, auth_client, default_org, body
    ):
        trigger = _trigger(default_org)

        response = auth_client.patch(_detail_url(trigger), body, format="json")

        assert response.status_code == 400
        assert error_text(response.json()).startswith("allowed_source_cidrs")
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("any", [])

    def test_an_update_that_omits_the_entries_keeps_them(self, auth_client, default_org):
        trigger = _trigger(
            default_org, source_mode="list", allowed_source_cidrs=["preset:telegram"]
        )

        response = auth_client.patch(_detail_url(trigger), {"path": "renamed"}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["allowed_source_cidrs"] == ["preset:telegram"]
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("list", ["preset:telegram"])

    def test_leaving_list_mode_clears_the_entries(self, auth_client, default_org):
        trigger = _trigger(
            default_org, source_mode="list", allowed_source_cidrs=["10.0.0.0/8"]
        )

        response = auth_client.patch(_detail_url(trigger), {"source_mode": "any"}, format="json")

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("any", [])

    def test_a_stored_preset_this_release_no_longer_knows_can_be_sent_back(
        self, auth_client, default_org
    ):
        trigger = _trigger(
            default_org,
            source_mode="list",
            allowed_source_cidrs=["preset:retired", "203.0.113.0/24"],
        )

        response = auth_client.patch(
            _detail_url(trigger),
            {
                "path": "renamed",
                "source_mode": "list",
                "allowed_source_cidrs": ["preset:retired", "203.0.113.0/24", "198.51.100.7"],
            },
            format="json",
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.allowed_source_cidrs == [
            "preset:retired",
            "203.0.113.0/24",
            "198.51.100.7/32",
        ]

    def test_an_unknown_preset_the_trigger_does_not_store_is_still_refused(
        self, auth_client, default_org
    ):
        trigger = _trigger(
            default_org, source_mode="list", allowed_source_cidrs=["preset:retired"]
        )

        response = auth_client.patch(
            _detail_url(trigger),
            {"allowed_source_cidrs": ["preset:retired", "preset:slack"]},
            format="json",
        )

        assert response.status_code == 400
        assert error_text(response.json()).startswith("allowed_source_cidrs")
        trigger.refresh_from_db()
        assert trigger.allowed_source_cidrs == ["preset:retired"]


@pytest.mark.django_db
class TestAllowedSendersReachTheWebhookService:
    def test_the_config_carries_the_mode_and_the_expanded_networks(
        self, default_org, redis_client_mock
    ):
        _trigger(
            default_org,
            path="list-hook",
            source_mode=WebhookSourceMode.LIST,
            allowed_source_cidrs=[
                "preset:telegram",
                "10.0.0.0/8",
                "149.154.160.0/20",
                "2001:db8::/32",
            ],
        )
        _trigger(default_org, path="any-hook", source_mode=WebhookSourceMode.ANY)

        WebhookTriggerService().register_webhooks()

        assert _published_configs(redis_client_mock) == {
            "list-hook": {
                "source_mode": "list",
                "allowed_source_cidrs": [*TELEGRAM_RANGES, "10.0.0.0/8", "2001:db8::/32"],
            },
            "any-hook": {"source_mode": "any", "allowed_source_cidrs": []},
        }

    @pytest.mark.parametrize(
        ("source_mode", "allowed_source_cidrs", "published"),
        [
            (
                WebhookSourceMode.LIST,
                ["10.0.0.1/8", "not-a-network", 5, "preset:retired", "203.0.113.0/24"],
                {"source_mode": "list", "allowed_source_cidrs": ["203.0.113.0/24"]},
            ),
            # An unknown mode fails closed: the trigger refuses every sender.
            (
                "everyone",
                ["203.0.113.0/24"],
                {"source_mode": "list", "allowed_source_cidrs": []},
            ),
            ("", [], {"source_mode": "list", "allowed_source_cidrs": []}),
        ],
        ids=["bad-entries", "unknown-mode", "empty-mode"],
    )
    def test_bad_stored_entries_are_skipped_and_every_other_config_is_still_sent(
        self, acme, beta, redis_client_mock, source_mode, allowed_source_cidrs, published
    ):
        _trigger(
            acme,
            path="damaged",
            source_mode=source_mode,
            allowed_source_cidrs=allowed_source_cidrs,
        )
        _trigger(
            beta,
            path="healthy",
            source_mode=WebhookSourceMode.LIST,
            allowed_source_cidrs=["198.51.100.0/24"],
        )

        WebhookTriggerService().register_webhooks()

        assert _published_configs(redis_client_mock) == {
            "damaged": published,
            "healthy": {"source_mode": "list", "allowed_source_cidrs": ["198.51.100.0/24"]},
        }

    def test_changing_only_the_allowed_senders_sends_a_new_config(
        self, auth_client, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _trigger(default_org)

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.patch(
                _detail_url(trigger),
                {"source_mode": "list", "allowed_source_cidrs": ["preset:telegram"]},
                format="json",
            )

        assert response.status_code == 200, response.json()
        assert _published_configs(redis_client_mock)["hook"] == {
            "source_mode": "list",
            "allowed_source_cidrs": TELEGRAM_RANGES,
        }
