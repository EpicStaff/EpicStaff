"""Every change to a voice channel, or to its Twilio settings, publishes the channel's token
on the `realtime` service's invalidation channel, so its per-channel config cache
(`_channel_cache`, TTL 60s) doesn't keep serving a channel Django just changed (e.g.
`is_enabled` toggled off) or removed entirely.

The test reads the message off the Redis client rather than patching the publisher, so it
holds wherever the publishing code lives."""

import json

import pytest
from django.conf import settings

from rbac.models import Organization
from realtime.models import RealtimeChannel, TwilioChannel


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org RealtimeChannelInvalidation")


def _create(org):
    return RealtimeChannel.objects.create(name="Voice line", org=org)


def _disable(channel):
    channel.is_enabled = False
    channel.save()


def _invalidated_tokens(redis_client_mock) -> list[str]:
    return [
        json.loads(call.args[1])["token"]
        for call in redis_client_mock.publish.call_args_list
        if call.args and call.args[0] == settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [lambda org, channel: _create(org), lambda org, channel: _disable(channel), lambda org, channel: channel.delete()],
    ids=["create", "update", "delete"],
)
def test_every_channel_change_tells_realtime_to_drop_its_cached_config(
    org, django_capture_on_commit_callbacks, redis_client_mock, change
):
    channel = _create(org)
    token = channel.token
    redis_client_mock.publish.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        changed = change(org, channel)

    expected_token = changed.token if isinstance(changed, RealtimeChannel) else token
    assert _invalidated_tokens(redis_client_mock) == [str(expected_token)]


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["save", "delete"])
def test_a_twilio_settings_change_tells_realtime_to_drop_the_channels_cached_config(
    org, django_capture_on_commit_callbacks, redis_client_mock, change
):
    channel = _create(org)
    twilio = TwilioChannel.objects.create(channel=channel, account_sid="AC1")
    redis_client_mock.publish.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        if change == "save":
            twilio.phone_number = "+15551234567"
            twilio.save()
        else:
            twilio.delete()

    assert _invalidated_tokens(redis_client_mock) == [str(channel.token)]
