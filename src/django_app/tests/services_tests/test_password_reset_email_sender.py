from unittest.mock import patch

import pytest
from django.core import mail
from django.test import override_settings

from rbac.identity.passwords.email_sender import PasswordResetEmailSender
from utils.logger import logger

LOCMEM_EMAIL = "django.core.mail.backends.locmem.EmailBackend"
CONSOLE_EMAIL = "django.core.mail.backends.console.EmailBackend"
RAW_TOKEN = "RAW_RESET_TOKEN_MARKER_must_not_leak"


@pytest.fixture
def captured_log_messages():
    """Collect every loguru message emitted while the test runs, at every level."""
    messages: list[str] = []
    sink_id = logger.add(messages.append, level="TRACE", format="{message}")
    yield messages
    logger.remove(sink_id)


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM_EMAIL, EMAIL_HOST="smtp.example.com")
def test_sender_mails_the_reset_link_when_smtp_is_configured(regular_user):
    mail.outbox = []

    PasswordResetEmailSender().send(regular_user, RAW_TOKEN)

    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [regular_user.email]
    assert f"token={RAW_TOKEN}" in mail.outbox[0].body


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=CONSOLE_EMAIL, EMAIL_HOST="")
def test_sender_without_smtp_writes_no_mail_and_never_leaks_the_link(
    regular_user, capsys, captured_log_messages
):
    PasswordResetEmailSender().send(regular_user, RAW_TOKEN)

    stdout, stderr = capsys.readouterr()
    # The console backend would print the whole message, recipient included.
    assert regular_user.email not in stdout
    assert RAW_TOKEN not in stdout
    assert RAW_TOKEN not in stderr
    assert not any(RAW_TOKEN in message for message in captured_log_messages)


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM_EMAIL, EMAIL_HOST="smtp.example.com")
def test_send_failure_is_swallowed_and_logs_neither_email_nor_token(
    regular_user, captured_log_messages
):
    refusal = ConnectionRefusedError(f"relay refused {regular_user.email} {RAW_TOKEN}")
    with patch("rbac.identity.passwords.email_sender.send_mail", side_effect=refusal):
        PasswordResetEmailSender().send(regular_user, RAW_TOKEN)

    assert captured_log_messages
    assert not any(regular_user.email in message for message in captured_log_messages)
    assert not any(RAW_TOKEN in message for message in captured_log_messages)
