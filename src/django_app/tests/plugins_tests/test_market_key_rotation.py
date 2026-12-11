"""A market replacing its signing key, as `epicstaff-plugin market rotate-key` and `market
finish-rotation` do it: the new key is only proposed until a Superadmin confirms it, never
trusted by itself; a confirmed key takes over and retires the old one; a replayed older
market.json can neither strip a confirmed key nor make one trusted."""

import json
from datetime import UTC

import pytest
from django.core import mail
from django.utils import timezone
from epicstaff_plugin.contracts.market import MarketDocument
from epicstaff_plugin.signing import generate_secret_key
from plugins.market.market_source_keys import MarketSourceKeys
from plugins.market.market_sync_job import MarketSyncJob
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import MarketListing, MarketSource, MarketSourceKey
from plugins.packages.package_provenance import pinned_source_keys

from tests.plugins_tests.market_helpers import (  # noqa: F401
    FAILING_EMAIL_BACKEND,
    MARKET_NAME,
    MARKET_URL,
    market,
    market_key,
    market_server,
    package_path,
    run_sync,
    smtp_relay,
    superadmins,
    sync_entries,
    sync_stream,
)
from tests.plugins_tests.package_builder import build_package, sample_manifest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"


class RecordingMarketCheck:
    """Passes every market, keeping the keys each check was given."""

    def __init__(self):
        self.keys: list[list[str]] = []

    def check(self, files, pinned_keys) -> None:
        self.keys.append([key.to_text() for key in pinned_keys])


@pytest.fixture
def new_key():
    return generate_secret_key()


@pytest.fixture
def source_id(superadmin_client, market_server, market, market_key):
    """The market, with weather 0.1.0 published, added as a source and synced once."""
    market.publish("weather", "0.1.0")
    response = superadmin_client.post(
        SOURCES_URL, {"url": MARKET_URL, "public_key": market_key.public_key.to_text()}, format="json"
    )
    assert response.status_code == 201
    source = response.json()["id"]
    assert _sync(superadmin_client, source)["sync"]["status"] == "ok"
    return source


def _sync(client, source_id, job=None):
    run_sync(source_id, job=job)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    return response.json()


def _confirm(client, source_id, key):
    return client.post(f"{SOURCES_URL}{source_id}/keys/confirm/", {"public_key": key.public_key.to_text()}, format="json")


def _pinned(source_id):
    return list(
        MarketSourceKey.objects.filter(source_id=source_id, status="pinned")
        .order_by("pinned_at", "id")
        .values_list("public_key", flat=True)
    )


def _install(client, source_id, version="0.1.0"):
    return client.post(
        INSTALL_URL, {"source_id": source_id, "plugin_identifier": "weather", "version": version}, format="json"
    )


def _state(source_id):
    return MarketSource.objects.values_list("index_sequence", "revocations_sequence", "last_sync_success_at").get(
        pk=source_id
    )


# ---- announced: proposed, never trusted ----


def test_an_announced_key_is_proposed_and_the_sync_goes_on_with_the_old_key(
    superadmin_client, source_id, market, market_key, new_key
):
    check = RecordingMarketCheck()
    market.rotate_key(new_key)
    market.publish("weather", "0.2.0")

    source = _sync(superadmin_client, source_id, job=MarketSyncJob(service=MarketSyncService(check=check)))

    assert source["sync"]["status"] == "ok"
    assert MarketListing.objects.get().latest_stable_version == "0.2.0"
    assert [(key["key_id"], key["market_status"]) for key in source["pinned_keys"]] == [
        (market_key.public_key.display_id, "retiring")
    ]
    [proposed] = source["proposed_keys"]
    assert (proposed["key_id"], proposed["fingerprint"], proposed["endorsed_by_key_id"]) == (
        new_key.public_key.display_id,
        new_key.public_key.fingerprint,
        market_key.public_key.display_id,
    )
    assert pinned_source_keys(source_id) == [market_key.public_key]
    assert check.keys == [[market_key.public_key.to_text()]]


def test_an_announced_key_is_logged_once_with_the_key_that_endorsed_it(
    superadmin_client, source_id, market, market_key, new_key, log_messages
):
    market.rotate_key(new_key)

    _sync(superadmin_client, source_id)
    _sync(superadmin_client, source_id)

    assert [line for line in log_messages if line.startswith("plugins.market.key_proposed")] == [
        f"plugins.market.key_proposed source={source_id} key_id={new_key.public_key.display_id} "
        f"fingerprint={new_key.public_key.fingerprint} endorsed_by={market_key.public_key.display_id}"
    ]


