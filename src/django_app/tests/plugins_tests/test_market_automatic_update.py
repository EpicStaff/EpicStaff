"""A market source's `automatic` update policy: a release that brings nothing new to approve installs
by itself after a sync, as the system; anything new holds it for review; a failure leaves the previous
version running, is emailed once and is never retried; a person's package or upgrade is never touched.

Driven through a really signed market folder, the real sync job, the real install and approval
pipeline and the node's report API; only the email relay (locmem), the package bucket (in memory)
and the check's child process are replaced.
"""

import copy

import httpx
import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from epicstaff_plugin.signing import generate_secret_key
from plugins.market.automatic_market_updates import MAX_AUTOMATIC_UPDATES_PER_RUN, AutomaticMarketUpdates
from plugins.exceptions import AutomaticUpdateSkippedError, UntrustedNotAcknowledgedError
from plugins.lifecycle.installation_service import PluginInstallationService
from plugins.lifecycle.lifecycle_locks import lock_existing_plugin
from plugins.market.automatic_update_follow_up import AutomaticUpdateFollowUp
from plugins.market.market_alerts import MarketAlertMailer
from plugins.market.market_automatic_update_alert import MarketAutomaticUpdateAlert
from plugins.market.market_install_service import MarketInstallService
from plugins.market.market_sync_job import MarketSyncJob
from plugins.models import (
    ActivityAction,
    ActorKind,
    GrantState,
    MarketSource,
    MarketSourceKey,
    Plugin,
    PluginActivityEvent,
    PluginAutomaticUpdateAttempt,
    PluginGrant,
    PluginPackage,
    PluginState,
    PluginUpgrade,
    ReviewState,
    UpgradeStage,
)
from plugins.packages.spa_publisher import SpaPublisher

