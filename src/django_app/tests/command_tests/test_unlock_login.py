"""`manage.py unlock_login <email>`: the operator's way to lift the per-account login cap.

Anyone can fill an account's `LoginAccountThrottle` bucket with wrong passwords, and a
password reset does not empty it, so this command is how the owner gets back in before the
window ends. It must clear only the named account, and leave the cap working afterwards.

Rates are pinned by patching the throttle's `rate` attribute (see test_auth_throttles.py for
why override_settings does not reach it); the throttle clock is frozen so a test never
straddles a window boundary.
"""

import io
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.urls import reverse

from rbac.throttles import LoginAccountThrottle, LoginIpThrottle, LoginThrottle

pytestmark = pytest.mark.usefixtures("pin_throttle_clock")

LOGIN_ACCOUNT_RATE = "3/hour"
ACCOUNT_CAP = 3
WRONG_PASSWORD = "Spring2026!"
REGULAR_USER_PASSWORD = "UserStrongPass123!"


@pytest.fixture
def per_account_only():
    """Leave only the per-account bucket able to refuse, so a 429 is its own."""
    with (
        patch.object(LoginThrottle, "rate", "1000/min", create=True),
        patch.object(LoginIpThrottle, "rate", "1000/min", create=True),
        patch.object(LoginAccountThrottle, "rate", LOGIN_ACCOUNT_RATE, create=True),
    ):
        cache.clear()
        yield
        cache.clear()


@pytest.fixture
def other_user(db):
    return get_user_model().objects.create_user(
        email="other@example.com", password="OtherStrongPass123!"
    )


def _login(api_client, email, password):
    return api_client.post(
        reverse("login"), data={"email": email, "password": password}, format="json"
    )


def _fill_account_cap(api_client, email):
    for _ in range(ACCOUNT_CAP):
        assert _login(api_client, email, WRONG_PASSWORD).status_code == 401


def _unlock_login(email):
    call_command("unlock_login", email, stdout=io.StringIO())


@pytest.mark.django_db
@pytest.mark.usefixtures("per_account_only")
@pytest.mark.parametrize(
    "typed_email",
    ["user@example.com", " USER@Example.com "],
    ids=["as-registered", "mixed-case-with-spaces"],
)
def test_unlock_login_lets_the_locked_out_owner_log_in(api_client, regular_user, typed_email):
    _fill_account_cap(api_client, regular_user.email)
    assert _login(api_client, regular_user.email, REGULAR_USER_PASSWORD).status_code == 429

    _unlock_login(typed_email)

    response = _login(api_client, regular_user.email, REGULAR_USER_PASSWORD)
    assert response.status_code == 200
    assert "access" in response.json()


@pytest.mark.django_db
@pytest.mark.usefixtures("per_account_only")
def test_unlock_login_leaves_other_accounts_capped(api_client, regular_user, other_user):
    _fill_account_cap(api_client, regular_user.email)
    _fill_account_cap(api_client, other_user.email)

    _unlock_login(regular_user.email)

    assert _login(api_client, other_user.email, "OtherStrongPass123!").status_code == 429


@pytest.mark.django_db
@pytest.mark.usefixtures("per_account_only")
@pytest.mark.parametrize(
    "unlocked_email",
    ["nobody@example.com", "other@example.com"],
    ids=["no-such-account", "account-with-no-bucket"],
)
def test_unlock_login_for_an_email_without_a_bucket_succeeds_and_changes_nothing(
    api_client, regular_user, other_user, unlocked_email
):
    _fill_account_cap(api_client, regular_user.email)

    # call_command raises on a non-zero exit, so returning is the exit-0 check.
    _unlock_login(unlocked_email)

    assert _login(api_client, regular_user.email, REGULAR_USER_PASSWORD).status_code == 429


@pytest.mark.parametrize("blank_email", ["", "   "], ids=["empty", "whitespace"])
def test_unlock_login_refuses_a_blank_email(blank_email):
    """A blank email names no account: the operator gets a failure, not a false "cleared"."""
    with pytest.raises(CommandError):
        _unlock_login(blank_email)


@pytest.mark.django_db
@pytest.mark.usefixtures("per_account_only")
def test_login_cap_still_applies_after_unlock(api_client, regular_user):
    """The command empties the bucket; it must not switch the throttle off."""
    _fill_account_cap(api_client, regular_user.email)
    _unlock_login(regular_user.email)

    _fill_account_cap(api_client, regular_user.email)

    assert _login(api_client, regular_user.email, REGULAR_USER_PASSWORD).status_code == 429