def test_a_finished_rotation_nobody_confirmed_is_refused_and_keeps_the_last_good_listing(
    superadmin_client, source_id, market, new_key
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    before = _state(source_id)
    listings_before = list(MarketListing.objects.values_list("plugin_identifier", "latest_stable_version", "synced_at"))
    market.finish_rotation(new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "failing"
    assert source["sync"]["error_code"] == "market_key_unconfirmed"
    assert source["sync"]["error_message"] == (
        f"market.json is signed with key {new_key.public_key.display_id} ({new_key.public_key.fingerprint}), "
        "the new key the market proposed, which no Superadmin has confirmed. Confirm it on the Sources page "
        "only if the market's operator gave you this fingerprint through another channel. The last good "
        "listing is kept."
    )
    assert _state(source_id) == before
    assert list(MarketListing.objects.values_list("plugin_identifier", "latest_stable_version", "synced_at")) == (
        listings_before
    )
    # The listing still names the package as the old key signed it; the market now serves it
    # re-signed by the new key, so it is no longer the listed file.
    response = _install(superadmin_client, source_id)
    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_mismatch"


def test_a_confirmed_key_takes_over_once_the_rotation_finishes_and_retires_the_old_key(
    superadmin_client, source_id, market, market_key, new_key, log_messages
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    assert _confirm(superadmin_client, source_id, new_key).status_code == 200
    # Before the market finishes: both pinned, the old key still signs everything.
    assert _sync(superadmin_client, source_id)["sync"]["status"] == "ok"
    assert _pinned(source_id) == [market_key.public_key.to_text(), new_key.public_key.to_text()]
    market.finish_rotation(new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "ok"
    assert source["sync"]["index_sequence"] == json.loads(market.read("index.json"))["sequence"]
    assert [(key["key_id"], key["market_status"]) for key in source["pinned_keys"]] == [
        (new_key.public_key.display_id, "active")
    ]
    assert source["proposed_keys"] == []
    assert pinned_source_keys(source_id) == [new_key.public_key]
    old = MarketSourceKey.objects.get(public_key=market_key.public_key.to_text())
    assert (old.status, old.retired_at is not None) == ("retired", True)
    assert f"plugins.market.key_retired source={source_id} key_id={market_key.public_key.display_id} " \
        f"fingerprint={market_key.public_key.fingerprint}" in log_messages
    assert _install(superadmin_client, source_id).status_code == 201


def test_after_the_old_key_retires_a_package_it_signed_is_refused(
    superadmin_client, source_id, market, market_key, new_key
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.finish_rotation(new_key)
    _sync(superadmin_client, source_id)
    manifest = sample_manifest(id="weather", version="0.2.0", name="Weather")
    market.publish(manifest=manifest)
    market.replace_package(build_package(manifest=manifest, signed_with=market_key), version="0.2.0")
    assert _sync(superadmin_client, source_id)["sync"]["status"] == "ok"

    response = _install(superadmin_client, source_id, "0.2.0")

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_untrusted"


def test_a_package_pending_when_the_old_key_retired_can_no_longer_be_approved(
    superadmin_client, source_id, market, new_key
):
    review = _install(superadmin_client, source_id)
    assert review.status_code == 201
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.finish_rotation(new_key)
    assert _sync(superadmin_client, source_id)["sync"]["status"] == "ok"

    response = superadmin_client.post(f"{PACKAGES_URL}{review.json()['id']}/approve/", {}, format="json")

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_untrusted"


def test_an_index_signed_by_a_proposed_key_fails_the_sync_and_records_the_proposal(
    superadmin_client, source_id, market, market_key, new_key
):
    """A market announcing and switching at once: market.json still by the old key, the index
    by the new one."""
    market.rotate_key(new_key)
    market.republish("index", lambda index: None, signed_with=new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["error_code"] == "market_key_unconfirmed"
    assert source["sync"]["error_message"].startswith(
        f"index.json is signed with key {new_key.public_key.display_id} ({new_key.public_key.fingerprint})"
    )
    assert [key["key_id"] for key in source["proposed_keys"]] == [new_key.public_key.display_id]
    assert _pinned(source_id) == [market_key.public_key.to_text()]


def test_a_market_json_its_pinned_key_signs_without_listing_it_is_refused(
    superadmin_client, source_id, market, market_key, new_key
):
    def list_only_the_new_key(document):
        document["signing_keys"] = [
            {"key_id": new_key.public_key.display_id, "public_key": new_key.public_key.to_text(), "status": "active"}
        ]

    market.republish("market", list_only_the_new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["error_code"] == "market_signature_invalid"
    assert source["sync"]["error_message"] == (
        f"market.json is signed with key {market_key.public_key.display_id}, which it does not list as a "
        "signing key."
    )
    assert _pinned(source_id) == [market_key.public_key.to_text()]


# ---- replays ----


def test_a_replayed_older_market_json_never_strips_a_key_confirmed_since(
    superadmin_client, source_id, market, market_key, new_key
):
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)

    # The host serves the market.json from before the announcement next to the current index,
    # both by the old key: accepted, but the old key cannot retire the newer one.
    market.restore(before_rotation)
    replayed = _sync(superadmin_client, source_id)

    assert replayed["sync"]["status"] == "ok"
    assert _pinned(source_id) == [market_key.public_key.to_text(), new_key.public_key.to_text()]
    assert [(key["key_id"], key["market_status"]) for key in replayed["pinned_keys"]] == [
        (market_key.public_key.display_id, "active"),
        (new_key.public_key.display_id, None),
    ]


def test_after_the_rotation_the_old_market_json_with_a_new_index_changes_nothing(
    superadmin_client, source_id, market, market_key, new_key
):
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.finish_rotation(new_key)
    assert _sync(superadmin_client, source_id)["sync"]["status"] == "ok"
    before = _state(source_id)

    retired_at = MarketSourceKey.objects.get(public_key=market_key.public_key.to_text()).retired_at

    market.restore(before_rotation)
    source = _sync(superadmin_client, source_id)

    assert source["sync"]["error_code"] == "market_signature_invalid"
    assert source["sync"]["error_message"] == (
        f"market.json is signed with key {market_key.public_key.display_id}, which this source retired on "
        f"{retired_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}; the host is serving an outdated "
        "market.json. The last good listing is kept."
    )
    assert _pinned(source_id) == [new_key.public_key.to_text()]
    assert source["proposed_keys"] == []
    assert _state(source_id) == before


def test_a_proposal_the_market_drops_before_anyone_confirmed_it_is_withdrawn(
    superadmin_client, source_id, market, new_key, log_messages
):
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    market.restore(before_rotation)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "ok"
    assert source["proposed_keys"] == []
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).status == "withdrawn"
    assert (
        f"plugins.market.key_proposal_withdrawn source={source_id} key_id={new_key.public_key.display_id} "
        f"fingerprint={new_key.public_key.fingerprint}"
    ) in log_messages


def test_retiring_with_a_market_json_that_does_not_list_its_signer_refuses_and_deletes_nothing(
    source_id, market_key, new_key
):
    other = generate_secret_key().public_key
    MarketSourceKey.objects.create(
        source_id=source_id, key_id=other.display_id, public_key=other.to_text(), pinned_at=timezone.now()
    )
    market = MarketDocument.model_validate(
        {
            "protocol": 1,
            "name": MARKET_NAME,
            "signing_keys": [
                {"key_id": new_key.public_key.display_id, "public_key": new_key.public_key.to_text(), "status": "active"}
            ],
        }
    )
    source = MarketSource.objects.get(pk=source_id)

    with pytest.raises(ValueError, match="must be a pinned key it lists"):
        MarketSourceKeys().retire_unlisted(source, market, market_key.public_key)

    assert _pinned(source_id) == [market_key.public_key.to_text(), other.to_text()]


# ---- the new-key email ----


def _proposal_emails():
    return [message for message in mail.outbox if "new signing key" in message.subject]


def test_a_proposed_key_is_emailed_once_to_each_active_superadmin(
    superadmin_client, source_id, market, market_key, new_key, smtp_relay, superadmins, log_messages
):
    market.rotate_key(new_key)

    _sync(superadmin_client, source_id)
    _sync(superadmin_client, source_id)

    emails = _proposal_emails()
    assert sorted(address for message in emails for address in message.to) == sorted(superadmins)
    assert emails[0].subject == f"EpicStaff: the plugin market {MARKET_NAME} proposes a new signing key"
    body = emails[0].body
    assert f"Address: {MARKET_URL}" in body
    assert f"New key: {new_key.public_key.display_id}" in body
    assert f"Fingerprint: {new_key.public_key.fingerprint}" in body
    assert f"signed by the trusted key: {market_key.public_key.display_id}" in body
    assert "through a channel other than the market" in body
    assert "http://epicstaff.localhost/workspace/plugin-market/sources" in body
    assert f"plugins.market.key_proposal_alert source={source_id} keys=1 recipients=2 sent=true" in log_messages
    assert not any("@" in line for line in log_messages if "key_proposal_alert" in line)


def test_another_proposed_key_is_emailed_again(superadmin_client, source_id, market, new_key, smtp_relay, superadmins):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    third = generate_secret_key()

    market.republish(
        "market",
        lambda document: document["signing_keys"].append(
            {"key_id": third.public_key.display_id, "public_key": third.public_key.to_text(), "status": "active"}
        ),
    )
    _sync(superadmin_client, source_id)

    emails = _proposal_emails()
    assert len(emails) == 2 * len(superadmins)
    later = emails[-1].body
    assert f"New key: {third.public_key.display_id}" in later
    assert f"New key: {new_key.public_key.display_id}" not in later


def test_without_a_relay_nothing_is_sent_or_claimed_and_a_later_sync_sends(
    superadmin_client, source_id, market, new_key, settings, superadmins, log_messages
):
    settings.EMAIL_HOST = ""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    market.rotate_key(new_key)

    _sync(superadmin_client, source_id)

    assert _proposal_emails() == []
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).notified_at is None
    assert any("proposes a new signing key, but no email was sent" in line for line in log_messages)
    settings.EMAIL_HOST = "smtp.example"
    _sync(superadmin_client, source_id)
    assert len(_proposal_emails()) == len(superadmins)


def test_a_relay_refusing_every_message_leaves_the_email_for_the_next_sync(
    superadmin_client, source_id, market, new_key, smtp_relay, superadmins
):
    smtp_relay.EMAIL_BACKEND = FAILING_EMAIL_BACKEND
    market.rotate_key(new_key)

    _sync(superadmin_client, source_id)

    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).notified_at is None
    smtp_relay.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    _sync(superadmin_client, source_id)
    assert len(_proposal_emails()) == len(superadmins)
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).notified_at is not None


def test_a_proposal_arriving_with_a_failed_sync_is_still_emailed(
    superadmin_client, source_id, market, new_key, smtp_relay, superadmins
):
    market.rotate_key(new_key)
    market.republish("index", lambda index: None, signed_with=new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "failing"
    assert len(_proposal_emails()) == len(superadmins)



def test_a_pinned_key_the_current_market_json_does_not_list_verifies_no_file(
    superadmin_client, source_id, market, market_key, new_key
):
    """Trust is pinned and listed: a market.json that leaves out a confirmed key takes away its
    right to sign, even while that key may not be retired yet."""
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.restore(before_rotation)
    market.republish("index", lambda index: None, signed_with=new_key)

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["error_code"] == "market_signature_invalid"
    assert source["sync"]["error_message"] == (
        f"index.json is signed with key {new_key.public_key.display_id}, which is not trusted."
    )
    assert _pinned(source_id) == [market_key.public_key.to_text(), new_key.public_key.to_text()]



def test_a_retired_key_reaches_no_verifier_and_does_not_count_toward_the_cap(
    superadmin_client, source_id, market, market_key, new_key
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.finish_rotation(new_key)
    _sync(superadmin_client, source_id)
    check = RecordingMarketCheck()

    _sync(superadmin_client, source_id, job=MarketSyncJob(service=MarketSyncService(check=check)))

    assert check.keys == [[new_key.public_key.to_text()]]
    assert pinned_source_keys(source_id) == [new_key.public_key]
    for _ in range(31):
        retired = generate_secret_key().public_key
        MarketSourceKey.objects.create(
            source_id=source_id, key_id=retired.display_id, public_key=retired.to_text(), status="retired",
            retired_at=timezone.now(),
        )
    third = generate_secret_key()
    market.republish(
        "market",
        lambda document: document["signing_keys"].append(
            {"key_id": third.public_key.display_id, "public_key": third.public_key.to_text(), "status": "active"}
        ),
    )
    _sync(superadmin_client, source_id)
    assert _confirm(superadmin_client, source_id, third).status_code == 200


def test_a_refused_sync_withdraws_no_proposal(superadmin_client, source_id, market, new_key):
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    market.restore(before_rotation)
    market.republish("index", lambda index: None, signed_with=generate_secret_key())

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "failing"
    assert [key["key_id"] for key in source["proposed_keys"]] == [new_key.public_key.display_id]


def test_a_market_json_flip_flopping_on_a_new_key_emails_about_it_once(
    superadmin_client, source_id, market, new_key, smtp_relay, superadmins
):
    before_rotation = market.snapshot("market")
    market.rotate_key(new_key)
    after_rotation = market.snapshot("market")

    for served in (after_rotation, before_rotation, after_rotation, before_rotation, after_rotation):
        market.restore(served)
        assert _sync(superadmin_client, source_id)["sync"]["status"] == "ok"

    assert len(_proposal_emails()) == len(superadmins)
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).status == "proposed"


def test_a_retired_key_the_market_lists_again_is_a_new_proposal_emailed_again(
    superadmin_client, source_id, market, market_key, new_key, smtp_relay, superadmins
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    _confirm(superadmin_client, source_id, new_key)
    market.finish_rotation(new_key)
    _sync(superadmin_client, source_id)
    mail.outbox.clear()
    # As for a key that was itself a proposal once: emailed about, confirmed, later retired.
    MarketSourceKey.objects.filter(public_key=market_key.public_key.to_text()).update(notified_at=timezone.now())

    market.republish(
        "market",
        lambda document: document["signing_keys"].append(
            {"key_id": market_key.public_key.display_id, "public_key": market_key.public_key.to_text(), "status": "active"}
        ),
    )
    source = _sync(superadmin_client, source_id)

    assert [key["key_id"] for key in source["proposed_keys"]] == [market_key.public_key.display_id]
    assert pinned_source_keys(source_id) == [new_key.public_key]
    assert len(_proposal_emails()) == len(superadmins)


def test_removing_a_source_logs_only_the_keys_it_pinned(
    superadmin_client, source_id, market, market_key, new_key, log_messages
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)

    assert superadmin_client.delete(f"{SOURCES_URL}{source_id}/").status_code == 204

    removed = [line for line in log_messages if line.startswith(f"plugins.market.source_removed source={source_id} key_id=")]
    assert removed == [
        f"plugins.market.source_removed source={source_id} key_id={market_key.public_key.display_id} "
        f"fingerprint={market_key.public_key.fingerprint}"
    ]


# ---- a change while a sync runs ----


class ChangeDuringSync(MarketSyncService):
    """Syncs as usual, after `change()` ran while the claim is held: a Superadmin acting while
    the worker syncs."""

    def __init__(self, change):
        super().__init__()
        self._change = change

    def sync(self, source, actor, trigger="scheduled"):
        self._change()
        return super().sync(source, actor, trigger)


@pytest.mark.parametrize("action", ["confirm", "set token", "remove token"])
def test_a_change_during_a_running_sync_queues_one_more_sync_once_it_is_released(
    superadmin_client, superadmin_user, source_id, market, new_key, sync_stream, django_capture_on_commit_callbacks,
    action,
):
    market.rotate_key(new_key)
    _sync(superadmin_client, source_id)
    responses = []

    def change():
        url = f"{SOURCES_URL}{source_id}/"
        if action == "confirm":
            responses.append(_confirm(superadmin_client, source_id, new_key))
        elif action == "set token":
            responses.append(
                superadmin_client.put(f"{url}read-token/", {"read_token": "s3cr3t-Read-Token_0123456789abcdef"}, format="json")
            )
        else:
            responses.append(superadmin_client.delete(f"{url}read-token/"))
        # Nothing is queued next to the running sync.
        assert responses[-1].json()["sync"]["activity"] == "running"
        assert sync_entries(sync_stream) == []

    with django_capture_on_commit_callbacks(execute=True):
        run_sync(source_id, job=MarketSyncJob(service=ChangeDuringSync(change)))

    assert responses[0].status_code == 200
    source = MarketSource.objects.get(pk=source_id)
    assert (source.sync_started_at, source.sync_rerun_requested_at) == (None, None)
    assert source.sync_queued_at is not None
    assert sync_entries(sync_stream) == [{"source_id": str(source_id), "requested_by": str(superadmin_user.id)}]


def test_a_sync_now_during_a_running_sync_still_queues_nothing_after_it(
    superadmin_client, source_id, sync_stream, django_capture_on_commit_callbacks
):
    def change():
        superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    with django_capture_on_commit_callbacks(execute=True):
        run_sync(source_id, job=MarketSyncJob(service=ChangeDuringSync(change)))

    assert MarketSource.objects.get(pk=source_id).sync_queued_at is None
    assert sync_entries(sync_stream) == []
