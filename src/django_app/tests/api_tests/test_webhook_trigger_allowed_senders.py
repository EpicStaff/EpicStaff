"""A webhook trigger's allowed senders through the trigger API, and the config the webhook
service is sent for them.

The validation rules live in the serializer and `webhook_allowed_senders`, so they are
tested here through the endpoint, their only interface.
"""

import time

import pytest
from django.conf import settings as django_settings
from django.urls import reverse
from src.shared.models import DirectConfigData, WebhookConfigData

from tables.constants.webhook_source_presets import SOURCE_PRESETS
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookSourceMode,
    WebhookTrigger,
)
from tables.services.webhook_allowed_senders import expand_allowed_sender_entries
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

TRIGGERS_URL = reverse("webhooktrigger-list")
NEED_AN_ENTRY = {
    "allowed_source_cidrs": [
        "Allowed senders need at least one entry when source_mode is 'list'."
    ]
}
ENTRIES_OUTSIDE_LIST_MODE = {
    "allowed_source_cidrs": [
        "Allowed senders can only be listed when source_mode is 'list'; "
        "send an empty list with 'any'."
    ]
}
TOO_MANY_SENT = {"allowed_source_cidrs": ["Ensure this field has no more than 200 elements."]}
TELEGRAM_RANGES = ["149.154.160.0/20", "91.108.4.0/22"]
FIFTY_ADDRESSES = [f"10.0.0.{host}" for host in range(1, 51)]


def _every_address_refusal(quoted: str) -> dict[str, list[str]]:
    return {
        "allowed_source_cidrs": [
            f"Range covers every address: {quoted}. To accept every "
            "sender, choose source_mode 'any' (Any sender) instead."
        ]
    }


def _detail_url(trigger: WebhookTrigger) -> str:
    return reverse("webhooktrigger-detail", args=[trigger.id])


def _direct_trigger(org, path: str = "hook", **fields) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=ProviderType.DIRECT, org=org, **fields
    )
    DirectWebhookConfig.objects.create(trigger=trigger)
    return trigger


def _ngrok_trigger(org, path: str = "hook", **fields) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=ProviderType.NGROK, org=org, **fields
    )
    NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")
    return trigger


