"""Password reset by email, and what the API says when the stack has no mail server.

There is no public sign-up in EpicStaff: accounts come from the first-setup call (once) or from
a superadmin (`/api/admin/users/`), and no email is sent for either. Mail leaves Django in two
places: the password-reset link and the notify endpoint.

The mail tests are opt-in (`run_e2e.py --with-mail`, marker `mail`): mailpit catches what
Django sends and the tests read it through mailpit's HTTP API. Without mailpit they are
skipped, and `test_reset_request_without_smtp_says_so` runs instead.

Reset: `POST /api/auth/password-reset/request/` always answers 200 (the same body for a known
and an unknown email, so it never reveals which accounts exist) and queues the mail; the
token in the link goes to `POST /api/auth/password-reset/confirm/` with the new password. A
token works once and only the newest one works. Setting the password kills every credential
the account had.

Throttles on the reset endpoints are per hour (5 requests per IP + email, 20 per IP, 10
confirmations per IP), so the tests keep their request count low.
"""

import pytest

from fixtures.mail import MailpitClient, reset_token_of
from helpers.accounts import Account, jwt_client, login, post_with_refresh_cookie
from helpers.api import BASE_URL, ApiClient, assert_error, describe_response
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.redaction import protect

RESET_REQUEST_PATH = "/api/auth/password-reset/request/"
RESET_CONFIRM_PATH = "/api/auth/password-reset/confirm/"
UNAUTHENTICATED = 401


def request_reset(anonymous_client: ApiClient, email: str) -> dict:
    return anonymous_client.post(RESET_REQUEST_PATH, json={"email": email}).json()


def reset_mail_token(mailpit: MailpitClient, email: str, count: int = 1):
    """Wait for `count` mails to `email`; return the token of the newest one."""
    [newest, *_older] = mailpit.wait_for_messages(email, count)
    assert newest["Subject"] == "Reset your EpicStaff password", newest["Subject"]
    return reset_token_of(mailpit.text_of(newest["ID"]))


def confirm_reset(anonymous_client: ApiClient, token: str, password: str, expect: int | None = 200):
    return anonymous_client.post(
        RESET_CONFIRM_PATH, json={"token": token, "new_password": password}, expect=expect
    )


def test_reset_request_without_smtp_says_so(mail_stack_is_off: None, anonymous_client: ApiClient) -> None:
    body = request_reset(anonymous_client, f"e2e-nobody-{unique_suffix()}@{EMAIL_DOMAIN}")
    assert body["smtp_configured"] is False, body


@pytest.mark.mail
def test_reset_request_answers_alike_for_known_and_unknown_emails(
    mailpit: MailpitClient, anonymous_client: ApiClient, account_factory
) -> None:
    known: Account = account_factory()
    unknown_email = f"e2e-nobody-{unique_suffix()}@{EMAIL_DOMAIN}"

    known_body = request_reset(anonymous_client, known.email)
    unknown_body = request_reset(anonymous_client, unknown_email)

    assert known_body == unknown_body
    assert known_body["smtp_configured"] is True, known_body
    mailpit.wait_for_messages(known.email, 1)
    # The mails go out in order on one worker: the known account's mail has arrived, so the
    # unknown address's would have too.
    assert mailpit.messages_to(unknown_email) == []


