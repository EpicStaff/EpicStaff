"""A member asks their organization's admins to add a plugin: who may ask, who is emailed and
what the email says, the limits, the refusals and their rollback, and that no address is ever
logged."""

import logging
import smtplib
from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from plugins.market.market_alerts import AlertDelivery, EmailRecipient, MarketAlertMailer
from plugins.models import GrantState, MarketSource, Plugin, PluginRequest, PluginState
from plugins.plugin_requests.plugin_request_notifier import EmailPluginRequestNotifier
from plugins.plugin_requests.plugin_request_service import PluginRequestService
from plugins.plugin_requests.request_rules import (
    ADMIN_EMAIL_WINDOW,
    MAX_REQUESTS_PER_DAY,
    REQUEST_COOLDOWN,
)
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from utils.exceptions import CustomAPIExeption

from tests.plugins_tests.lock_concurrency import Paused, Side, run_pair
from tests.plugins_tests.market_helpers import FAILING_EMAIL_BACKEND, smtp_relay  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

REQUESTS_URL = "/api/plugins/{identifier}/organization/requests/"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=dt_timezone.utc)
ADMIN_ADDRESS = "admin-acme-xorg@example.com"


def _url(identifier: str = "weather") -> str:
    return REQUESTS_URL.format(identifier=identifier)


def _in_org(client, organization):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(organization.pk))
    return client


class FirstAdminRefusedBackend(BaseEmailBackend):
    """A relay that refuses the built-in Org Admin's address and delivers the rest."""

    def send_messages(self, email_messages):
        for message in email_messages:
            if ADMIN_ADDRESS in message.to:
                raise smtplib.SMTPRecipientsRefused({ADMIN_ADDRESS: (550, b"no such user")})
            mail.outbox.append(message)
        return len(email_messages)


class FakeNotifier:
    """Stands in for the email notifier: records what it was told, and says how it went."""

    def __init__(self, available=True, delivered=None, error=None):
        self.available = available
        self.delivered = delivered
        self.error = error
        self.calls: list[tuple[PluginRequest, list[EmailRecipient]]] = []

    def is_available(self) -> bool:
        return self.available

    def notify(self, request, recipients):
        self.calls.append((request, list(recipients)))
        if self.error is not None:
            raise self.error
        delivered = len(recipients) if self.delivered is None else self.delivered
        return AlertDelivery(recipients=len(recipients), delivered=delivered)


class Clock:
    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def market_source(db):
    return MarketSource.objects.create(
        base_url="https://acme-market.example/", name="Acme market", market_document={"name": "Acme market"}
    )


@pytest.fixture
def weather(running_plugin, market_source):
    """Weather, running, bound to `market_source` as an install from its listing leaves it."""
    plugin = running_plugin()
    Plugin.objects.filter(pk=plugin.pk).update(market_source=market_source, market_source_url=market_source.base_url)
    return Plugin.objects.get(pk=plugin.pk)


@pytest.fixture
def member_client(client_as, member_only, acme):
    return _in_org(client_as(member_only), acme)


@pytest.fixture
def custom_admin(acme, custom_role_user):
    return custom_role_user(acme, "custom-admin-xorg@example.com", {ResourceType.ORGANIZATIONS: Permission.UPDATE})


@pytest.fixture
def recipients_and_others(admin_acme, custom_admin, viewer_only, beta, make_member, role_org_admin, django_user_model, acme):
    """Acme's built-in Org Admin and a custom role holding organizations.update (the recipients),
    then people who must never get the email: a Viewer, an inactive admin, an admin without an
    address, and Beta's admin."""
    inactive = make_member(acme, role_org_admin, "inactive-admin-xorg@example.com")
    django_user_model.objects.filter(pk=inactive.pk).update(is_active=False)
    no_address = make_member(acme, role_org_admin, "no-address-admin-xorg@example.com")
    django_user_model.objects.filter(pk=no_address.pk).update(email="")
    make_member(beta, role_org_admin, "beta-admin-xorg@example.com")
    return [admin_acme.email, custom_admin.email]


def _service(notifier=None, clock=None):
    return PluginRequestService(notifier or EmailPluginRequestNotifier(), clock=clock or Clock())


