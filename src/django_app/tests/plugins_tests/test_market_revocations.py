"""A market revoking the version an installed plugin runs: a warning on the plugin, never a stop, one
email per revocation, kept after the source is removed, gone once the plugin runs another version or
the market withdraws it. Only the source the plugin is bound to counts.

Driven through a really signed market folder, the real sync job and the admin API; only the email
relay (locmem) and the check's child process are replaced.
"""

import httpx
import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from epicstaff_plugin import market_folder
from epicstaff_plugin.market_folder import RevocationRequest
from epicstaff_plugin.signing import generate_secret_key
from plugins.market.market_revocation_alert import MarketRevocationAlert
from plugins.market.market_sync_job import MarketSyncJob
from plugins.models import GrantState, MarketSource, Plugin, PluginGrant, PluginRevocationNotice, PluginState

from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    FAILING_EMAIL_BACKEND,
    MARKET_NAME,
    MARKET_URL,
    REVOCATION_REASON,
    MarketFolder,
    MarketServer,
    add_source,
    install_and_approve,
    market,
    market_key,
    market_server,
    revoke,
    revoke_and_sync,
    run_sync,
    serve_markets,
    smtp_relay,
    superadmins,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

PLUGINS_URL = "/api/admin/plugins/"
SOURCES_URL = "/api/admin/plugin-market-sources/"
OTHER_URL = "https://other.example/market/"


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return add_source(superadmin_client, market_key)