def _create_list_trigger(client, entries: list):
    return client.post(
        TRIGGERS_URL,
        {
            "path": "hook",
            "provider_type": "direct",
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
        if call.kwargs.get("channel") == django_settings.REDIS_TUNNEL_CONFIG_CHANNEL
    ]
    assert messages, "the webhook service was sent no config set"
    config_set = WebhookConfigData.model_validate_json(messages[-1])
    return {
        config.name: {
            "source_mode": config.source_mode,
            "allowed_source_cidrs": [str(network) for network in config.allowed_source_cidrs],
        }
        for config in [*config_set.ngrok_configs, *config_set.direct_configs]
    }


@pytest.mark.django_db
class TestAllowedSendersOnCreate:
    def test_a_new_trigger_accepts_any_sender(self, auth_client):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "hook", "provider_type": "direct"}, format="json"
        )

        assert response.status_code == 201, response.json()
        assert response.json()["source_mode"] == "any"
        assert response.json()["allowed_source_cidrs"] == []
        trigger = WebhookTrigger.objects.get(pk=response.json()["id"])
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("any", [])

    def test_list_entries_are_stored_normalised_and_without_duplicates(self, auth_client):
        response = _create_list_trigger(
            auth_client,
            [
                "10.1.2.3/8",
                " 2001:DB8::1 ",
                "preset:Telegram",
                "10.0.0.0/8",
                "203.0.113.7",
                "preset:telegram",
            ],
        )

        assert response.status_code == 201, response.json()
        expected = ["10.0.0.0/8", "2001:db8::1/128", "preset:telegram", "203.0.113.7/32"]
        assert response.json()["allowed_source_cidrs"] == expected
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).allowed_source_cidrs == (
            expected
        )

    @pytest.mark.parametrize(
        ("entry", "stored"),
        [
            ("::ffff:203.0.113.0/120", "203.0.113.0/24"),
            ("::ffff:203.0.113.7", "203.0.113.7/32"),
            ("::FFFF:10.1.2.3/104", "10.0.0.0/8"),
        ],
    )
    def test_an_ipv4_mapped_range_is_stored_as_its_ipv4_range(self, auth_client, entry, stored):
        response = _create_list_trigger(auth_client, [entry, stored])

        assert response.status_code == 201, response.json()
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).allowed_source_cidrs == [
            stored
        ]

    @pytest.mark.parametrize(
        ("entries", "stored"),
        [
            (["fe80::1%eth0", "fe80::1"], ["fe80::1/128"]),
            (["FE80::1%25", "fe80::1/128"], ["fe80::1/128"]),
            (["fe80::1%eth0/64", "fe80::/64"], ["fe80::/64"]),
        ],
        ids=["address", "numeric-zone", "range"],
    )
    def test_an_ipv6_zone_is_dropped_so_both_spellings_store_one_entry(
        self, auth_client, entries, stored
    ):
        response = _create_list_trigger(auth_client, entries)

        assert response.status_code == 201, response.json()
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).allowed_source_cidrs == stored

    @pytest.mark.parametrize(
        "entries",
        [FIFTY_ADDRESSES, [*FIFTY_ADDRESSES, "10.0.0.1"], FIFTY_ADDRESSES * 4],
        ids=["fifty", "fifty-one-with-a-duplicate", "two-hundred-with-duplicates"],
    )
    def test_fifty_distinct_entries_are_accepted(self, auth_client, entries):
        response = _create_list_trigger(auth_client, entries)

        assert response.status_code == 201, response.json()
        assert response.json()["allowed_source_cidrs"] == [
            f"{address}/32" for address in FIFTY_ADDRESSES
        ]

    @pytest.mark.parametrize(
        ("fields", "expected_details"),
        [
            ({"source_mode": "list"}, NEED_AN_ENTRY),
            ({"source_mode": "list", "allowed_source_cidrs": []}, NEED_AN_ENTRY),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.300", "10.0.0.0/8", "abc"]},
                {"allowed_source_cidrs": ["Not an IP address or CIDR range: '10.0.0.300', 'abc'."]},
            ),
            (
                {
                    "source_mode": "list",
                    "allowed_source_cidrs": ["10.0.0.0/8", *[f"bad-{index}" for index in range(7)]],
                },
                {
                    "allowed_source_cidrs": [
                        "Not an IP address or CIDR range: 'bad-0', 'bad-1', "
                        "'bad-2', 'bad-3', 'bad-4' and 2 more."
                    ]
                },
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["preset:slack"]},
                {
                    "allowed_source_cidrs": [
                        "Unknown preset: 'preset:slack'. Known presets: preset:telegram."
                    ]
                },
            ),
            (
                {
                    "source_mode": "list",
                    "allowed_source_cidrs": [*FIFTY_ADDRESSES, "10.0.0.51"],
                },
                {"allowed_source_cidrs": ["Allowed senders take at most 50 entries; got 51."]},
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.1"] * 201},
                TOO_MANY_SENT,
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["0.0.0.0/0"]},
                _every_address_refusal("'0.0.0.0/0'"),
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.0/8", "::/0"]},
                _every_address_refusal("'::/0'"),
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["::ffff:0:0/96"]},
                _every_address_refusal("'::ffff:0:0/96'"),
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["::ffff:0:0/95"]},
                {
                    "allowed_source_cidrs": [
                        "Partly IPv4-mapped IPv6 range: '::ffff:0:0/95'. "
                        "Senders in ::ffff:0:0/96 are checked as IPv4 addresses; list them as "
                        "IPv4 ranges."
                    ]
                },
            ),
            (
                {"source_mode": "any", "allowed_source_cidrs": ["10.0.0.0/8"]},
                ENTRIES_OUTSIDE_LIST_MODE,
            ),
            (
                {"allowed_source_cidrs": ["10.0.0.0/8"]},
                ENTRIES_OUTSIDE_LIST_MODE,
            ),
            (
                {"source_mode": "everyone"},
                {"source_mode": ['"everyone" is not a valid choice.']},
            ),
        ],
        ids=[
            "list-without-entries",
            "list-with-an-empty-list",
            "invalid-entries",
            "only-five-invalid-entries-quoted",
            "unknown-preset",
            "fifty-one-entries",
            "more-than-two-hundred-sent",
            "every-ipv4-address",
            "every-ipv6-address",
            "every-ipv4-mapped-address",
            "partly-ipv4-mapped-range",
            "entries-with-any",
            "entries-with-the-default-mode",
            "unknown-mode",
        ],
    )
    def test_refused_allowed_senders_are_a_400_and_store_nothing(
        self, auth_client, fields, expected_details
    ):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "hook", "provider_type": "direct", **fields}, format="json"
        )

        assert response.status_code == 400
        assert details_by_attr(response.json()) == expected_details
        assert not WebhookTrigger.objects.exists()

    def test_a_huge_list_is_refused_by_its_length_without_reading_the_entries(self, auth_client):
        entries = [
            f"10.{index // 65536}.{index // 256 % 256}.{index % 256}" for index in range(40_000)
        ]

        started = time.perf_counter()
        response = _create_list_trigger(auth_client, entries)
        elapsed = time.perf_counter() - started

        assert response.status_code == 400
        assert details_by_attr(response.json()) == TOO_MANY_SENT
        # Parsing and de-duplicating these took 19 seconds before the length limit.
        assert elapsed < 3.0
        assert not WebhookTrigger.objects.exists()

    def test_an_ngrok_trigger_can_use_a_list(self, auth_client):
        response = auth_client.post(
            TRIGGERS_URL,
            {
                "path": "hook",
                "provider_type": "ngrok",
                "ngrok_config": {"name": "tunnel", "domain": None},
                "source_mode": "list",
                "allowed_source_cidrs": ["preset:telegram"],
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["allowed_source_cidrs"] == ["preset:telegram"]


@pytest.mark.django_db
class TestAllowedSendersOnUpdate:
    def test_switching_to_list_stores_the_entries(self, auth_client, default_org):
        trigger = _direct_trigger(default_org)

        response = auth_client.patch(
            _detail_url(trigger),
            {"source_mode": "list", "allowed_source_cidrs": ["203.0.113.0/24"]},
            format="json",
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("list", ["203.0.113.0/24"])

    def test_switching_to_list_without_entries_is_refused(self, auth_client, default_org):
        trigger = _direct_trigger(default_org)

        response = auth_client.patch(_detail_url(trigger), {"source_mode": "list"}, format="json")

        assert response.status_code == 400
        assert details_by_attr(response.json()) == NEED_AN_ENTRY
        trigger.refresh_from_db()
        assert trigger.source_mode == "any"

    def test_an_update_that_omits_the_entries_keeps_them(self, auth_client, default_org):
        trigger = _direct_trigger(
            default_org, source_mode="list", allowed_source_cidrs=["preset:telegram"]
        )

        response = auth_client.patch(_detail_url(trigger), {"path": "renamed"}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["allowed_source_cidrs"] == ["preset:telegram"]
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("list", ["preset:telegram"])

    def test_leaving_list_mode_clears_the_entries(self, auth_client, default_org):
        trigger = _direct_trigger(
            default_org, source_mode="list", allowed_source_cidrs=["10.0.0.0/8"]
        )

        response = auth_client.patch(_detail_url(trigger), {"source_mode": "any"}, format="json")

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("any", [])

    def test_entries_sent_to_a_trigger_that_is_not_in_list_mode_are_refused(
        self, auth_client, default_org
    ):
        trigger = _direct_trigger(default_org)

        response = auth_client.patch(
            _detail_url(trigger), {"allowed_source_cidrs": ["10.0.0.0/8"]}, format="json"
        )

        assert response.status_code == 400
        assert details_by_attr(response.json()) == ENTRIES_OUTSIDE_LIST_MODE

    def test_an_unknown_mode_is_an_invalid_choice_on_update(self, auth_client, default_org):
        trigger = _direct_trigger(default_org)

        response = auth_client.patch(
            _detail_url(trigger), {"source_mode": "everyone"}, format="json"
        )

        assert response.status_code == 400
        assert details_by_attr(response.json()) == {
            "source_mode": ['"everyone" is not a valid choice.']
        }
        trigger.refresh_from_db()
        assert trigger.source_mode == "any"

    def test_a_list_trigger_switched_to_ngrok_keeps_its_entries(self, auth_client, default_org):
        trigger = _direct_trigger(
            default_org, source_mode="list", allowed_source_cidrs=["203.0.113.0/24"]
        )

        response = auth_client.patch(
            _detail_url(trigger),
            {"provider_type": "ngrok", "ngrok_config": {"name": "tunnel", "domain": None}},
            format="json",
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert (trigger.provider_type, trigger.source_mode, trigger.allowed_source_cidrs) == (
            ProviderType.NGROK,
            "list",
            ["203.0.113.0/24"],
        )

    @pytest.mark.parametrize("method", ["put", "patch"])
    def test_a_stored_preset_this_release_no_longer_knows_can_be_sent_back(
        self, auth_client, default_org, method
    ):
        trigger = _direct_trigger(
            default_org,
            source_mode="list",
            allowed_source_cidrs=["preset:retired", "203.0.113.0/24"],
        )

        response = getattr(auth_client, method)(
            _detail_url(trigger),
            {
                "path": "renamed",
                "provider_type": "direct",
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
        trigger = _direct_trigger(
            default_org, source_mode="list", allowed_source_cidrs=["preset:retired"]
        )

        response = auth_client.patch(
            _detail_url(trigger),
            {"allowed_source_cidrs": ["preset:retired", "preset:slack"]},
            format="json",
        )

        assert response.status_code == 400
        assert details_by_attr(response.json()) == {
            "allowed_source_cidrs": [
                "Unknown preset: 'preset:slack'. Known presets: preset:telegram."
            ]
        }
        trigger.refresh_from_db()
        assert trigger.allowed_source_cidrs == ["preset:retired"]

    def test_another_organizations_trigger_is_a_404(self, client_as, admin_acme, acme, beta):
        trigger = _direct_trigger(beta)
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.patch(
            _detail_url(trigger),
            {"source_mode": "list", "allowed_source_cidrs": ["203.0.113.0/24"]},
            format="json",
        )

        assert response.status_code == 404
        trigger.refresh_from_db()
        assert (trigger.source_mode, trigger.allowed_source_cidrs) == ("any", [])

    def test_a_viewer_cannot_change_the_allowed_senders(self, client_as, viewer_only, acme):
        trigger = _direct_trigger(acme)
        client = client_as(viewer_only)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.patch(
            _detail_url(trigger),
            {"source_mode": "list", "allowed_source_cidrs": ["203.0.113.0/24"]},
            format="json",
        )

        assert response.status_code == 403
        trigger.refresh_from_db()
        assert trigger.source_mode == "any"


@pytest.mark.django_db
class TestAllowedSendersReachTheWebhookService:
    def test_the_config_carries_the_mode_and_the_expanded_networks(
        self, default_org, redis_client_mock
    ):
        _direct_trigger(
            default_org,
            path="direct-hook",
            source_mode=WebhookSourceMode.LIST,
            allowed_source_cidrs=["preset:telegram", "10.0.0.0/8", "149.154.160.0/20"],
        )
        _ngrok_trigger(default_org, path="ngrok-hook", source_mode=WebhookSourceMode.ANY)

        WebhookTriggerService().register_webhooks()

        assert _published_configs(redis_client_mock) == {
            "direct-hook": {
                "source_mode": "list",
                "allowed_source_cidrs": [*TELEGRAM_RANGES, "10.0.0.0/8"],
            },
            "ngrok-hook": {"source_mode": "any", "allowed_source_cidrs": []},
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
        _direct_trigger(
            acme,
            path="damaged",
            source_mode=source_mode,
            allowed_source_cidrs=allowed_source_cidrs,
        )
        _direct_trigger(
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

    def test_an_ngrok_trigger_in_list_mode_sends_its_networks(
        self, default_org, redis_client_mock
    ):
        _ngrok_trigger(
            default_org,
            source_mode=WebhookSourceMode.LIST,
            allowed_source_cidrs=["2001:db8::/32"],
        )

        WebhookTriggerService().register_webhooks()

        assert _published_configs(redis_client_mock)["hook"] == {
            "source_mode": "list",
            "allowed_source_cidrs": ["2001:db8::/32"],
        }

    def test_changing_only_the_allowed_senders_sends_a_new_config(
        self, auth_client, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        # ngrok, so the update saves no config row and nothing else sends the configs.
        trigger = _ngrok_trigger(default_org)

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


@pytest.mark.parametrize("preset_name", sorted(SOURCE_PRESETS))
def test_every_preset_is_made_of_networks_the_webhook_service_accepts(preset_name):
    expanded = expand_allowed_sender_entries([f"preset:{preset_name}"])

    # The wire model parses networks strictly, so a range with host bits set, which
    # expansion would skip, must not ship in a preset.
    assert expanded == SOURCE_PRESETS[preset_name]
    config = DirectConfigData(
        name="hook",
        org_id=1,
        public_id="0" * 32,
        source_mode="list",
        allowed_source_cidrs=expanded,
    )
    assert [str(network) for network in config.allowed_source_cidrs] == expanded
