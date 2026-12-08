"""Password sets, reset confirmations and refused logins never write a password or a
reset token to the log."""

import pytest
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status

from rbac.identity.passwords.token_repository import PasswordResetTokenRepository
from utils.logger import logger

NEW_PASSWORD = "BrandNewPass456!"


@pytest.fixture
def captured_log_messages():
    messages: list[str] = []
    sink_id = logger.add(messages.append, level="INFO", format="{message}")
    yield messages
    logger.remove(sink_id)


@pytest.fixture(autouse=True)
def clear_throttle_counters():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
def test_admin_reset_never_logs_the_new_password(
    superadmin_client, regular_user, captured_log_messages
):
    response = superadmin_client.post(
        reverse("admin_password_reset"),
        data={"user_id": regular_user.pk, "new_password": NEW_PASSWORD},
        format="json",
    )

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert NEW_PASSWORD not in "".join(captured_log_messages)


@pytest.mark.django_db
def test_reset_link_confirm_never_logs_the_token_or_the_password(
    api_client, regular_user, captured_log_messages
):
    _row, raw_token = PasswordResetTokenRepository().create_for_user(regular_user)

    response = api_client.post(
        reverse("password_reset_confirm"),
        data={"token": raw_token, "new_password": NEW_PASSWORD},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    joined = "".join(captured_log_messages)
    assert raw_token not in joined
    assert NEW_PASSWORD not in joined


@pytest.mark.django_db
def test_failed_login_never_logs_the_tried_password(
    api_client, regular_user, captured_log_messages
):
    response = api_client.post(
        reverse("login"),
        data={"email": regular_user.email, "password": "wrong-password"},
        format="json",
    )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert "wrong-password" not in "".join(captured_log_messages)
