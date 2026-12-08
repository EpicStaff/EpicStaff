"""The terminal UI's riskiest screens, driven headless with Textual's pilot against the fake
market: a command that asks a person for a password and a code asks in masked dialogs, sends
exactly what was typed, and nothing typed or issued is shown in the log or kept in the UI's state
file."""

import asyncio
import json
import time

import httpx
import pytest

from epicstaff_plugin.tui.app import PluginApp
from epicstaff_plugin.tui.flows import SIGN_IN
from epicstaff_plugin.tui.screens import AnswerScreen, FlowScreen
from epicstaff_plugin.tui.session import Session
from epicstaff_plugin.tui.state import StateFile, state_path
from fake_market import ACCOUNT, CODE, ORIGIN, PASSWORD, SESSION, clean_user, install

pytest.importorskip("textual")

SIGNED_IN = {
    "token": SESSION,
    "session": {"label": "laptop", "expires_at": "2099-01-01T00:00:00Z"},
    "account": ACCOUNT,
    "role": "developer",
}


async def _until(pilot, condition, what, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await pilot.pause(0.05)


async def _answer(pilot, app, text):
    await _until(pilot, lambda: isinstance(app.screen, AnswerScreen), "a question")
    field = app.screen.query_one("#answer")
    masked = field.password
    field.value = text
    await pilot.press("enter")
    return masked


@pytest.fixture
def market(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    fake, _terminal, _clock = install(monkeypatch)
    return fake


def test_signing_in_asks_for_the_password_and_code_in_masked_dialogs_and_keeps_neither(market, tmp_path):
    market.answer(
        "POST",
        "/session",
        httpx.Response(200, json={"two_factor_required": True, "challenge": "ch-1", "expires_at": "2099-01-01T00:00:00Z"}),
    )
    market.answer("POST", "/session/two-factor", httpx.Response(201, json=SIGNED_IN))
    session = Session(tmp_path, StateFile(state_path()))
    app = PluginApp(session)

    async def scenario():
        async with app.run_test(size=(120, 50)) as pilot:
            screen = FlowScreen(session, SIGN_IN)
            await app.push_screen(screen)
            screen.show_step(SIGN_IN.step("login"))
            await pilot.pause()
            form = screen.current_form()
            form.query_one("#field-0").value = ORIGIN
            form.query_one("#field-1").value = ACCOUNT["email"]
            screen.query_one("#run").press()
            password_masked = await _answer(pilot, app, PASSWORD)
            code_masked = await _answer(pilot, app, CODE)
            await _until(pilot, lambda: "login" in screen.flow_run.results, "the sign-in")
            await app.workers.wait_for_complete()
            await pilot.pause()
            log = "\n".join(line.text for line in screen.query_one("#events").lines)
            return password_masked, code_masked, screen.flow_run.results["login"], log

    password_masked, code_masked, result, log = asyncio.run(scenario())

    assert password_masked and code_masked
    assert result.ok, result.error
    sent = {request.url.path: json.loads(request.content) for request in market.requests}
    assert sent["/api/cli/session"]["password"] == PASSWORD
    assert sent["/api/cli/session/two-factor"] == {"challenge": "ch-1", "code": CODE}
    state = state_path().read_text()
    assert json.loads(state)["folders"][""] == {"market": ORIGIN, "profile": "default"}
    for secret in (PASSWORD, CODE, SESSION):
        assert secret not in state
        assert secret not in log
