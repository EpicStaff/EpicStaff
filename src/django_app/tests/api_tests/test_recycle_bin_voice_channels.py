"""Voice channels: bin with their Twilio settings, routing skips binned ones, and a restore
brings the phone number back only when its own Twilio account still has it and no live channel
took it meanwhile. Twilio's HTTP API is the only thing faked here."""

import io
import urllib.error
import urllib.parse
from unittest import mock

import pytest
from realtime.models import RealtimeChannel, TwilioChannel
from tables.models import Graph
from tables.services.secrets import secret_service
from tests.error_envelope import error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.realtime_flag import realtime_switched

pytestmark = pytest.mark.django_db

CHANNELS_URL = "/api/realtime-channels/"
NUMBER = "+15550001111"
ACCOUNT_SID = "AC" + "a" * 32
AUTH_TOKEN = "support-line-token"


def _twilio_account(numbers: list[str]):
    """Twilio's `IncomingPhoneNumbers.json` for the one account ACCOUNT_SID / AUTH_TOKEN.

    Any other credentials get Twilio's 401.
    """

    def answer(account_sid, auth_token, url, method="GET", data=None, timeout=None):
        if (account_sid, auth_token) != (ACCOUNT_SID, AUTH_TOKEN):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        wanted = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["PhoneNumber"][0]
        return {
            "incoming_phone_numbers": [
                {"phone_number": number} for number in numbers if wanted in number
            ]
        }

    return answer


def _twilio(fake_or_error):
    return mock.patch("realtime.services.twilio_service._twilio_request", side_effect=fake_or_error)


def _channel(org, name="Support line", phone=NUMBER, account_sid=ACCOUNT_SID, with_token=True):
    channel = RealtimeChannel.objects.create(org=org, name=name)
    secret = (
        secret_service.create(text=AUTH_TOKEN, org=org, name=f"TOKEN_{channel.pk}")
        if with_token
        else None
    )
    TwilioChannel.objects.create(
        channel=channel, account_sid=account_sid, auth_token_secret=secret, phone_number=phone
    )
    return channel


def _details(entry: dict) -> dict:
    return {detail["label"]: detail for detail in entry["details"]}


def _restore(client, channel):
    return client.post(f"{CHANNELS_URL}{channel.pk}/restore/")


def test_the_twilio_settings_go_to_the_bin_and_come_back_with_the_channel(acme_admin_client, acme):
    channel = _channel(acme)

    assert acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/").status_code == 204
    assert not TwilioChannel.objects.filter(pk=channel.pk).exists()
    assert TwilioChannel.all_objects.filter(pk=channel.pk, active=False).exists()

    entry = acme_admin_client.get(f"{CHANNELS_URL}recycle-bin/").json()["results"][0]
    assert _details(entry)["Phone number"]["value"] == NUMBER

    with _twilio(_twilio_account([NUMBER])):
        assert _restore(acme_admin_client, channel).status_code == 200
    assert TwilioChannel.objects.get(pk=channel.pk).phone_number == NUMBER


def test_a_binned_channel_doesnt_route_calls_and_a_disabled_one_stays_listed(acme):
    binned = _channel(acme)
    disabled = _channel(acme, name="Night line", phone="+15550003333")
    RealtimeChannel.objects.filter(pk=disabled.pk).update(is_enabled=False)

    binned.delete()

    assert not RealtimeChannel.enabled_objects.filter(token=binned.token).exists()
    assert not RealtimeChannel.objects.filter(pk=binned.pk).exists()
    assert RealtimeChannel.objects.filter(pk=disabled.pk).exists()


def test_the_bin_says_the_same_whether_or_not_another_org_holds_the_number(
    acme_admin_client, acme, beta
):
    """The bin list must not tell whether any org holds a number: same notice either way."""
    channel = _channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")

    def notice():
        entry = acme_admin_client.get(f"{CHANNELS_URL}recycle-bin/").json()["results"][0]
        return _details(entry)["Comes back"]

    while_free = notice()
    _channel(beta, name="Beta line", phone=NUMBER)

    assert notice() == while_free