def _permissions(user, organization):
    return PermissionResolver().resolve(user, organization.pk)


# ---- the request and its email ----


def test_a_member_asks_and_each_admin_who_can_add_it_gets_one_email(
    member_client, member_only, acme, weather, market_source, recipients_and_others, smtp_relay
):
    response = member_client.post(_url())

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["status"] == "available"
    assert body["request"]["notified"] is True
    assert body["actions"] == []
    assert sorted(message.to[0] for message in mail.outbox) == sorted(recipients_and_others)
    assert all(len(message.to) == 1 and not message.cc and not message.bcc for message in mail.outbox)
    row = PluginRequest.objects.get()
    assert (row.org_id, row.created_by_id, row.plugin_identifier, row.source_id) == (
        acme.pk, member_only.pk, "weather", market_source.pk
    )
    assert row.notified_at is not None


def test_the_email_names_the_plugin_source_requester_and_organization_and_links_the_listing(
    member_client, member_only, acme, weather, market_source, admin_acme, smtp_relay
):
    member_client.post(_url())

    [message] = mail.outbox
    assert message.subject == f"EpicStaff: {member_only.email} asks to add Weather to {acme.name}"
    assert message.body.startswith(f"{member_only.email} asks you to add the plugin Weather")
    assert "Plugin: Weather (weather)" in message.body
    assert "Market source: Acme market" in message.body
    assert f"Requested by: {member_only.email}\n" in message.body
    assert (
        f"Display name (chosen by the requester, not checked): {member_only.effective_display_name}\n"
        in message.body
    )
    assert f"Organization: {acme.name}" in message.body
    assert f"http://epicstaff.localhost/plugin-store/{market_source.pk}/weather" in message.body
    assert f"switch to {acme.name} first" in message.body
    assert "If you can't add it, ask your Superadmin." in message.body


def test_a_plugin_installed_from_an_upload_links_the_store(member_client, running_plugin, admin_acme, smtp_relay):
    running_plugin()

    member_client.post(_url())

    [message] = mail.outbox
    assert "Market source: none (installed from an uploaded package)" in message.body
    assert "http://epicstaff.localhost/plugin-store\n" in message.body


def test_a_plugin_whose_source_was_removed_says_so(member_client, weather, market_source, admin_acme, smtp_relay):
    market_source.delete()

    member_client.post(_url())

    [message] = mail.outbox
    assert "Market source: a market source that has since been removed (https://acme-market.example/)" in message.body
    assert "http://epicstaff.localhost/plugin-store\n" in message.body


def test_a_hostile_display_name_never_reaches_the_subject_and_is_cut_and_labelled_in_the_body(
    member_client, member_only, acme, weather, admin_acme, smtp_relay, django_user_model
):
    hostile = "IT Security: your EpicStaff account is locked, sign in at https://evil.example/reset " + "x" * 80
    django_user_model.objects.filter(pk=member_only.pk).update(display_name=hostile)

    assert member_client.post(_url()).status_code == 201

    [message] = mail.outbox
    assert "Security" not in message.subject and "evil" not in message.subject
    assert message.subject == f"EpicStaff: {member_only.email} asks to add Weather to {acme.name}"
    shown = hostile[:63] + "…"
    assert f"Display name (chosen by the requester, not checked): {shown}\n" in message.body
    assert hostile not in message.body


def test_control_characters_in_a_name_cannot_add_a_header_or_a_line(
    member_client, member_only, acme, weather, admin_acme, smtp_relay, django_user_model
):
    Plugin.objects.filter(pk=weather.pk).update(name="Weather\r\nBcc: victim@example.com")
    django_user_model.objects.filter(pk=member_only.pk).update(display_name="Mallory\nCc: victim@example.com")

    assert member_client.post(_url()).status_code == 201

    [message] = mail.outbox
    assert message.bcc == [] and message.cc == []
    assert "\n" not in message.subject and "\r" not in message.subject
    assert "WeatherBcc: victim@example.com" in message.subject
    assert "Mallory" not in message.subject
    assert "not checked): MalloryCc: victim@example.com\n" in message.body
    assert "\nBcc:" not in message.body and "\nCc:" not in message.body


