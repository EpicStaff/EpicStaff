import fakeredis
import pytest
from types import SimpleNamespace

from django.test import override_settings
from unittest.mock import patch

from rbac.identity.passwords.change_ticket import PasswordChangeTicketService


@pytest.fixture
def fake_redis():
    fake = fakeredis.FakeStrictRedis()
    with patch(
        "rbac.identity.passwords.change_ticket.get_redis_connection",
        return_value=fake,
    ):
        yield fake


# Env.time() parses durations such as "5m" into float seconds; redis-py rejects float `ex`.
@override_settings(PASSWORD_CHANGE_TICKET_TTL=300.0)
def test_issue_accepts_float_ttl_from_env_time(fake_redis):
    _ticket, expires_in = PasswordChangeTicketService().issue(SimpleNamespace(pk=42))

    assert expires_in == 300
    [stored_key] = fake_redis.keys()
    assert 0 < fake_redis.ttl(stored_key) <= 300
    assert fake_redis.get(stored_key) == b"42"