@pytest.mark.parametrize(
    "account_numbers, holder_org, comes_back_with",
    [
        ([], "beta", None),
        ([NUMBER], "beta", None),
        ([NUMBER], "acme", None),
        ([NUMBER], None, NUMBER),
    ],
    ids=["taken-unproven", "taken-by-another-org-proven", "taken-by-own-org-proven", "free-proven"],
)
def test_a_restore_proves_the_number_first_and_never_takes_it_from_a_live_channel(
    acme_admin_client, acme, beta, account_numbers, holder_org, comes_back_with
):
    channel = _channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")
    if holder_org is not None:
        holder = _channel({"acme": acme, "beta": beta}[holder_org], name="Live line")

    with _twilio(_twilio_account(account_numbers)) as twilio:
        response = _restore(acme_admin_client, channel)

    assert response.status_code == 200, response.json()
    assert twilio.called
    assert TwilioChannel.objects.get(pk=channel.pk).phone_number == comes_back_with
    if holder_org is not None:
        assert TwilioChannel.objects.get(pk=holder.pk).phone_number == NUMBER


@pytest.mark.parametrize("taken_by_another_org", [False, True], ids=["free", "taken"])
def test_twilio_down_fails_the_restore_and_keeps_the_channel_in_the_bin(
    acme_admin_client, acme, beta, taken_by_another_org
):
    """Taken or free, the restore answers the same way: the holder is only looked at after Twilio."""
    channel = _channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")
    if taken_by_another_org:
        _channel(beta, name="Beta line", phone=NUMBER)

    with _twilio(urllib.error.URLError("Name or service not known")):
        response = _restore(acme_admin_client, channel)

    assert response.status_code == 503
    binned = TwilioChannel.all_objects.get(pk=channel.pk)
    assert (binned.active, binned.phone_number) == (False, NUMBER)
    assert RealtimeChannel.deleted_objects.filter(pk=channel.pk).exists()


def _rejected_by_twilio(org):
    return _channel(org, account_sid="AC" + "f" * 32)


def _without_auth_token(org):
    return _channel(org, with_token=False)


def _with_malformed_account_sid(org):
    # Saved before account SIDs were validated.
    return _channel(org, account_sid="AC1")


@pytest.mark.parametrize(
    "make_channel, account_numbers",
    [
        (_channel, ["+15550002222"]),
        (_rejected_by_twilio, [NUMBER]),
        (_without_auth_token, [NUMBER]),
        (_with_malformed_account_sid, [NUMBER]),
    ],
    ids=["account-no-longer-has-it", "credentials-rejected", "no-auth-token", "malformed-account-sid"],
)
def test_a_number_its_twilio_account_cannot_prove_is_dropped_on_restore(
    acme_admin_client, acme, make_channel, account_numbers
):
    channel = make_channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")

    with _twilio(_twilio_account(account_numbers)):
        response = _restore(acme_admin_client, channel)

    assert response.status_code == 200, response.json()
    assert TwilioChannel.objects.get(pk=channel.pk).phone_number is None


def _bin_with_binned_auth_token(client, org, name="Support line"):
    channel = _channel(org, name=name)
    TwilioChannel.objects.get(pk=channel.pk).auth_token_secret.delete()
    client.delete(f"{CHANNELS_URL}{channel.pk}/")
    return channel


def test_a_binned_auth_token_fails_the_restore_and_keeps_the_number(acme_admin_client, acme):
    """The token could still prove the number once restored, so the number isn't dropped."""
    channel = _bin_with_binned_auth_token(acme_admin_client, acme)

    with _twilio(urllib.error.URLError("must not be called")) as twilio:
        response = _restore(acme_admin_client, channel)

    assert response.status_code == 409, response.json()
    twilio.assert_not_called()
    binned = TwilioChannel.all_objects.get(pk=channel.pk)
    assert (binned.active, binned.phone_number) == (False, NUMBER)


def _with_twilio_down(client, org):
    channel = _channel(org)
    client.delete(f"{CHANNELS_URL}{channel.pk}/")
    return channel