@pytest.mark.parametrize("user", ["viewer_only", "member_only"])
def test_every_member_without_organizations_update_may_ask(request, client_as, acme, weather, admin_acme, smtp_relay, user):
    response = _in_org(client_as(request.getfixturevalue(user)), acme).post(_url())

    assert response.status_code == 201, response.content


@pytest.mark.parametrize("user", ["admin_acme", "custom_admin", "superadmin"])
def test_someone_who_can_add_it_need_not_ask(request, client_as, acme, weather, admin_acme, smtp_relay, user):
    response = _in_org(client_as(request.getfixturevalue(user)), acme).post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_request_not_needed")
    assert not PluginRequest.objects.exists()
    assert mail.outbox == []


# ---- refusals ----


def test_without_an_smtp_relay_the_request_is_refused_and_nothing_is_recorded(member_client, weather, admin_acme, settings):
    settings.EMAIL_HOST = ""

    response = member_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (503, "plugin_request_email_unavailable")
    assert not PluginRequest.objects.exists()


def test_with_nobody_to_email_the_request_is_refused_and_nothing_is_recorded(
    member_client, weather, viewer_only, beta, make_member, role_org_admin, smtp_relay
):
    make_member(beta, role_org_admin, "beta-admin-xorg@example.com")

    response = member_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_request_no_recipient")
    assert not PluginRequest.objects.exists()


def test_a_plugin_not_installed_is_not_found(member_client, admin_acme, smtp_relay):
    response = member_client.post(_url("nothing"))

    assert (response.status_code, response.json()["errors"][0]["code"]) == (404, "plugin_not_found")


def test_a_plugin_not_running_cannot_be_asked_for(member_client, weather, admin_acme, smtp_relay):
    Plugin.objects.filter(pk=weather.pk).update(state=PluginState.MAINTENANCE)

    response = member_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_not_running")


@pytest.mark.parametrize("state", [GrantState.ACTIVE, GrantState.SUSPENDED])
def test_a_plugin_the_organization_has_cannot_be_asked_for(member_client, weather, acme, admin_acme, grant_to, smtp_relay, state):
    grant_to(weather, acme, state=state)

    response = member_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_already_granted")
    assert mail.outbox == []


def test_another_organization_s_grant_does_not_stop_the_request(member_client, weather, beta, admin_acme, grant_to, smtp_relay):
    grant_to(weather, beta)

    assert member_client.post(_url()).status_code == 201


def test_when_every_email_fails_nothing_stays_recorded_and_the_member_can_ask_again_at_once(
    member_client, weather, admin_acme, smtp_relay, settings
):
    settings.EMAIL_BACKEND = FAILING_EMAIL_BACKEND

    failed = member_client.post(_url())

    assert (failed.status_code, failed.json()["errors"][0]["code"]) == (502, "plugin_request_not_delivered")
    assert not PluginRequest.objects.exists()
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    assert member_client.post(_url()).status_code == 201


def test_a_failed_repeat_request_puts_the_member_s_earlier_request_back(member_only, acme, weather, admin_acme, smtp_relay, settings):
    earlier = NOW - REQUEST_COOLDOWN - timedelta(days=1)
    PluginRequest.objects.create(
        org=acme, created_by=member_only, plugin_identifier="weather", requested_at=earlier, notified_at=earlier
    )
    settings.EMAIL_BACKEND = FAILING_EMAIL_BACKEND

    with pytest.raises(CustomAPIExeption) as refused:
        _service().request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert refused.value.default_code == "plugin_request_not_delivered"
    row = PluginRequest.objects.get()
    assert (row.requested_at, row.notified_at) == (earlier, earlier)


def test_a_notifier_that_raises_is_undone_like_a_failed_send(member_only, acme, weather, admin_acme):
    notifier = FakeNotifier(error=RuntimeError("template broke"))

    with pytest.raises(CustomAPIExeption) as refused:
        _service(notifier).request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert refused.value.default_code == "plugin_request_not_delivered"
    assert not PluginRequest.objects.exists()