@pytest.mark.mail
def test_forgot_password_email_resets_the_password_and_revokes_sessions(
    mailpit: MailpitClient, anonymous_client: ApiClient, account_factory, org_id: int
) -> None:
    account: Account = account_factory()
    before = login(anonymous_client, account)
    user = jwt_client(before)
    try:
        key = protect(
            user.post(
                "/api/profile/api-keys/",
                json={"name": "e2e-reset", "expires_in_days": 1, "org_id": org_id},
                expect=201,
            ).json()
        )
    finally:
        user.close()

    request_reset(anonymous_client, account.email)
    token = reset_mail_token(mailpit, account.email)
    new_password_value = new_password()
    reset = confirm_reset(anonymous_client, token, new_password_value)
    assert reset.json() == {"detail": "Password has been reset."}

    # The new password logs in; the old one no longer does.
    after = login(anonymous_client, Account(account.email, new_password_value, account.user_id))
    refused = anonymous_client.post(
        "/api/auth/login/", json={"email": account.email, "password": account.password}, expect=None
    )
    assert refused.status_code == UNAUTHENTICATED, describe_response(refused)

    # Everything issued before the reset is dead: access token, refresh token, API key.
    old_access = ApiClient.with_jwt(BASE_URL, before.access)
    old_key = ApiClient.with_api_key(BASE_URL, key["api_key"], None)
    try:
        assert old_access.get("/api/profile/", expect=None).status_code == UNAUTHENTICATED
        assert old_key.get("/api/graphs/", expect=None).status_code == UNAUTHENTICATED
    finally:
        old_access.close()
        old_key.close()
    old_refresh = post_with_refresh_cookie("/api/auth/refresh/", before.refresh_cookie)
    assert old_refresh.status_code == UNAUTHENTICATED, describe_response(old_refresh)
    new_refresh = post_with_refresh_cookie("/api/auth/refresh/", after.refresh_cookie)
    assert new_refresh.status_code == 200, describe_response(new_refresh)


@pytest.mark.mail
def test_reset_token_works_once(mailpit: MailpitClient, anonymous_client: ApiClient, account_factory) -> None:
    account: Account = account_factory()
    request_reset(anonymous_client, account.email)
    token = reset_mail_token(mailpit, account.email)

    confirm_reset(anonymous_client, token, new_password())
    replayed = confirm_reset(anonymous_client, token, new_password(), expect=None)
    assert_error(replayed, 400, "invalid_or_expired_reset_token")


@pytest.mark.mail
def test_only_the_latest_reset_link_works(
    mailpit: MailpitClient, anonymous_client: ApiClient, account_factory
) -> None:
    account: Account = account_factory()
    request_reset(anonymous_client, account.email)
    first_token = reset_mail_token(mailpit, account.email)
    request_reset(anonymous_client, account.email)
    second_token = reset_mail_token(mailpit, account.email, count=2)
    assert second_token != first_token

    stale = confirm_reset(anonymous_client, first_token, new_password(), expect=None)
    assert_error(stale, 400, "invalid_or_expired_reset_token")
    confirm_reset(anonymous_client, second_token, new_password())


@pytest.mark.mail
def test_weak_password_keeps_the_reset_token_usable(
    mailpit: MailpitClient, anonymous_client: ApiClient, account_factory
) -> None:
    account: Account = account_factory()
    request_reset(anonymous_client, account.email)
    token = reset_mail_token(mailpit, account.email)

    weak = confirm_reset(anonymous_client, token, "short", expect=None)
    assert_error(weak, 400, "invalid")
    confirm_reset(anonymous_client, token, new_password())


def test_unknown_reset_token_is_refused(anonymous_client: ApiClient) -> None:
    response = confirm_reset(anonymous_client, "not-a-real-token", new_password(), expect=None)
    assert_error(response, 400, "invalid_or_expired_reset_token")


@pytest.mark.mail
def test_notify_endpoint_sends_an_email(mailpit: MailpitClient, user_client: ApiClient) -> None:
    recipient = f"e2e-notify-{unique_suffix()}@{EMAIL_DOMAIN}"
    body = user_client.post(
        "/api/notify/email/",
        json={"to": recipient, "subject": "e2e notification", "message": "Sent by the e2e suite."},
    ).json()
    assert body == {"sent": True}
    [mail] = mailpit.wait_for_messages(recipient, 1)
    assert mail["Subject"] == "e2e notification"
    assert "Sent by the e2e suite." in mailpit.text_of(mail["ID"])
