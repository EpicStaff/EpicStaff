"""Confirming a proposed key and an accepted sync withdrawing it take the source's row first, so
they end one way: a confirmation waiting behind the withdrawal finds the key withdrawn, and a
withdrawal waiting behind the confirmation leaves the now pinned key alone. Two connections at
once (`lock_concurrency`)."""

import pytest
from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.contracts.market import MarketDocument
from epicstaff_plugin.signing import generate_secret_key
from plugins.exceptions import MarketError
from plugins.market import market_source_keys
from plugins.market.market_source_keys import MarketSourceKeys
from plugins.models import MarketSource, MarketSourceKey

from tests.plugins_tests.lock_concurrency import Paused, Side, run_pair

pytestmark = pytest.mark.django_db(transaction=True)


def _listing(*keys):
    return MarketDocument.model_validate(
        {
            "protocol": 1,
            "name": "Example market",
            "signing_keys": [
                {"key_id": key.display_id, "public_key": key.to_text(), "status": "active"} for key in keys
            ],
        }
    )


@pytest.fixture
def rotating():
    """A source pinning `old`, its market proposing `new`; committed."""
    old, new = generate_secret_key().public_key, generate_secret_key().public_key
    source = MarketSource.objects.create(base_url="https://market.example/", name="Example market", market_document={})
    MarketSourceKey.objects.create(
        source=source, key_id=old.display_id, public_key=old.to_text(), pinned_at=timezone.now()
    )
    MarketSourceKeys().record_proposals(source.pk, _listing(old, new), old)
    return source.pk, old, new


def _withdraw(source_id, market, lock=None):
    """What a sync's record does: lock the source, then withdraw what `market` does not list."""
    with transaction.atomic():
        locked = (lock or _lock_source)(source_id)
        return MarketSourceKeys().withdraw_unlisted(locked, market)


def _lock_source(source_id):
    return MarketSource.objects.select_for_update().get(pk=source_id)


def _confirm(source_id, key):
    try:
        MarketSourceKeys().confirm(source_id, key, actor=None)
    except MarketError as error:
        return error.failure_code
    return "pinned"


def test_a_confirmation_waiting_behind_a_withdrawal_finds_the_key_gone(rotating, monkeypatch):
    source_id, old, new = rotating
    paused = Paused(_lock_source)

    withdrawal = Side("sync withdrawing", lambda: _withdraw(source_id, _listing(old), lock=paused))
    confirmation = Side("confirmation", lambda: _confirm(source_id, new))
    run_pair(withdrawal, confirmation, paused)

    assert (withdrawal.error, confirmation.error) == (None, None)
    assert confirmation.result == "market_key_changed"
    assert MarketSourceKey.objects.get(public_key=new.to_text()).status == "withdrawn"


def test_a_withdrawal_waiting_behind_a_confirmation_leaves_the_pinned_key(rotating, monkeypatch):
    source_id, old, new = rotating
    paused = Paused(market_source_keys._lock)
    monkeypatch.setattr(market_source_keys, "_lock", paused)

    confirmation = Side("confirmation", lambda: _confirm(source_id, new))
    withdrawal = Side("sync withdrawing", lambda: _withdraw(source_id, _listing(old)))
    run_pair(confirmation, withdrawal, paused)

    assert (withdrawal.error, confirmation.error) == (None, None)
    assert confirmation.result == "pinned"
    assert withdrawal.result == []
    assert MarketSourceKey.objects.get(public_key=new.to_text()).status == "pinned"