@pytest.fixture
def install(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Factory → `plugin_identifier` at `version` published, synced and installed from the source."""

    def _install(plugin_identifier="weather", version="0.1.0", *also_published):
        market.publish(plugin_identifier, version)
        for other_version in also_published:
            market.publish(plugin_identifier, other_version)
        run_sync(source_id)
        return install_and_approve(
            superadmin_client, source_id, version, django_capture_on_commit_callbacks, plugin_identifier
        )

    return _install


def _revocation(client, plugin_identifier="weather"):
    """`market_revocation` as the list and the detail show it; they must agree."""
    [listed] = [row for row in client.get(PLUGINS_URL).json() if row["identifier"] == plugin_identifier]
    detail = client.get(f"{PLUGINS_URL}{plugin_identifier}/").json()
    assert listed["market_revocation"] == detail["market_revocation"]
    return detail["market_revocation"]


# ---- the warning ----


def test_a_revoked_installed_version_warns_on_the_list_and_the_detail_and_the_plugin_keeps_running(
    superadmin_client, superadmin, install, market, source_id, acme
):
    install()
    grant = PluginGrant.objects.create(
        plugin=Plugin.objects.get(), org=acme, state=GrantState.ACTIVE, installed_version="0.1.0", created_by=superadmin
    )

    revoke_and_sync(market, source_id, "weather", ["0.1.0"])

    revocation = _revocation(superadmin_client)
    assert revocation.pop("found_at") is not None
    assert revocation == {
        "version": "0.1.0",
        "reason": REVOCATION_REASON,
        "revoked_at": "2026-11-01T12:00:00Z",
        "replacement_version": None,
        "replacement_is_newer": None,
        "market_name": MARKET_NAME,
        "source_removed": False,
    }
    plugin = Plugin.objects.select_related("current_package").get()
    assert (plugin.state, plugin.current_package.version) == (PluginState.RUNNING, "0.1.0")
    grant.refresh_from_db()
    assert (grant.state, grant.installed_version) == (GrantState.ACTIVE, "0.1.0")


def test_every_version_revoked_warns_too(superadmin_client, install, market, source_id):
    install()

    revoke_and_sync(market, source_id, "weather", "*")

    assert _revocation(superadmin_client)["version"] == "0.1.0"


def test_a_plugin_that_is_not_revoked_has_no_warning(superadmin_client, install, market, source_id):
    install()
    install("radar")

    revoke_and_sync(market, source_id, "radar", ["0.1.0"])

    assert _revocation(superadmin_client, "weather") is None
    assert _revocation(superadmin_client, "radar")["version"] == "0.1.0"


def test_a_revoked_version_the_plugin_does_not_run_is_no_warning(superadmin_client, install, market, source_id):
    install("weather", "0.1.0", "0.2.0")

    revoke_and_sync(market, source_id, "weather", ["0.2.0"])

    assert _revocation(superadmin_client) is None
    assert not PluginRevocationNotice.objects.exists()


def test_a_plugin_installed_from_an_upload_is_never_warned_about(superadmin_client, running_plugin, market, source_id):
    running_plugin()
    market.publish("weather", "0.1.0")

    revoke_and_sync(market, source_id, "weather", ["0.1.0"])

    assert _revocation(superadmin_client) is None
    assert not PluginRevocationNotice.objects.exists()


def test_another_source_revoking_the_same_plugin_is_never_warned_about(
    superadmin_client, market, market_key, tmp_path_factory, monkeypatch, django_capture_on_commit_callbacks
):
    other_key = generate_secret_key()
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", other_key, name="Other market")
    serve_markets(monkeypatch, MarketServer(market), MarketServer(other, base_url=OTHER_URL))
    bound = add_source(superadmin_client, market_key)
    other_id = add_source(superadmin_client, other_key, OTHER_URL)
    market.publish("weather", "0.1.0")
    other.publish("weather", "0.1.0")
    run_sync(bound)
    install_and_approve(superadmin_client, bound, "0.1.0", django_capture_on_commit_callbacks)

    revoke_and_sync(other, other_id, "weather", ["0.1.0"])

    assert _revocation(superadmin_client) is None
    assert not PluginRevocationNotice.objects.exists()


def test_the_market_withdrawing_its_revocation_removes_the_warning(superadmin_client, install, market, source_id):
    install()
    revoke_and_sync(market, source_id, "weather", ["0.1.0"])

    market.republish("revocations", lambda document: document["revocations"].clear())
    run_sync(source_id)

    assert _revocation(superadmin_client) is None
    assert PluginRevocationNotice.objects.get().withdrawn_at is not None


def test_an_upgrade_to_another_version_removes_the_warning_without_a_sync(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    install("weather", "0.1.0", "0.2.0")
    revoke_and_sync(market, source_id, "weather", ["0.1.0"], replacement_version="0.2.0")
    assert _revocation(superadmin_client) is not None

    install_and_approve(superadmin_client, source_id, "0.2.0", django_capture_on_commit_callbacks)

    assert _revocation(superadmin_client) is None
    run_sync(source_id)
    assert not PluginRevocationNotice.objects.exists()


# ---- what the warning offers ----


def test_a_newer_replacement_is_offered_as_the_update(superadmin_client, install, market, source_id):
    install("weather", "0.1.0", "0.2.0")

    revoke_and_sync(market, source_id, "weather", ["0.1.0"], replacement_version="0.2.0")

    detail = superadmin_client.get(f"{PLUGINS_URL}weather/").json()
    assert (detail["market_revocation"]["replacement_version"], detail["market_revocation"]["replacement_is_newer"]) == (
        "0.2.0",
        True,
    )
    assert detail["market_update"]["version"] == "0.2.0"


def test_an_older_replacement_is_said_to_be_older_and_is_not_offered(superadmin_client, market, source_id, install):
    market.publish("weather", "0.1.0")
    install("weather", "0.2.0")

    revoke_and_sync(market, source_id, "weather", ["0.2.0"], replacement_version="0.1.0")

    detail = superadmin_client.get(f"{PLUGINS_URL}weather/").json()
    assert (detail["market_revocation"]["replacement_version"], detail["market_revocation"]["replacement_is_newer"]) == (
        "0.1.0",
        False,
    )
    assert detail["market_update"] is None


def test_the_warning_outlives_the_source_s_removal(superadmin_client, install, market, source_id):
    install("weather", "0.1.0", "0.2.0")
    revoke_and_sync(market, source_id, "weather", ["0.1.0"], replacement_version="0.2.0")

    assert superadmin_client.delete(f"{SOURCES_URL}{source_id}/").status_code == 204

    detail = superadmin_client.get(f"{PLUGINS_URL}weather/").json()
    assert detail["market_revocation"]["source_removed"] is True
    assert (detail["market_revocation"]["market_name"], detail["market_revocation"]["reason"]) == (
        MARKET_NAME,
        REVOCATION_REASON,
    )
    assert detail["market_update"] is None
    assert MarketSource.objects.count() == 0


# ---- the email ----


def test_each_active_superadmin_gets_one_plain_text_email_naming_the_revoked_plugin(
    install, market, source_id, smtp_relay, superadmins
):
    install("weather", "0.1.0", "0.2.0")
    mail.outbox.clear()

    revoke_and_sync(market, source_id, "weather", ["0.1.0"], replacement_version="0.2.0")

    assert sorted(message.to[0] for message in mail.outbox) == sorted(superadmins)
    assert all(len(message.to) == 1 and not message.cc and not message.bcc for message in mail.outbox)
    message = mail.outbox[0]
    assert message.subject == f"EpicStaff: the plugin market {MARKET_NAME} revoked Weather 0.1.0"
    assert message.content_subtype == "plain" and not getattr(message, "alternatives", None)
    for line in (
        "Plugin: Weather (weather)",
        "Installed version: 0.1.0",
        f"Market: {MARKET_NAME}",
        f"Reason given by the market: {REVOCATION_REASON}",
        "Revoked: 2026-11-01 12:00 UTC",
        "Replacement: 0.2.0; the market offers an update to 0.2.0",
        "http://epicstaff.localhost/workspace/plugins/weather",
    ):
        assert line in message.body.splitlines()
    assert "&#x27;" not in message.body and "&amp;" not in message.body


@pytest.mark.parametrize(
    ("replacement", "expected"),
    [
        (None, "Replacement: none named"),
        ("0.0.9", "Replacement: 0.0.9, which is older than the installed version; EpicStaff does not downgrade"),
    ],
    ids=["none", "older"],
)
def test_the_email_says_when_there_is_no_replacement_or_an_older_one(
    market, source_id, install, smtp_relay, superadmins, replacement, expected
):
    market.publish("weather", "0.0.9")
    install()
    mail.outbox.clear()

    revoke_and_sync(market, source_id, "weather", ["0.1.0"], replacement_version=replacement)

    assert expected in mail.outbox[0].body.splitlines()


def test_a_revocation_is_emailed_once_and_again_when_the_market_renews_it(
    install, market, source_id, smtp_relay, superadmins
):
    install()
    mail.outbox.clear()
    revoke_and_sync(market, source_id, "weather", ["0.1.0"])
    first = len(mail.outbox)

    run_sync(source_id)
    again = len(mail.outbox) - first

    def renew(document):
        document["revocations"][0]["revoked_at"] = "2026-11-05T08:00:00Z"

    market.republish("revocations", renew)
    run_sync(source_id)

    assert (first, again, len(mail.outbox)) == (2, 0, 4)
    assert "Revoked: 2026-11-05 08:00 UTC" in mail.outbox[-1].body


def test_two_plugins_revoked_in_one_sync_are_named_in_one_email(install, market, source_id, smtp_relay, superadmins):
    install("weather")
    install("radar")
    mail.outbox.clear()

    def revoke_both(document):
        revoke("weather", ["0.1.0"])(document)
        revoke("radar", ["0.1.0"])(document)

    market.republish("revocations", revoke_both)
    run_sync(source_id)

    assert len(mail.outbox) == 2
    message = mail.outbox[0]
    assert message.subject == f"EpicStaff: the plugin market {MARKET_NAME} revoked 2 installed plugins"
    assert "Plugin: Weather (weather)" in message.body and "Plugin: Radar (radar)" in message.body


def test_without_a_relay_nothing_is_sent_or_claimed_and_a_later_sync_sends(
    install, market, source_id, settings, superadmins, log_messages
):
    install()
    settings.EMAIL_HOST = ""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()

    revoke_and_sync(market, source_id, "weather", ["0.1.0"])

    assert mail.outbox == []
    assert PluginRevocationNotice.objects.get().notified_at is None
    assert any("revoked, but no email was sent: email has no SMTP relay" in message for message in log_messages)
    settings.EMAIL_HOST = "smtp.example"
    run_sync(source_id)
    assert len(mail.outbox) == 2


def test_a_relay_refusing_every_message_leaves_the_email_for_the_next_sync(
    install, market, source_id, smtp_relay, superadmins
):
    install()
    smtp_relay.EMAIL_BACKEND = FAILING_EMAIL_BACKEND

    revoke_and_sync(market, source_id, "weather", ["0.1.0"])

    assert PluginRevocationNotice.objects.get().notified_at is None
    smtp_relay.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    mail.outbox.clear()
    run_sync(source_id)
    assert len(mail.outbox) == 2
    assert PluginRevocationNotice.objects.get().notified_at is not None


def test_control_characters_in_the_stored_reason_never_reach_the_email(install, source_id, smtp_relay, superadmins):
    install()
    plugin = Plugin.objects.get()
    notice = PluginRevocationNotice.objects.create(
        plugin=plugin,
        version="0.1.0",
        source_id=source_id,
        source_name=f"{MARKET_NAME}\r\nBcc: attacker@example.com",
        source_url=MARKET_URL,
        reason="Broken.\r\nBcc: attacker@example.com\n\nClick here",
        revoked_at=timezone.now(),
        found_at=timezone.now(),
    )
    mail.outbox.clear()

    MarketRevocationAlert().send(source_id, [notice.pk])

    message = mail.outbox[0]
    assert "\n" not in message.subject and "\r" not in message.subject
    assert "Reason given by the market: Broken.Bcc: attacker@example.comClick here" in message.body.splitlines()
    assert f"Market: {MARKET_NAME}Bcc: attacker@example.com" in message.body.splitlines()
    assert not message.bcc and message.to[0] in superadmins


def test_a_notice_already_emailed_is_not_emailed_again_whoever_asks(install, market, source_id, smtp_relay, superadmins):
    install()
    revoke_and_sync(market, source_id, "weather", ["0.1.0"])
    notice = PluginRevocationNotice.objects.get()
    mail.outbox.clear()

    MarketRevocationAlert().send(source_id, [notice.pk])

    assert mail.outbox == []


def test_a_plugin_deleted_while_the_email_is_built_leaves_the_others_to_the_next_sync(
    install, market, source_id, smtp_relay, superadmins
):
    install("weather")
    install("radar")
    relay_host = smtp_relay.EMAIL_HOST
    smtp_relay.EMAIL_HOST = ""

    def revoke_both(document):
        revoke("weather", ["0.1.0"])(document)
        revoke("radar", ["0.1.0"])(document)

    market.republish("revocations", revoke_both)
    run_sync(source_id)
    smtp_relay.EMAIL_HOST = relay_host
    notice_ids = list(PluginRevocationNotice.objects.order_by("pk").values_list("pk", flat=True))
    deleted = []

    def delete_radar_after_the_claim(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not deleted and sql.startswith("UPDATE") and "notified_at" in sql:
            deleted.append(sql)
            Plugin.objects.filter(identifier="radar").delete()
        return result

    mail.outbox.clear()
    with connection.execute_wrapper(delete_radar_after_the_claim), pytest.raises(KeyError):
        MarketRevocationAlert().send(source_id, notice_ids)

    assert deleted and mail.outbox == []
    assert PluginRevocationNotice.objects.get(plugin__identifier="weather").notified_at is None
    MarketRevocationAlert().send(source_id, notice_ids)
    assert len(mail.outbox) == 2 and "Plugin: Weather (weather)" in mail.outbox[0].body


# ---- the sync job's steps ----


class RecordingStep:
    """Stands in for a step after the sync; records the sources it ran for."""

    def __init__(self):
        self.sources: list[int] = []

    def send_if_due(self, source_id):
        self.sources.append(source_id)

    def run(self, source_id):
        self.sources.append(source_id)

    def reconcile(self, source_id):
        self.sources.append(source_id)
        return []


class RaisingNotices:
    def reconcile(self, source_id):
        raise RuntimeError("a bug in the revocation step")


def test_a_failing_revocation_step_stops_neither_the_sync_nor_the_steps_after_it(
    market, source_id, log_messages
):
    stale, automatic = RecordingStep(), RecordingStep()
    job = MarketSyncJob(stale_alert=stale, revocation_notices=RaisingNotices(), automatic_updates=automatic)

    run_sync(source_id, job=job)

    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"
    assert (stale.sources, automatic.sources) == ([source_id], [source_id])
    assert any(
        f"Market source {source_id}: the revocations step after the sync stopped on an unexpected error (reference "
        in message
        for message in log_messages
    )


def test_a_failed_sync_runs_only_the_stale_alert(market, market_server, source_id):
    stale, notices, automatic = RecordingStep(), RecordingStep(), RecordingStep()
    market_server.answers["index.json"] = httpx.Response(503)

    run_sync(source_id, job=MarketSyncJob(stale_alert=stale, revocation_notices=notices, automatic_updates=automatic))

    assert MarketSource.objects.get(pk=source_id).sync_status == "failing"
    assert (stale.sources, notices.sources, automatic.sources) == ([source_id], [], [])


# ---- the SDK's revoke, as a market operator runs it ----


def test_a_revocation_published_with_the_sdk_is_accepted_and_warns(superadmin_client, install, market, source_id):
    install()

    published = market_folder.revoke(
        market.directory,
        "weather",
        market.secret_key,
        RevocationRequest(reason="Sends data to an unlisted host.", versions=("0.1.0",)),
    )
    run_sync(source_id)

    source = MarketSource.objects.get(pk=source_id)
    assert (source.sync_status, source.sync_error_code) == ("ok", None)
    assert (source.revocations_sequence, source.index_sequence) == (
        published.revocations_sequence,
        published.index_sequence,
    )
    assert _revocation(superadmin_client)["reason"] == "Sends data to an unlisted host."


# ---- query count ----


def test_the_list_runs_the_same_number_of_queries_for_one_or_three_revoked_plugins(
    superadmin_client, install, market, source_id
):
    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(PLUGINS_URL).json()
        assert all(row["market_revocation"]["version"] == "0.1.0" for row in rows)
        return len(queries)

    install("weather")
    revoke_and_sync(market, source_id, "weather", ["0.1.0"])
    one = list_queries()
    install("radar")
    install("tides")
    market.republish("revocations", lambda document: [revoke(plugin, ["0.1.0"])(document) for plugin in ("radar", "tides")])
    run_sync(source_id)

    assert list_queries() == one