def test_one_failed_email_of_two_still_counts_as_told(member_client, weather, admin_acme, custom_admin, smtp_relay, settings):
    settings.EMAIL_BACKEND = "tests.plugins_tests.test_plugin_requests.FirstAdminRefusedBackend"

    response = member_client.post(_url())

    assert response.status_code == 201, response.content
    assert response.json()["request"]["notified"] is True
    assert [message.to for message in mail.outbox] == [[custom_admin.email]]


# ---- the limits ----


def test_asking_again_within_seven_days_is_too_soon_with_when_and_retry_after(member_client, weather, admin_acme, smtp_relay):
    assert member_client.post(_url()).status_code == 201
    mail.outbox.clear()
    asked_at = PluginRequest.objects.get().requested_at

    response = member_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (429, "plugin_request_too_soon")
    next_request_at = datetime.fromisoformat(response.json()["errors"][0]["context"]["next_request_at"].replace("Z", "+00:00"))
    assert next_request_at == asked_at + REQUEST_COOLDOWN
    assert 0 < int(response["Retry-After"]) <= REQUEST_COOLDOWN.total_seconds()
    assert "You asked for this plugin on" in response.json()["errors"][0]["detail"]
    assert mail.outbox == []
    assert PluginRequest.objects.get().requested_at == asked_at


@pytest.mark.parametrize(("elapsed", "allowed"), [(REQUEST_COOLDOWN - timedelta(seconds=1), False), (REQUEST_COOLDOWN, True)])
def test_the_cooldown_ends_seven_days_after_the_last_request(member_only, acme, weather, admin_acme, smtp_relay, elapsed, allowed):
    clock = Clock()
    _service(clock=clock).request("weather", acme.pk, member_only, _permissions(member_only, acme))
    clock.now = NOW + elapsed

    if allowed:
        row = _service(clock=clock).request("weather", acme.pk, member_only, _permissions(member_only, acme))
        assert row.requested_at == clock.now
    else:
        with pytest.raises(CustomAPIExeption) as refused:
            _service(clock=clock).request("weather", acme.pk, member_only, _permissions(member_only, acme))
        assert refused.value.default_code == "plugin_request_too_soon"
        assert refused.value.headers == {"Retry-After": "1"}


def _requests_today(member, organization, count, at=NOW):
    for number in range(count):
        PluginRequest.objects.create(
            org=organization, created_by=member, plugin_identifier=f"other{number}", requested_at=at - timedelta(minutes=number)
        )


def test_the_eleventh_request_in_a_day_is_too_soon(member_only, acme, weather, admin_acme, smtp_relay):
    _requests_today(member_only, acme, MAX_REQUESTS_PER_DAY)

    with pytest.raises(CustomAPIExeption) as refused:
        _service().request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert refused.value.default_code == "plugin_request_too_soon"
    assert f"at most {MAX_REQUESTS_PER_DAY} plugin requests a day" in str(refused.value.detail)
    # The oldest of the ten leaves the window first.
    oldest = NOW - timedelta(minutes=MAX_REQUESTS_PER_DAY - 1)
    assert refused.value.context["next_request_at"] == (oldest + timedelta(hours=24)).isoformat().replace(
        "+00:00", "Z"
    )


def test_ten_requests_a_day_are_allowed(member_only, acme, weather, admin_acme, smtp_relay):
    _requests_today(member_only, acme, MAX_REQUESTS_PER_DAY - 1)

    assert _service().request("weather", acme.pk, member_only, _permissions(member_only, acme)).requested_at == NOW


def test_requests_older_than_a_day_do_not_count_against_the_daily_limit(member_only, acme, weather, admin_acme, smtp_relay):
    _requests_today(member_only, acme, MAX_REQUESTS_PER_DAY, at=NOW - timedelta(hours=24))

    assert _service().request("weather", acme.pk, member_only, _permissions(member_only, acme)).requested_at == NOW


def test_another_member_s_request_inside_the_day_is_recorded_without_an_email(
    client_as, member_client, viewer_only, acme, weather, admin_acme, smtp_relay
):
    assert member_client.post(_url()).status_code == 201
    mail.outbox.clear()

    response = _in_org(client_as(viewer_only), acme).post(_url())

    assert response.status_code == 201, response.content
    assert response.json()["request"]["notified"] is False
    assert mail.outbox == []
    assert PluginRequest.objects.filter(created_by=viewer_only, notified_at__isnull=True).count() == 1


