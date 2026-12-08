"""The terminal UI's riskiest screens, driven headless with Textual's pilot against the fake
market and the real local commands.

- A command that asks a person for a password and a code asks in masked dialogs, sends exactly
  what was typed, and nothing typed or issued is shown in the log or kept in the UI's state file.
- Publishing a version runs validate, Pack (with the package verified inside the same step), the
  upload of exactly that package, the market check until the build is ready, and the submit of
  that build. Reopened while the build is still being checked, the flow resumes at its market
  check; once it is submitted, the flow starts afresh.
- Text from a market is shown as written, never read as markup: a table of a market's rows (its
  headers and cells) and a select's choices carry no `[@click=...]` action and no style of the
  market's choosing.
"""

import asyncio
import json
import shutil
import time
from types import SimpleNamespace

import httpx
import pytest

from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.tui.catalog import CHOICE, Argument
from epicstaff_plugin.tui.engine import FormField
from epicstaff_plugin.tui.widgets import ArgumentForm, ResultView
from textual.widgets import DataTable, Static
from epicstaff_plugin.tui import engine as engine_module
from epicstaff_plugin.tui.app import PluginApp
from epicstaff_plugin.tui.flows import PUBLISH, SIGN_IN
from epicstaff_plugin.tui.screens import AnswerScreen, ConfirmScreen, FlowScreen
from epicstaff_plugin.tui.session import Session
from epicstaff_plugin.tui.state import StateFile, state_path
from fake_market import (
    ACCOUNT,
    CODE,
    DEVELOPER_TOKEN,
    ORIGIN,
    PASSWORD,
    SESSION,
    clean_user,
    install,
    multipart_parts,
)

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


RELEASE_ID = "rel-1"


def _build(state):
    return httpx.Response(200, json={"release_id": RELEASE_ID, "plugin_id": "weather", "version": "0.1.0", "state": state})


@pytest.fixture
def publishing(plugin_source, tmp_path, monkeypatch, capsys):
    """A plugin folder with its app built in `spa/dist`, a signing key remembered for it, and a
    developer token for the fake market, which takes the upload and checks the build."""
    clean_user(tmp_path, monkeypatch)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)
    market, _terminal, _clock = install(monkeypatch)
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: None))
    source, spa = plugin_source
    shutil.copytree(spa, source / "spa" / "dist")
    key_prefix = tmp_path / "signing"
    assert main(["keygen", "--out", str(key_prefix)]) == 0
    capsys.readouterr()
    StateFile(state_path()).remember(None, {"market": ORIGIN})
    StateFile(state_path()).remember(str(source.resolve()), {"key": str(key_prefix) + ".key"})
    market.answer(
        "POST", "/uploads", httpx.Response(202, json={"release_id": RELEASE_ID, "state": "verifying", "status_url": "x"})
    )
    market.answer("GET", f"/uploads/{RELEASE_ID}", _build("checking"), _build("ready"))
    market.answer("POST", f"/developer/releases/{RELEASE_ID}/submit", httpx.Response(200, json={"state": "in_review"}))
    return market, source


async def _run_step(pilot, screen, key):
    screen.show_step(PUBLISH.step(key))
    await pilot.pause()
    screen.query_one("#run").press()
    await pilot.pause()
    if isinstance(screen.app.screen, ConfirmScreen):
        screen.app.screen.query_one("#yes").press()
    await _until(pilot, lambda: key in screen.flow_run.results and not screen._command_running, key)
    await pilot.pause()
    return screen.flow_run.results[key]


def test_publishing_packs_verifies_uploads_follows_the_market_check_and_submits(publishing):
    market, source = publishing
    session = Session(source, StateFile(state_path()))
    app = PluginApp(session)

    async def scenario():
        async with app.run_test(size=(120, 50)) as pilot:
            screen = FlowScreen(session, PUBLISH)
            await app.push_screen(screen)
            await pilot.pause()
            opened_at = screen.step.key
            validated = await _run_step(pilot, screen, "validate")
            packed = await _run_step(pilot, screen, "pack")
            inner = [str(widget.render()) for widget in screen.query_one("#inner-result").query("Static")]
            uploaded = await _run_step(pilot, screen, "upload")
            reopened_while_checked = _reopened(source)
            checked = await _run_step(pilot, screen, "check")
            submitted = await _run_step(pilot, screen, "submit")
            return opened_at, validated, packed, inner, uploaded, reopened_while_checked, checked, submitted

    opened_at, validated, packed, inner, uploaded, reopened_while_checked, checked, submitted = asyncio.run(scenario())

    assert opened_at == "validate"
    assert validated.ok and packed.ok and packed.data["signed"] is True
    assert inner[0] == "Verify the package" and f"path: {packed.data['path']}" in inner[1]
    assert uploaded.ok
    upload = next(request for request in market.requests if request.url.path == "/api/cli/uploads")
    with open(packed.data["path"], "rb") as package:
        assert multipart_parts(upload)["package"][2] == package.read()
    assert checked.ok and checked.data["state"] == "ready"
    assert [request.url.path for request in market.requests].count(f"/api/cli/uploads/{RELEASE_ID}") == 2
    assert submitted.ok
    assert market.requests[-1].url.path == f"/api/cli/developer/releases/{RELEASE_ID}/submit"

    assert reopened_while_checked == "check"
    assert _reopened(source) == "validate"


def _reopened(source):
    """The step Publish opens at in a new session for the same folder."""
    return Session(source, StateFile(state_path())).flow_run(PUBLISH).first_step().key


MARKUP = "[@click=bell]x[/]"
"""Markup that would run an action on a click; without a dot, so it can be a row's field name."""


def _rendered(widget, line):
    strip = widget.render_line(line)
    return "".join(segment.text for segment in strip), [segment.style for segment in strip if segment.style]


def test_a_market_s_text_is_shown_as_written_and_never_read_as_markup(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    app = PluginApp(Session(tmp_path, StateFile(state_path())))
    choice = Argument(
        name="kind",
        flags=("--kind",),
        positional=False,
        required=True,
        kind=CHOICE,
        multiple=False,
        choices=(MARKUP, "other"),
        default=None,
        help="",
        label="Kind",
    )

    async def scenario():
        async with app.run_test(size=(120, 40)) as pilot:
            await app.screen.mount(ResultView(id="view"))
            await app.screen.mount(ArgumentForm([FormField(choice, "Kind", MARKUP)], id="form"))
            await pilot.pause()
            app.screen.query_one("#view", ResultView).show(
                CommandResult((), 0, data={"results": [{MARKUP: MARKUP}]}), rows=[{MARKUP: MARKUP}]
            )
            await pilot.pause()
            table = app.screen.query_one(DataTable)
            label = app.screen.query_one("#field-0 SelectCurrent #label", Static)
            return _rendered(table, 0), _rendered(table, 1), str(label.render())

    (header, header_styles), (row, row_styles), chosen = asyncio.run(scenario())

    assert MARKUP in header.lower() and MARKUP in row  # the header is shown in capitals
    assert not [style for style in header_styles + row_styles if "@click" in (style.meta or {})]
    assert chosen == MARKUP