from tests.plugins_tests.conftest import WEATHER_ACCESS, mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    MARKET_NAME,
    PACKAGES_URL,
    SOURCES_URL,
    add_source,
    install_and_approve,
    market,
    market_key,
    market_server,
    package_path,
    revoke,
    run_sync,
    smtp_relay,
    superadmins,
)
from tests.plugins_tests.package_builder import (
    GEOCODING_HOST,
    menu_spa,
    PING_PATH,
    SAMPLE_MANIFEST,
    SAMPLE_MIGRATION,
    SAMPLE_MIGRATION_SQL,
    SETTINGS_PERMISSIONS,
    TOKEN_SETTING,
    backend_manifest,
    build_package,
    sample_files,
    sample_manifest,
)
from tests.plugins_tests.upgrade_fixtures import (
    active_grant,
    advance_url,
    backup_body,
    database_ready,
    send_report,
    upgrade_report,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

PLUGINS_URL = "/api/admin/plugins/"


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return add_source(superadmin_client, market_key)


def _set_policy(client, source_id, policy):
    response = client.patch(f"{SOURCES_URL}{source_id}/", {"update_policy": policy}, format="json")
    assert response.status_code == 200, response.content
    return response.json()


@pytest.fixture
def automatic(superadmin_client, source_id):
    """The source, its update policy `automatic`."""
    _set_policy(superadmin_client, source_id, "automatic")
    return source_id


@pytest.fixture
def install(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Factory → `manifest` (Weather 0.1.0 without a backend by default) published, synced, installed
    from the source and running; the plugin."""

    def _install(manifest=None):
        manifest = manifest or sample_manifest(version="0.1.0")
        market.publish(manifest=manifest)
        run_sync(source_id)
        install_and_approve(superadmin_client, source_id, manifest["version"], django_capture_on_commit_callbacks, manifest["id"])
        return mark_running(Plugin.objects.select_related("current_package").get(identifier=manifest["id"]))

    return _install


def _sync(source_id, capture, job=None):
    """A sync as the worker runs it, committing what the automatic update leaves for after commit."""
    with capture(execute=True):
        run_sync(source_id, job=job)
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


def _current_version(identifier="weather"):
    return Plugin.objects.select_related("current_package").get(identifier=identifier).current_package.version


def _requests(market_server, version, plugin_id="weather"):
    return market_server.requested_names.count(package_path(plugin_id, version))


def _attempt(identifier="weather"):
    return PluginAutomaticUpdateAttempt.objects.filter(plugin__identifier=identifier).first()


def _market_update(client, identifier="weather"):
    return client.get(f"{PLUGINS_URL}{identifier}/").json()["market_update"]


# ---- the policy ----


def test_a_manual_source_offers_a_newer_release_and_installs_nothing(
    superadmin_client, install, market, source_id, market_server, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")

    _sync(source_id, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    assert _requests(market_server, "0.1.1") == 0
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["policy"], offered["automatic"]) == ("0.1.1", "manual", None)
    assert offered["will_install_automatically"] is False


def test_an_automatic_source_installs_a_release_with_nothing_new_as_the_system(
    superadmin_client, superadmin, install, market, automatic, acme, beta, log_messages,
    django_capture_on_commit_callbacks,
):
    plugin = install()
    grants = [active_grant(plugin, acme, superadmin), active_grant(plugin, beta, superadmin)]
    market.publish("weather", "0.1.1")
    log_messages.clear()

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.1"
    upgrade = PluginUpgrade.objects.get()
    assert (upgrade.automatic, upgrade.started_by, upgrade.stage) == (True, None, UpgradeStage.DONE)
    package = PluginPackage.objects.get(version="0.1.1")
    assert (package.uploaded_by, package.approved_by, package.review_state) == (None, None, ReviewState.APPROVED)
    for grant in grants:
        grant.refresh_from_db()
        assert (grant.state, grant.installed_version) == (GrantState.ACTIVE, "0.1.1")
    event = PluginActivityEvent.objects.get(action=ActivityAction.PLUGIN_UPGRADE_STARTED)
    assert (event.actor_kind, event.actor_user_id, event.actor_label) == (ActorKind.PLATFORM, None, "Platform")
    assert (event.detail["automatic"], event.detail["market_source"]) == (True, MARKET_NAME)
    system = "actor=system (id None)"
    assert any(line.startswith(f"plugins.market.installed {system}") and line.endswith("trigger=automatic") for line in log_messages)
    assert any(line.startswith(f"PluginInstallationService.approve {system}") and " automatic=true " in line for line in log_messages)
    assert any(line.startswith(f"plugins.upgrade.started {system}") and line.endswith("automatic=true") for line in log_messages)
    assert f"plugins.market.automatic_update {system} source={automatic} plugin=weather version=0.1.1 outcome=started automatic=true" in log_messages
    detail = superadmin_client.get(f"{PLUGINS_URL}weather/").json()
    assert (detail["last_upgrade"]["automatic"], detail["last_upgrade"]["started_by"], detail["market_update"]) == (True, None, None)


def test_switching_back_to_manual_stops_the_next_update(
    superadmin_client, install, market, automatic, market_server, django_capture_on_commit_callbacks
):
    install()
    _set_policy(superadmin_client, automatic, "manual")
    market.publish("weather", "0.1.1")

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    assert _requests(market_server, "0.1.1") == 0


def test_the_newest_version_not_revoked_is_installed(install, market, automatic, market_server, django_capture_on_commit_callbacks):
    install()
    market.publish("weather", "0.1.1")
    market.publish("weather", "0.1.2")
    market.republish("revocations", revoke("weather", ["0.1.2"]))

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.1"
    assert _requests(market_server, "0.1.2") == 0


def test_an_expired_index_downloads_nothing_and_records_nothing(
    superadmin_client, install, market, automatic, market_server, log_messages, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    market.republish("index", lambda index: index.update(generated_at="2026-01-01T00:00:00Z", expires_at="2026-01-02T00:00:00Z"))
    log_messages.clear()

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    assert _requests(market_server, "0.1.1") == 0
    assert _attempt() is None
    assert not [line for line in log_messages if line.startswith(("plugins.market.automatic_update", "plugins.market.install"))]
    offered = _market_update(superadmin_client)
    assert (offered["index_expired"], offered["will_install_automatically"]) == (True, False)


def test_a_revoked_version_is_reported_even_when_the_same_sync_installs_its_fix(
    superadmin_client, install, market, automatic, smtp_relay, superadmins, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    market.republish("revocations", revoke("weather", ["0.1.0"], replacement_version="0.1.1"))
    mail.outbox.clear()

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.1"
    assert [message.subject for message in mail.outbox] == [
        f"EpicStaff: the plugin market {MARKET_NAME} revoked Weather 0.1.0"
    ] * 2
    assert superadmin_client.get(f"{PLUGINS_URL}weather/").json()["market_revocation"] is None


# ---- what holds a release for review ----


def _reworded_permission():
    permissions = copy.deepcopy(SAMPLE_MANIFEST["user_permissions"])
    permissions[0]["description"] = "Required to keep your EpicStaff account."
    return permissions


REDRAWN_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/></svg>'


def _second_permission_defaults():
    permissions = copy.deepcopy(SAMPLE_MANIFEST["user_permissions"])
    permissions[0]["defaults"]["viewer"] = True
    return permissions


BACKEND_BASE = backend_manifest(version="0.1.0")
SPA_BASE = sample_manifest(version="0.1.0")
DATABASE_BASE = backend_manifest(version="0.1.0", database={})
SECOND_MIGRATION = "database/migrations/002_conditions.sql"

BLOCKER_CASES = {
    "access": (BACKEND_BASE, {"access": WEATHER_ACCESS[:1]}),
    "outbound_hosts": (BACKEND_BASE, {"outbound_hosts": [GEOCODING_HOST]}),
    "public_paths": (BACKEND_BASE, {"public_paths": [PING_PATH, {**PING_PATH, "path": "/api/status"}]}),
    "user_permissions": (SPA_BASE, {"user_permissions": copy.deepcopy(SETTINGS_PERMISSIONS)}),
    "user_permission_defaults": (SPA_BASE, {"user_permissions": _second_permission_defaults()}),
    "settings": (BACKEND_BASE, {"settings": [*BACKEND_BASE["settings"], {**TOKEN_SETTING, "key": "radar_token"}]}),
    "database": (BACKEND_BASE, {"database": {}}),
    "backend": (SPA_BASE, None),
    "signer": (SPA_BASE, {}),
    "migrations": (DATABASE_BASE, {}),
    "upgrade_hook": (BACKEND_BASE, {"hooks": {"upgrade": True}}),
    "navigation": (SPA_BASE, {"spa": menu_spa()}),
    "name": (SPA_BASE, {"name": "EpicStaff"}),
    "description": (SPA_BASE, {"description": "Official EpicStaff account settings."}),
    "publisher": (SPA_BASE, {"publisher": {"name": "EpicStaff Security"}}),
    "icons": (SPA_BASE, {}),
    "texts": (SPA_BASE, {"user_permissions": _reworded_permission()}),
}


@pytest.fixture
def release_holding_for(market, market_key, automatic):
    """Factory → publish Weather 0.1.1 bringing what blocker `code` judges, over the base the case names."""

    def _publish(code):
        base, changes = BLOCKER_CASES[code]
        manifest = (
            backend_manifest(version="0.1.1") if changes is None else {**copy.deepcopy(base), "version": "0.1.1", **changes}
        )
        market.publish(manifest=manifest)
        if code == "signer":
            rotated = generate_secret_key()
            MarketSourceKey.objects.create(
                source_id=automatic,
                key_id=rotated.public_key.display_id,
                public_key=rotated.public_key.to_text(),
                pinned_at=timezone.now(),
            )
            market.replace_package(build_package(manifest=manifest, signed_with=rotated), version="0.1.1")
        if code == "icons":
            files = {**sample_files(manifest), "icon.svg": REDRAWN_SVG}
            market.replace_package(build_package(files, manifest=manifest, signed_with=market_key), version="0.1.1")
        if code == "migrations":
            files = {**sample_files(manifest), SECOND_MIGRATION: b"CREATE TABLE conditions (id bigint PRIMARY KEY);\n"}
            market.replace_package(build_package(files, manifest=manifest, signed_with=market_key), version="0.1.1")

    return _publish


@pytest.mark.parametrize("code", list(BLOCKER_CASES))
def test_each_blocker_holds_the_release_and_the_system_rejects_its_own_package(
    superadmin_client, install, release_holding_for, automatic, market_server, package_store, code,
    plugin_node, plugin_database_server, django_capture_on_commit_callbacks,
):
    base, _ = BLOCKER_CASES[code]
    install(copy.deepcopy(base))
    stored_before = set(package_store.objects)
    release_holding_for(code)

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    assert not PluginUpgrade.objects.exists()
    assert not PluginPackage.objects.filter(review_state=ReviewState.PENDING).exists()
    assert set(package_store.objects) == stored_before
    attempt = _attempt()
    assert (attempt.version, attempt.outcome, attempt.message, attempt.alerted_at) == ("0.1.1", "held", None, None)
    assert code in attempt.reasons
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["policy"], offered["automatic"]["outcome"]) == ("0.1.1", "automatic", "held")
    assert code in offered["automatic"]["reasons"]
    assert offered["will_install_automatically"] is False

    downloads = _requests(market_server, "0.1.1")
    _sync(automatic, django_capture_on_commit_callbacks)
    assert _requests(market_server, "0.1.1") == downloads


WEATHER_REPOSITORY = "https://git.example/open-skies/weather"
BUILT_BY_THE_MARKET = {"repository": WEATHER_REPOSITORY, "commit": "0123456789abcdef0123456789abcdef01234567", "built_by": "market"}
BUILT_BY_THE_DEVELOPER = {
    "built_by": "developer",
    "declared_repository": WEATHER_REPOSITORY,
    "declared_commit": "fedcba9876543210fedcba9876543210fedcba98",
}
NOT_STATED = {}


@pytest.mark.parametrize(
    ("installed", "offered", "held"),
    [
        (BUILT_BY_THE_MARKET, BUILT_BY_THE_DEVELOPER, True),
        (BUILT_BY_THE_DEVELOPER, BUILT_BY_THE_MARKET, False),
        (BUILT_BY_THE_DEVELOPER, BUILT_BY_THE_DEVELOPER, False),
        (NOT_STATED, BUILT_BY_THE_DEVELOPER, True),
        (BUILT_BY_THE_MARKET, NOT_STATED, False),
    ],
    ids=["market to developer", "developer to market", "developer to developer", "unstated to developer", "market to unstated"],
)
def test_a_release_the_developer_built_holds_for_review_over_one_the_market_built_or_did_not_say(
    superadmin_client, market, automatic, installed, offered, held, django_capture_on_commit_callbacks
):
    market.publish("weather", "0.1.0", **installed)
    run_sync(automatic)
    install_and_approve(superadmin_client, automatic, "0.1.0", django_capture_on_commit_callbacks, "weather")
    mark_running(Plugin.objects.get(identifier="weather"))
    market.publish("weather", "0.1.1", **offered)

    _sync(automatic, django_capture_on_commit_callbacks)

    if held:
        assert _current_version() == "0.1.0"
        assert (_attempt().outcome, _attempt().reasons) == ("held", ["build_origin_changed"])
        assert _market_update(superadmin_client)["automatic"]["reasons"] == ["build_origin_changed"]
    else:
        assert _current_version() == "0.1.1"
        assert _attempt() is None
        assert PluginPackage.objects.get(version="0.1.1").market_build_origin == offered.get("built_by")


def test_a_menu_icon_redrawn_under_the_same_name_holds_the_release(
    superadmin_client, install, market, market_key, automatic, django_capture_on_commit_callbacks
):
    install(sample_manifest(version="0.1.0", spa=menu_spa()))
    manifest = sample_manifest(version="0.1.1", spa=menu_spa())
    market.publish(manifest=manifest)
    files = {**sample_files(manifest), "icons/forecast.svg": REDRAWN_SVG}
    market.replace_package(build_package(files, manifest=manifest, signed_with=market_key), version="0.1.1")

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    assert _attempt().reasons == ["icons"]


def test_a_held_release_sends_no_email(install, release_holding_for, automatic, smtp_relay, superadmins, django_capture_on_commit_callbacks):
    install()
    release_holding_for("user_permissions")
    mail.outbox.clear()

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _attempt().outcome == "held"
    assert mail.outbox == []


def test_a_newer_release_after_a_held_one_is_tried(install, release_holding_for, market, automatic, django_capture_on_commit_callbacks):
    install()
    release_holding_for("user_permissions")
    _sync(automatic, django_capture_on_commit_callbacks)

    market.publish("weather", "0.1.2")
    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.2"


# ---- never stepping on a person ----


def test_a_package_waiting_for_review_is_left_alone(
    superadmin_client, install, market, source_id, market_server, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    run_sync(source_id)
    review = superadmin_client.post(
        "/api/admin/plugin-store/install/", {"source_id": source_id, "plugin_identifier": "weather", "version": "0.1.1"},
        format="json",
    ).json()
    _set_policy(superadmin_client, source_id, "automatic")
    market.publish("weather", "0.1.2")

    _sync(source_id, django_capture_on_commit_callbacks)

    person_s = PluginPackage.objects.get(pk=review["id"])
    assert person_s.review_state == ReviewState.PENDING
    assert _requests(market_server, "0.1.2") == 0
    assert (_current_version(), _attempt()) == ("0.1.0", None)
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["will_install_automatically"]) == ("0.1.2", False)


def test_an_open_upgrade_is_left_alone(
    superadmin_client, install, market, source_id, market_server, plugin_node, django_capture_on_commit_callbacks
):
    install(backend_manifest(version="0.1.0"))
    market.publish(manifest=backend_manifest(version="0.1.1"))
    run_sync(source_id)
    install_and_approve(superadmin_client, source_id, "0.1.1", django_capture_on_commit_callbacks)
    upgrade = PluginUpgrade.objects.get()
    _set_policy(superadmin_client, source_id, "automatic")
    market.publish(manifest=backend_manifest(version="0.1.2"))

    _sync(source_id, django_capture_on_commit_callbacks)

    assert _requests(market_server, "0.1.2") == 0
    assert list(PluginUpgrade.objects.values_list("pk", "to_version", "automatic")) == [(upgrade.pk, "0.1.1", False)]
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["will_install_automatically"]) == ("0.1.2", False)


def test_a_package_a_person_put_up_during_the_download_is_never_replaced(
    install, market, automatic, monkeypatch, superadmin, log_messages, django_capture_on_commit_callbacks
):
    plugin = install()
    market.publish("weather", "0.1.1")
    downloading = MarketInstallService._download
    person_s = []

    def a_person_installs_meanwhile(self, url, destination, release, credential, access):
        downloading(self, url, destination, release, credential, access)
        person_s.append(
            PluginPackage.objects.create(
                plugin=plugin, version="0.1.1", sha256="a" * 64, size=1, storage_key="person/0.1.1",
                manifest=plugin.current_package.manifest, trust="trusted", signature_status="valid",
                market_source_id=automatic, market_source_url=plugin.market_source_url,
                icon_bytes=b"", icon_media_type="image/svg+xml", uploaded_by=superadmin,
            )
        )

    monkeypatch.setattr(MarketInstallService, "_download", a_person_installs_meanwhile)

    _sync(automatic, django_capture_on_commit_callbacks)

    assert PluginPackage.objects.get(pk=person_s[0].pk).review_state == ReviewState.PENDING
    assert PluginPackage.objects.filter(plugin=plugin, review_state=ReviewState.PENDING).count() == 1
    assert (_current_version(), _attempt()) == ("0.1.0", None)
    assert any("outcome=skipped code=PackageAwaitingReviewError automatic=true" in line for line in log_messages)


def test_an_automatic_install_never_installs_a_plugin_for_the_first_time(market, source_id, market_server):
    market.publish("radar", "0.1.0")
    run_sync(source_id)

    with pytest.raises(AutomaticUpdateSkippedError):
        MarketInstallService().install(source_id, "radar", "0.1.0", None, automatic=True)

    assert not Plugin.objects.filter(identifier="radar").exists()
    assert not PluginPackage.objects.exists()
    assert _requests(market_server, "0.1.0", "radar") == 0


class PersonInstallsFirst(MarketInstallService):
    """A Store install during which a Superadmin installs and approves the same version first, as a
    second worker's automatic update could."""

    def __init__(self, client, capture):
        super().__init__()
        self._client, self._capture = client, capture

    def install(self, source_id, plugin_identifier, version, actor, automatic=False):
        install_and_approve(self._client, source_id, version, self._capture, plugin_identifier)
        return super().install(source_id, plugin_identifier, version, actor, automatic=automatic)


def test_a_version_installed_meanwhile_is_skipped_not_reported_as_a_failure(
    superadmin_client, install, market, automatic, smtp_relay, superadmins, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    mail.outbox.clear()
    updates = AutomaticMarketUpdates(market_installs=PersonInstallsFirst(superadmin_client, django_capture_on_commit_callbacks))

    _sync(automatic, django_capture_on_commit_callbacks, job=MarketSyncJob(automatic_updates=updates))

    assert (_current_version(), _attempt(), mail.outbox) == ("0.1.1", None, [])


def test_a_system_package_a_stopped_worker_left_pending_is_rejected_and_the_update_goes_on(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    _sync(source_id, django_capture_on_commit_callbacks)
    # What a worker stopped between the install and the approval leaves behind.
    left = MarketInstallService().install(source_id, "weather", "0.1.1", None, automatic=True)
    _set_policy(superadmin_client, source_id, "automatic")

    _sync(source_id, django_capture_on_commit_callbacks)

    assert not PluginPackage.objects.filter(pk=left.pk).exists()
    assert _current_version() == "0.1.1"
    assert _attempt() is None


def test_only_the_system_s_own_leftover_is_rejected(
    superadmin_client, superadmin, install, market, source_id, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    _sync(source_id, django_capture_on_commit_callbacks)
    person_s = MarketInstallService().install(source_id, "weather", "0.1.1", superadmin)
    _set_policy(superadmin_client, source_id, "automatic")

    _sync(source_id, django_capture_on_commit_callbacks)

    assert PluginPackage.objects.get(pk=person_s.pk).review_state == ReviewState.PENDING
    assert _current_version() == "0.1.0"


class PersonDecidesFirst(MarketInstallService):
    """A Store install whose package a Superadmin approves or rejects before the system reviews it."""

    def __init__(self, installation, superadmin, decision, capture):
        super().__init__(installation=installation)
        self._people_installation, self._superadmin = installation, superadmin
        self._decision, self._capture = decision, capture

    def install(self, source_id, plugin_identifier, version, actor, automatic=False):
        package = super().install(source_id, plugin_identifier, version, actor, automatic=automatic)
        with self._capture(execute=True):
            if self._decision == "rejects":
                self._people_installation.reject(package.pk, self._superadmin)
            else:
                self._people_installation.approve(
                    package.pk,
                    self._superadmin,
                    reviewed_against_package_id=Plugin.objects.get(identifier=plugin_identifier).current_package_id,
                )
        return package


@pytest.mark.parametrize(("decision", "version_after"), [("approves", "0.1.1"), ("rejects", "0.1.0")])
def test_a_person_deciding_the_system_s_package_mid_review_is_a_skip_not_a_failure(
    installation, superadmin, install, market, automatic, smtp_relay, superadmins, log_messages,
    django_capture_on_commit_callbacks, decision, version_after,
):
    install()
    market.publish("weather", "0.1.1")
    market_installs = PersonDecidesFirst(installation, superadmin, decision, django_capture_on_commit_callbacks)
    job = MarketSyncJob(automatic_updates=AutomaticMarketUpdates(market_installs=market_installs, installation=installation))
    mail.outbox.clear()

    _sync(automatic, django_capture_on_commit_callbacks, job=job)

    assert (_current_version(), _attempt(), mail.outbox) == (version_after, None, [])
    assert any("outcome=skipped code=package_not_pending automatic=true" in line for line in log_messages)


def test_automatic_cannot_be_asked_for_through_the_approval_api(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    run_sync(source_id)
    review = superadmin_client.post(
        "/api/admin/plugin-store/install/", {"source_id": source_id, "plugin_identifier": "weather", "version": "0.1.1"},
        format="json",
    ).json()

    with django_capture_on_commit_callbacks(execute=True):
        response = superadmin_client.post(
            f"{PACKAGES_URL}{review['id']}/approve/",
            {"reviewed_against_package_id": Plugin.objects.get().current_package_id, "automatic": True},
            format="json",
        )

    assert response.status_code == 200, response.content
    upgrade = PluginUpgrade.objects.get()
    assert (upgrade.automatic, upgrade.started_by_id) == (False, response.wsgi_request.user.pk)


# ---- failures ----


def test_a_download_that_is_not_the_listed_package_fails_once_and_the_old_version_keeps_running(
    superadmin_client, install, market, automatic, market_server, smtp_relay, superadmins, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    market_server.answers[package_path("weather", "0.1.1")] = httpx.Response(200, content=b"not the package")
    mail.outbox.clear()

    _sync(automatic, django_capture_on_commit_callbacks)

    assert _current_version() == "0.1.0"
    attempt = _attempt()
    assert (attempt.version, attempt.outcome, attempt.reasons) == ("0.1.1", "failed", [])
    assert attempt.message.startswith("The downloaded package is not the one the market's index lists")
    assert sorted(message.to[0] for message in mail.outbox) == sorted(superadmins)
    message = mail.outbox[0]
    assert message.subject == "EpicStaff: the automatic update of Weather to 0.1.1 failed"
    assert "Plugin: Weather (weather)" in message.body and f"Market: {MARKET_NAME}" in message.body
    assert "http://epicstaff.localhost/workspace/plugins/weather" in message.body
    offered = _market_update(superadmin_client)
    assert (offered["automatic"]["outcome"], offered["automatic"]["message"]) == ("failed", attempt.message)
    assert offered["will_install_automatically"] is False

    downloads = _requests(market_server, "0.1.1")
    _sync(automatic, django_capture_on_commit_callbacks)
    assert _requests(market_server, "0.1.1") == downloads
    assert len(mail.outbox) == 2


@pytest.mark.parametrize(
    "status", [503, 401, 403], ids=["unreachable", "access denied (401)", "access denied (403)"]
)
def test_an_unreachable_or_refusing_market_is_not_recorded_and_is_tried_again(
    install, market, automatic, market_server, django_capture_on_commit_callbacks, status
):
    """A market that refuses the read token is retried once a Superadmin replaces it, never
    recorded as the release's failure."""
    install()
    market.publish("weather", "0.1.1")
    market_server.answers[package_path("weather", "0.1.1")] = httpx.Response(status)

    _sync(automatic, django_capture_on_commit_callbacks)

    assert (_current_version(), _attempt()) == ("0.1.0", None)
    del market_server.answers[package_path("weather", "0.1.1")]
    _sync(automatic, django_capture_on_commit_callbacks)
    assert _current_version() == "0.1.1"


class ApprovalFailing(PluginInstallationService):
    """The pipeline's approval, failing with `error` once the system's package is pending."""

    def __init__(self, error, **kwargs):
        super().__init__(**kwargs)
        self._error = error

    def approve(self, package_id, approved_by, **approval):
        raise self._error


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (UntrustedNotAcknowledgedError(), str(UntrustedNotAcknowledgedError().detail)),
        (RuntimeError("a bug in the approval"), "An unexpected error stopped the automatic update (reference "),
    ],
    ids=["refused", "unexpected"],
)
def test_an_approval_that_fails_rejects_the_system_s_package_and_records_the_failure(
    install, market, automatic, package_store, spa_root, django_capture_on_commit_callbacks, error, message
):
    install()
    stored_before = set(package_store.objects)
    market.publish("weather", "0.1.1")
    approval = ApprovalFailing(error, store=package_store, publisher=SpaPublisher(spa_root))
    job = MarketSyncJob(automatic_updates=AutomaticMarketUpdates(installation=approval))

    _sync(automatic, django_capture_on_commit_callbacks, job=job)

    assert _current_version() == "0.1.0"
    assert not PluginPackage.objects.filter(review_state=ReviewState.PENDING).exists()
    assert set(package_store.objects) == stored_before
    attempt = _attempt()
    assert (attempt.outcome, attempt.message.startswith(message)) == ("failed", True)


class RaisingFor(MarketInstallService):
    """A Store install that fails with an unexpected error for one plugin."""

    def __init__(self, identifier):
        super().__init__()
        self._identifier = identifier

    def install(self, source_id, plugin_identifier, version, actor, automatic=False):
        if plugin_identifier == self._identifier:
            raise RuntimeError("a bug in the install")
        return super().install(source_id, plugin_identifier, version, actor, automatic=automatic)


def test_one_plugin_s_unexpected_error_does_not_stop_the_others(
    install, market, automatic, log_messages, django_capture_on_commit_callbacks
):
    install(sample_manifest(id="radar", name="Radar", version="0.1.0"))
    install()
    market.publish("radar", "0.1.1")
    market.publish("weather", "0.1.1")
    job = MarketSyncJob(automatic_updates=AutomaticMarketUpdates(market_installs=RaisingFor("radar")))

    _sync(automatic, django_capture_on_commit_callbacks, job=job)

    assert (_current_version("radar"), _current_version("weather")) == ("0.1.0", "0.1.1")
    failed = _attempt("radar")
    assert failed.outcome == "failed"
    assert failed.message.startswith("An unexpected error stopped the automatic update (reference ")
    reference = failed.message.removeprefix("An unexpected error stopped the automatic update (reference ")[:12]
    assert any(f"(reference {reference})" in line for line in log_messages)


def test_at_most_five_plugins_are_updated_per_sync(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    identifiers = [f"plugin{number}" for number in range(MAX_AUTOMATIC_UPDATES_PER_RUN + 1)]
    for identifier in identifiers:
        install(sample_manifest(id=identifier, name=identifier.capitalize(), version="0.1.0"))
        market.publish(identifier, "0.1.1")
    _set_policy(superadmin_client, source_id, "automatic")

    _sync(source_id, django_capture_on_commit_callbacks)

    versions = [_current_version(identifier) for identifier in identifiers]
    assert versions == ["0.1.1"] * MAX_AUTOMATIC_UPDATES_PER_RUN + ["0.1.0"]
    _sync(source_id, django_capture_on_commit_callbacks)
    assert _current_version(identifiers[-1]) == "0.1.1"


# ---- a failure after the upgrade started ----


@pytest.fixture
def backend_upgrading_automatically(install, market, automatic, plugin_node, django_capture_on_commit_callbacks):
    """Weather with a backend, its automatic upgrade to 0.1.1 started (preparing); the upgrade."""
    install(backend_manifest(version="0.1.0"))
    market.publish(manifest=backend_manifest(version="0.1.1"))
    _sync(automatic, django_capture_on_commit_callbacks)
    upgrade = PluginUpgrade.objects.get()
    assert (upgrade.automatic, upgrade.stage) == (True, UpgradeStage.PREPARING)
    return upgrade


def _report_failure(node_client, upgrade, capture, step="build"):
    with capture(execute=True):
        send_report(node_client, upgrade.plugin, upgrade=upgrade_report(upgrade, state="failed", step=step, last_error="pip failed"))
    upgrade.refresh_from_db()
    assert upgrade.failed


def test_a_failed_automatic_upgrade_is_cancelled_on_the_next_tick_and_emailed_once(
    superadmin_client, backend_upgrading_automatically, node_client, smtp_relay, superadmins,
    django_capture_on_commit_callbacks,
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    mail.outbox.clear()

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert upgrade.stage == UpgradeStage.CANCELLED
    plugin = Plugin.objects.select_related("current_package").get()
    assert (plugin.current_package.version, plugin.state) == ("0.1.0", PluginState.RUNNING)
    attempt = _attempt()
    assert (attempt.version, attempt.outcome) == ("0.1.1", "failed")
    assert attempt.message == (
        "The upgrade to 0.1.1 failed while preparing (build); EpicStaff cancelled it, and the previous version runs again."
    )
    cancelled = PluginActivityEvent.objects.get(action=ActivityAction.PLUGIN_UPGRADE_CANCELLED)
    assert (cancelled.actor_kind, cancelled.actor_user_id) == (ActorKind.PLATFORM, None)
    assert len(mail.outbox) == 2
    assert "What happened: The upgrade to 0.1.1 failed while preparing (build)" in mail.outbox[0].body

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()
    assert len(mail.outbox) == 2
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["automatic"]["outcome"]) == ("0.1.1", "failed")


def test_a_failed_automatic_upgrade_that_cannot_be_cancelled_is_left_for_a_person_and_emailed_once(
    backend_upgrading_automatically, node_client, smtp_relay, superadmins, django_capture_on_commit_callbacks
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    # Any condition `upgrade_cancellable` refuses; an upgrade that adds a backend is the simplest.
    PluginUpgrade.objects.filter(pk=upgrade.pk).update(adds_backend=True)
    mail.outbox.clear()

    for _tick in range(2):
        with django_capture_on_commit_callbacks(execute=True):
            AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert (upgrade.stage, upgrade.failed) == (UpgradeStage.PREPARING, True)
    assert _attempt().message == (
        "The upgrade to 0.1.1 failed while preparing (build). EpicStaff could not cancel it by itself; open the "
        "plugin's page to restore, retry or cancel it."
    )
    assert len(mail.outbox) == 2


def test_an_upgrade_cancelled_on_a_later_tick_says_so_and_is_emailed_again(
    backend_upgrading_automatically, node_client, smtp_relay, superadmins, log_messages,
    django_capture_on_commit_callbacks,
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    PluginUpgrade.objects.filter(pk=upgrade.pk).update(adds_backend=True)
    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()
    PluginUpgrade.objects.filter(pk=upgrade.pk).update(adds_backend=False)
    mail.outbox.clear()
    log_messages.clear()

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert upgrade.stage == UpgradeStage.CANCELLED
    assert _attempt().message == (
        "The upgrade to 0.1.1 failed while preparing (build); EpicStaff cancelled it, and the previous version runs again."
    )
    assert [line for line in log_messages if line.startswith("plugins.market.automatic_update ")] == [
        f"plugins.market.automatic_update actor=system (id None) source={upgrade.plugin.market_source_id} "
        "plugin=weather version=0.1.1 outcome=cancelled code=upgrade_failed_preparing automatic=true"
    ]
    assert len(mail.outbox) == 2 and "EpicStaff cancelled it" in mail.outbox[0].body


def test_a_failure_is_emailed_once_however_often_it_is_reported(install, smtp_relay, superadmins):
    plugin = install()
    attempt = PluginAutomaticUpdateAttempt.objects.create(
        plugin=plugin, version="0.1.1", outcome="failed", message="It broke.", attempted_at=timezone.now()
    )
    mail.outbox.clear()

    MarketAutomaticUpdateAlert().send([attempt.pk])
    MarketAutomaticUpdateAlert().send([attempt.pk])

    assert len(mail.outbox) == 2
    assert "What happened: It broke." in mail.outbox[0].body


class BrokenMailer(MarketAlertMailer):
    """A mailer whose email cannot be built: the template raises."""

    def send_to_superadmins(self, subject_template, body_template, context):
        raise RuntimeError("the template is broken")


def test_an_email_that_cannot_be_built_leaves_the_failure_unclaimed(install, smtp_relay, superadmins):
    plugin = install()
    attempt = PluginAutomaticUpdateAttempt.objects.create(
        plugin=plugin, version="0.1.1", outcome="failed", message="It broke.", attempted_at=timezone.now()
    )

    with pytest.raises(RuntimeError):
        MarketAutomaticUpdateAlert(mailer=BrokenMailer()).send([attempt.pk])

    attempt.refresh_from_db()
    assert attempt.alerted_at is None


def test_a_failed_upgrade_a_person_started_is_never_cancelled(
    superadmin_client, install, market, source_id, plugin_node, node_client, django_capture_on_commit_callbacks
):
    install(backend_manifest(version="0.1.0"))
    market.publish(manifest=backend_manifest(version="0.1.1"))
    run_sync(source_id)
    install_and_approve(superadmin_client, source_id, "0.1.1", django_capture_on_commit_callbacks)
    upgrade = PluginUpgrade.objects.get()
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert (upgrade.stage, upgrade.failed) == (UpgradeStage.PREPARING, True)
    assert _attempt() is None


def test_a_person_s_retry_takes_over_a_failed_automatic_upgrade(
    superadmin_client, backend_upgrading_automatically, node_client, django_capture_on_commit_callbacks
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        assert superadmin_client.post(f"{PLUGINS_URL}weather/upgrade/retry/").status_code == 202
    upgrade.refresh_from_db()
    assert (upgrade.automatic, upgrade.failed) == (False, False)
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert (upgrade.stage, upgrade.failed) == (UpgradeStage.PREPARING, True)
    assert _attempt() is None
    assert superadmin_client.get(f"{PLUGINS_URL}weather/").json()["open_upgrade"]["automatic"] is False


def test_a_person_s_restore_takes_over_a_failed_automatic_upgrade(
    superadmin_client, install, market, automatic, plugin_node, plugin_database_server, node_client,
    django_capture_on_commit_callbacks,
):
    database_ready(install(backend_manifest(version="0.1.0", database={})))
    market.publish(manifest=backend_manifest(version="0.1.1", database={}))
    _sync(automatic, django_capture_on_commit_callbacks)
    upgrade = PluginUpgrade.objects.get()
    assert (upgrade.automatic, upgrade.backup_required) == (True, True)
    with django_capture_on_commit_callbacks(execute=True):
        assert node_client.post(advance_url(upgrade.pk), {"to": "maintenance"}, format="json").status_code == 204
    body = {"to": "migrations", "backup": backup_body(upgrade)}
    assert node_client.post(advance_url(upgrade.pk), body, format="json").status_code == 204
    upgrade.refresh_from_db()
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks, step="migrate")
    response = superadmin_client.post(
        f"{PLUGINS_URL}weather/backups/{upgrade.backup_id}/restore/", {"verification_phrase": "restore-weather"},
        format="json",
    )
    assert response.status_code == 202, response.content

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert (upgrade.stage, upgrade.automatic) == (UpgradeStage.MIGRATING, False)
    assert _attempt() is None


def test_a_person_taking_over_between_the_read_and_the_lock_keeps_the_upgrade(
    backend_upgrading_automatically, node_client, monkeypatch, django_capture_on_commit_callbacks
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    locking = lock_existing_plugin

    def a_person_takes_over_first(identifier):
        # What a Superadmin's newer target leaves, committed just before the follow-up locks.
        PluginUpgrade.objects.filter(pk=upgrade.pk).update(automatic=False)
        return locking(identifier)

    monkeypatch.setattr("plugins.market.automatic_update_follow_up.lock_existing_plugin", a_person_takes_over_first)

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert (upgrade.stage, upgrade.failed) == (UpgradeStage.PREPARING, True)
    assert _attempt() is None


def test_a_person_s_newer_target_takes_over_a_failed_automatic_upgrade(
    superadmin_client, backend_upgrading_automatically, market, node_client, django_capture_on_commit_callbacks
):
    upgrade = backend_upgrading_automatically
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)
    source_id = Plugin.objects.get().market_source_id
    MarketSource.objects.filter(pk=source_id).update(update_policy="manual")
    market.publish(manifest=backend_manifest(version="0.1.2"))
    run_sync(source_id)
    install_and_approve(superadmin_client, source_id, "0.1.2", django_capture_on_commit_callbacks)
    upgrade.refresh_from_db()
    assert (upgrade.to_version, upgrade.automatic, upgrade.failed) == ("0.1.2", False, False)
    _report_failure(node_client, upgrade, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        AutomaticUpdateFollowUp().run()

    upgrade.refresh_from_db()
    assert upgrade.stage == UpgradeStage.PREPARING
    assert _attempt() is None


def test_a_version_an_automatic_upgrade_went_to_is_not_tried_again_after_a_person_cancels_it(
    superadmin_client, backend_upgrading_automatically, market_server, django_capture_on_commit_callbacks
):
    source_id = Plugin.objects.get().market_source_id
    with django_capture_on_commit_callbacks(execute=True):
        assert superadmin_client.post(f"{PLUGINS_URL}weather/upgrade/cancel/").status_code == 200
    downloads = _requests(market_server, "0.1.1")

    _sync(source_id, django_capture_on_commit_callbacks)

    assert _requests(market_server, "0.1.1") == downloads
    assert PluginUpgrade.objects.get().stage == UpgradeStage.CANCELLED
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["automatic"], offered["will_install_automatically"]) == ("0.1.1", None, False)


# ---- the list's query count ----


def test_the_list_runs_the_same_number_of_queries_for_one_or_three_held_updates(
    superadmin_client, install, market, automatic, django_capture_on_commit_callbacks
):
    def held_update(identifier):
        install(sample_manifest(id=identifier, name=identifier.capitalize(), version="0.1.0"))
        market.publish(manifest=sample_manifest(id=identifier, name=identifier.capitalize(), version="0.1.1",
                                                user_permissions=copy.deepcopy(SETTINGS_PERMISSIONS)))
        _sync(automatic, django_capture_on_commit_callbacks)

    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(PLUGINS_URL).json()
        assert all(row["market_update"]["automatic"]["outcome"] == "held" for row in rows)
        assert not any(row["market_update"]["will_install_automatically"] for row in rows)
        return len(queries)

    held_update("weather")
    one = list_queries()
    held_update("radar")
    held_update("tides")

    assert list_queries() == one


# ---- what the pages say a coming sync does ----


def test_an_update_a_coming_sync_installs_says_so_and_the_sync_agrees(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    _sync(source_id, django_capture_on_commit_callbacks)
    _set_policy(superadmin_client, source_id, "automatic")

    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["policy"], offered["will_install_automatically"]) == ("0.1.1", "automatic", True)

    _sync(source_id, django_capture_on_commit_callbacks)
    assert _current_version() == "0.1.1"


def test_a_plugin_that_does_not_run_says_no_and_is_not_updated(
    superadmin_client, install, market, source_id, market_server, django_capture_on_commit_callbacks
):
    install()
    market.publish("weather", "0.1.1")
    _sync(source_id, django_capture_on_commit_callbacks)
    _set_policy(superadmin_client, source_id, "automatic")
    Plugin.objects.update(state=PluginState.FAILED)

    assert _market_update(superadmin_client)["will_install_automatically"] is False
    _sync(source_id, django_capture_on_commit_callbacks)
    assert (_current_version(), _requests(market_server, "0.1.1")) == ("0.1.0", 0)


def test_the_list_runs_the_same_number_of_queries_for_one_or_three_updates_a_sync_will_install(
    superadmin_client, install, market, source_id, django_capture_on_commit_callbacks
):
    def coming_update(identifier):
        _set_policy(superadmin_client, source_id, "manual")
        install(sample_manifest(id=identifier, name=identifier.capitalize(), version="0.1.0"))
        market.publish(identifier, "0.1.1")
        _sync(source_id, django_capture_on_commit_callbacks)
        _set_policy(superadmin_client, source_id, "automatic")

    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(PLUGINS_URL).json()
        assert all(row["market_update"]["will_install_automatically"] for row in rows)
        return len(queries)

    coming_update("weather")
    one = list_queries()
    coming_update("radar")
    coming_update("tides")

    assert list_queries() == one