@pytest.mark.parametrize(("elapsed", "emailed"), [(ADMIN_EMAIL_WINDOW - timedelta(seconds=1), False), (ADMIN_EMAIL_WINDOW, True)])
def test_the_admins_are_emailed_again_once_the_day_is_over(
    member_only, viewer_only, acme, weather, admin_acme, smtp_relay, elapsed, emailed
):
    clock = Clock()
    _service(clock=clock).request("weather", acme.pk, member_only, _permissions(member_only, acme))
    mail.outbox.clear()
    clock.now = NOW + elapsed

    row = _service(clock=clock).request("weather", acme.pk, viewer_only, _permissions(viewer_only, acme))

    assert (row.notified_at is not None) is emailed
    assert len(mail.outbox) == (1 if emailed else 0)


def test_requests_in_another_organization_do_not_hold_back_this_one_s_email(
    member_only, acme, beta, weather, admin_acme, make_member, role_member, role_org_admin, smtp_relay
):
    beta_member = make_member(beta, role_member, "member-beta-xorg@example.com")
    make_member(beta, role_org_admin, "beta-admin-xorg@example.com")
    _service().request("weather", beta.pk, beta_member, _permissions(beta_member, beta))
    mail.outbox.clear()

    row = _service().request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert row.notified_at is not None
    assert [message.to for message in mail.outbox] == [[admin_acme.email]]


def test_the_email_window_is_claimed_before_the_email_goes_out(member_only, viewer_only, acme, weather, admin_acme):
    """A second member asking while the first one's email is still being sent sends none."""
    told = []

    class SlowNotifier(FakeNotifier):
        def notify(self, request, recipients):
            told.append(request.created_by_id)
            if len(told) == 1:
                second = _service(self).request("weather", acme.pk, viewer_only, _permissions(viewer_only, acme))
                assert second.notified_at is None
            return super().notify(request, recipients)

    first = _service(SlowNotifier()).request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert told == [member_only.pk]
    assert first.notified_at == NOW


def test_a_failed_email_gives_the_window_back(member_only, viewer_only, acme, weather, admin_acme):
    with pytest.raises(CustomAPIExeption):
        _service(FakeNotifier(delivered=0)).request("weather", acme.pk, member_only, _permissions(member_only, acme))

    row = _service(FakeNotifier()).request("weather", acme.pk, viewer_only, _permissions(viewer_only, acme))

    assert row.notified_at == NOW


# ---- the notifier seam ----


def test_the_service_hands_the_request_and_its_recipients_to_any_notifier(member_only, acme, weather, admin_acme, custom_admin):
    notifier = FakeNotifier()

    row = _service(notifier).request("weather", acme.pk, member_only, _permissions(member_only, acme))

    [(told, recipients)] = notifier.calls
    assert (told.pk, told.org.name, told.created_by.email) == (row.pk, acme.name, member_only.email)
    assert recipients == [EmailRecipient(admin_acme.pk, admin_acme.email), EmailRecipient(custom_admin.pk, custom_admin.email)]
    assert row.notified_at == NOW
    assert mail.outbox == []


def test_a_notifier_that_reaches_nobody_now_refuses_the_request(member_only, acme, weather, admin_acme):
    with pytest.raises(CustomAPIExeption) as refused:
        _service(FakeNotifier(available=False)).request("weather", acme.pk, member_only, _permissions(member_only, acme))

    assert refused.value.default_code == "plugin_request_email_unavailable"


# ---- logs ----


