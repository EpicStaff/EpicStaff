"""Mailpit: the SMTP catcher behind the opt-in mail tests (`run_e2e.py --with-mail`).

Django sends mail to the `mailpit` container; the tests read it through mailpit's HTTP API,
published on the host's loopback only (tests/e2e/docker-compose.e2e.yaml). Without the mail
profile nothing listens there and every test that needs `mailpit` is skipped.

Environment:
    E2E_MAILPIT_URL   mailpit's HTTP API as published on the host, default http://localhost:18025
"""

import os
import re
from collections.abc import Iterator

import httpx
import pytest

from helpers.polling import poll
from helpers.redaction import Secret, register_secret, scrub

MAILPIT_URL = os.environ.get("E2E_MAILPIT_URL", "http://localhost:18025").rstrip("/")
MAIL_ARRIVAL_TIMEOUT_SECONDS = 30
RESET_TOKEN_PATTERN = re.compile(r"[?&]token=([^\s&\"<>]+)")


class MailpitClient:
    def __init__(self, base_url: str = MAILPIT_URL) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=10, trust_env=False)

    def close(self) -> None:
        self._http.close()

    def is_reachable(self) -> bool:
        try:
            return self._http.get("/api/v1/info").status_code == 200
        except httpx.HTTPError:
            return False

    def messages_to(self, address: str) -> list[dict]:
        """Message summaries addressed to `address`, newest first."""
        response = self._http.get("/api/v1/search", params={"query": f'to:"{address}"'})
        assert response.status_code == 200, f"mailpit search -> {response.status_code}: {scrub(response.text)[:500]}"
        return response.json()["messages"]

    def wait_for_messages(self, address: str, count: int, timeout: float = MAIL_ARRIVAL_TIMEOUT_SECONDS) -> list[dict]:
        """Poll until at least `count` messages are addressed to `address`; return them, newest first."""
        return poll(
            lambda: self.messages_to(address),
            lambda messages: len(messages) >= count,
            timeout=timeout,
            interval=0.5,
            describe=f"{count} mail(s) to {address}",
        )

    def text_of(self, message_id: str) -> str:
        response = self._http.get(f"/api/v1/message/{message_id}")
        assert response.status_code == 200, f"mailpit message -> {response.status_code}: {scrub(response.text)[:500]}"
        return response.json()["Text"]


def reset_token_of(mail_text: str) -> Secret:
    """The password-reset token in the link of a reset email."""
    match = RESET_TOKEN_PATTERN.search(mail_text)
    assert match, "the reset email carries no link with a `token` parameter"
    return register_secret(match.group(1))


@pytest.fixture(scope="session")
def mailpit() -> Iterator[MailpitClient]:
    client = MailpitClient()
    if not client.is_reachable():
        client.close()
        pytest.skip(f"mailpit is not reachable at {MAILPIT_URL}: run with `run_e2e.py --with-mail`")
    yield client
    client.close()


@pytest.fixture(scope="session")
def mail_stack_is_off() -> None:
    """Skip when the stack has mailpit (then the no-SMTP behaviour cannot be observed)."""
    client = MailpitClient()
    reachable = client.is_reachable()
    client.close()
    if reachable:
        pytest.skip("this stack runs mailpit, so SMTP is configured")