@pytest.mark.parametrize(
    "bin_failing_channel", [_bin_with_binned_auth_token, _with_twilio_down], ids=["binned-auth-token", "twilio-down"]
)
def test_a_failing_channel_fails_only_its_item_of_a_bulk_restore(acme_admin_client, acme, bin_failing_channel):
    failing = bin_failing_channel(acme_admin_client, acme)
    without_number = _channel(acme, name="Night line", phone=None)
    acme_admin_client.delete(f"{CHANNELS_URL}{without_number.pk}/")

    with _twilio(urllib.error.URLError("Name or service not known")):
        response = acme_admin_client.post(
            f"{CHANNELS_URL}recycle-bin/restore/",
            {"ids": [failing.pk, without_number.pk]},
            format="json",
        )

    assert response.status_code == 200, response.json()
    assert [item["id"] for item in response.json()["restored"]] == [without_number.pk]
    assert [(item["id"], item["name"]) for item in response.json()["failed"]] == [(failing.pk, "Support line")]
    assert TwilioChannel.all_objects.get(pk=failing.pk).phone_number == NUMBER


def test_a_channel_name_is_never_renamed(acme_admin_client, acme):
    channel = _channel(acme, phone="+15550002222")
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")
    RealtimeChannel.objects.create(org=acme, name="Support line")

    with _twilio(_twilio_account(["+15550002222"])):
        restored = _restore(acme_admin_client, channel).json()

    assert restored["renamed_from"] is None
    assert restored["name"] == "Support line"


def test_with_realtime_off_a_binned_channel_is_neither_listed_restored_nor_purged(
    acme_admin_client, superadmin_in_acme, acme
):
    channel = _channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")

    # Twilio is never reached when the bin refuses; if it were, the restore would answer 503.
    with realtime_switched(False), _twilio(urllib.error.URLError("must not be called")):
        answers = [
            acme_admin_client.get(f"{CHANNELS_URL}recycle-bin/"),
            _restore(acme_admin_client, channel),
            acme_admin_client.post(
                f"{CHANNELS_URL}recycle-bin/restore/", {"ids": [channel.pk]}, format="json"
            ),
            superadmin_in_acme.delete(f"{CHANNELS_URL}{channel.pk}/purge/"),
            superadmin_in_acme.post(
                f"{CHANNELS_URL}recycle-bin/purge/", {"ids": [channel.pk]}, format="json"
            ),
        ]

    assert [answer.status_code for answer in answers] == [404, 404, 404, 404, 404]
    binned = TwilioChannel.all_objects.get(pk=channel.pk)
    assert (binned.active, binned.phone_number) == (False, NUMBER)
    assert RealtimeChannel.deleted_objects.filter(pk=channel.pk).exists()


@pytest.mark.parametrize(
    "realtime_enabled, answer, channel_left_in_bin",
    [
        (False, {"purged_count": 1, "failed": [], "remaining": 0}, True),
        (True, {"purged_count": 2, "failed": [], "remaining": 0}, False),
    ],
    ids=["off", "on"],
)
def test_emptying_the_bin_reaches_voice_channels_only_with_realtime_on(
    acme_admin_client, superadmin_in_acme, acme, realtime_enabled, answer, channel_left_in_bin
):
    """With voice off, emptying the bin must not destroy a channel and its number the bin hides."""
    channel = _channel(acme)
    acme_admin_client.delete(f"{CHANNELS_URL}{channel.pk}/")
    flow = Graph.objects.create(org=acme, name="Orders")
    flow.delete()

    with realtime_switched(realtime_enabled):
        response = superadmin_in_acme.post("/api/recycle-bin/empty/")

    assert response.status_code == 200, response.content
    assert response.json() == answer
    assert not Graph.all_objects.filter(pk=flow.pk).exists()
    assert RealtimeChannel.deleted_objects.filter(pk=channel.pk).exists() is channel_left_in_bin
    binned_number = TwilioChannel.all_objects.filter(pk=channel.pk).values_list("phone_number", flat=True)
    assert list(binned_number) == ([NUMBER] if channel_left_in_bin else [])