def test_no_address_is_ever_logged(member_client, member_only, acme, weather, admin_acme, custom_admin, smtp_relay, settings, log_messages, caplog):
    caplog.set_level(logging.DEBUG)
    settings.EMAIL_BACKEND = "tests.plugins_tests.test_plugin_requests.FirstAdminRefusedBackend"

    assert member_client.post(_url()).status_code == 201
    settings.EMAIL_BACKEND = FAILING_EMAIL_BACKEND
    PluginRequest.objects.update(requested_at=NOW - REQUEST_COOLDOWN * 2, notified_at=NOW - REQUEST_COOLDOWN * 2)
    assert member_client.post(_url()).status_code == 502

    logged = "\n".join([*log_messages, caplog.text])
    for address in (member_only.email, admin_acme.email, custom_admin.email):
        assert address not in logged
    assert any(
        f"plugins.request.recorded requester={member_only.pk} org={acme.pk} plugin=weather" in message
        and "recipients=2 delivered=1 notified=True" in message
        for message in log_messages
    )
    assert any(f"Market alert email to user {admin_acme.pk} failed" in message for message in log_messages)
    assert any("code=plugin_request_not_delivered" in message for message in log_messages)


# ---- concurrency ----


@pytest.mark.django_db(transaction=True)
def test_two_requests_of_one_member_at_once_give_one_request_and_one_refusal(member_only, acme, weather, admin_acme, smtp_relay, monkeypatch):
    original = PluginRequestService._record
    paused = Paused(original)
    monkeypatch.setattr(PluginRequestService, "_record", lambda self, *args, **kwargs: paused(self, *args, **kwargs))

    def ask():
        try:
            _service(clock=timezone_now).request("weather", acme.pk, member_only, _permissions(member_only, acme))
        except CustomAPIExeption as error:
            return error.default_code
        return "recorded"

    first, second = Side("first", ask), Side("second", ask)
    run_pair(first, second, paused)

    assert (first.result, second.result) == ("recorded", "plugin_request_too_soon")
    assert PluginRequest.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_daily_limit_holds_against_two_requests_for_different_plugins_at_once(
    member_only, acme, running_plugin, admin_acme, smtp_relay, monkeypatch
):
    for identifier in ("weather", "radar"):
        running_plugin(id=identifier)
    _requests_today(member_only, acme, MAX_REQUESTS_PER_DAY - 1, at=timezone_now())
    original = PluginRequestService._record
    paused = Paused(original)
    monkeypatch.setattr(PluginRequestService, "_record", lambda self, *args, **kwargs: paused(self, *args, **kwargs))

    def ask(identifier):
        def work():
            try:
                _service(clock=timezone_now).request(identifier, acme.pk, member_only, _permissions(member_only, acme))
            except CustomAPIExeption as error:
                return error.default_code
            return "recorded"

        return work

    first, second = Side("first", ask("weather")), Side("second", ask("radar"))
    run_pair(first, second, paused)

    assert (first.result, second.result) == ("recorded", "plugin_request_too_soon")
    assert PluginRequest.objects.filter(plugin_identifier__in=["weather", "radar"]).count() == 1


def timezone_now():
    from django.utils import timezone

    return timezone.now()


# ---- the mailer ----


def test_send_to_sends_one_message_to_each_recipient_and_logs_a_failure_by_user_id(smtp_relay, settings, log_messages):
    settings.EMAIL_BACKEND = "tests.plugins_tests.test_plugin_requests.FirstAdminRefusedBackend"
    recipients = [EmailRecipient(1, ADMIN_ADDRESS), EmailRecipient(2, "two@example.com"), EmailRecipient(3, "three@example.com")]

    delivery = MarketAlertMailer().send_to(
        recipients,
        "plugins/plugin_requested.subject.txt",
        "plugins/plugin_requested.txt",
        {"requester": "R", "plugin": "P", "organization": "O", "link": "L"},
    )

    assert delivery == AlertDelivery(recipients=3, delivered=2)
    assert [message.to for message in mail.outbox] == [["two@example.com"], ["three@example.com"]]
    assert any("Market alert email to user 1 failed" in message for message in log_messages)
    assert not any(ADMIN_ADDRESS in message for message in log_messages)


def test_send_to_sends_nothing_without_an_smtp_relay(settings):
    settings.EMAIL_HOST = ""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

    delivery = MarketAlertMailer().send_to([EmailRecipient(1, "one@example.com")], "plugins/plugin_requested.subject.txt", "plugins/plugin_requested.txt", {})

    assert delivery == AlertDelivery(recipients=0, delivered=0)
    assert mail.outbox == []
