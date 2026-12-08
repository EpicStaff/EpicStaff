"""The terminal UI driven headless with Textual's pilot, by key presses only, against the fake
market and the real local commands.

- With a kept sign-in the market still accepts, the octopus gives way to the main screen.
- Without one, the sign-in fields appear: a market chosen from the history fills the e-mail, the
  password is sent, the Password line becomes a Code line for the two-factor code, and neither
  the password, the code nor the session reaches the state file or the log.
- From Folder, v validates, p packs and verifies, u uploads that package and lands on the new
  build in Plugins, which is watched until ready; s and y submit it. A package whose
  verification fails is not offered for upload.
- Review is in the menu only for an administrator.
- `:` runs any command, Tab completing its words.
- Text from a market is shown as written, never read as markup.
"""

import asyncio
import threading
import contextlib
import json
import shutil
import time
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("textual")

from epicstaff_plugin.cli.invoke import CommandResult, invoke  # noqa: E402
from epicstaff_plugin.cli.main import main  # noqa: E402
from epicstaff_plugin.tui import engine as engine_module  # noqa: E402
from epicstaff_plugin.tui.app import PluginApp  # noqa: E402
from epicstaff_plugin.tui.main import MainScreen, Menu  # noqa: E402
from epicstaff_plugin.tui.session import Session  # noqa: E402
from epicstaff_plugin.cli.market_service.profiles import list_profiles  # noqa: E402
from epicstaff_plugin.tui.state import StateFile, state_path  # noqa: E402
from epicstaff_plugin.tui.views import PluginsView  # noqa: E402
from epicstaff_plugin.tui.widgets import KeyBar, PromptLine, Table  # noqa: E402
from fake_market import (  # noqa: E402
    ACCOUNT,
    ADMIN_TOKEN,
    CODE,
    DEVELOPER_TOKEN,
    ORIGIN,
    PASSWORD,
    SESSION,
    clean_user,
    error,
    install,
    whoami,
)

SIZE = (120, 40)
RELEASE_ID = "rel-1"


async def _until(pilot, condition, what, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await pilot.pause(0.05)


async def _main(pilot, app):
    """Wait for the main screen, mounted with its menu filled."""
    await _until(
        pilot,
        lambda: isinstance(app.screen, MainScreen) and app.screen.is_mounted and app.screen.query(Menu) and app.screen.query_one(Menu).option_count,
        "the main screen",
    )
    await pilot.pause()


async def _type(pilot, text):
    await pilot.press(*("space" if character == " " else character for character in text))


def _keep_token(monkeypatch, token, capsys, profile=None):
    """A kept sign-in for the fake market, as `market login --token-stdin` keeps one."""
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(token + "\n"))
    named = ["--profile", profile] if profile else []
    assert main(["market", "login", "--market", ORIGIN, "--token-stdin", *named]) == 0
    capsys.readouterr()


def _key_bar(app):
    return str(app.screen.query_one(KeyBar).render())


def _message(app):
    return str(app.screen.query_one(PromptLine).query_one("#prompt-label").render())


@pytest.fixture
def market(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    fake, _terminal, _clock = install(monkeypatch)
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: None))
    return fake


def _app(folder, runner=invoke):
    return PluginApp(Session(folder, StateFile(state_path()), runner=runner))


# --- the start --------------------------------------------------------------------------------


def test_a_kept_sign_in_the_market_accepts_goes_from_the_octopus_to_the_main_screen(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.pause()
            return str(app.screen.query_one("#header-left").render())

    header = asyncio.run(scenario())

    assert ORIGIN in header and ACCOUNT["email"] in header


def test_signing_in_takes_the_market_from_the_history_then_the_password_and_the_code_and_keeps_neither(market, tmp_path):
    signed_in = {
        "token": SESSION,
        "session": {"label": "laptop", "expires_at": "2099-01-01T00:00:00Z"},
        "account": ACCOUNT,
        "role": "developer",
    }
    market.answer(
        "POST",
        "/session",
        httpx.Response(200, json={"two_factor_required": True, "challenge": "ch-1", "expires_at": "2099-01-01T00:00:00Z"}),
    )
    market.answer("POST", "/session/two-factor", httpx.Response(201, json=signed_in))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": []}))
    state = StateFile(state_path())
    state.remember_market(ORIGIN, ACCOUNT["email"])
    state.remember_market("https://other.example.com", "bob@example.com")
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _until(pilot, lambda: app.screen.query("#sign-in") and app.screen.query_one("#sign-in").display, "the sign-in")
            prefilled = app.screen.query_one("#market").value
            await pilot.press("shift+tab", "shift+tab")
            await pilot.press("down")
            await pilot.press("down", "enter")
            chosen = app.screen.query_one("#market").value, app.screen.query_one("#email").value
            await _type(pilot, PASSWORD)
            await pilot.press("enter")
            await _until(pilot, lambda: str(app.screen.query_one("#secret-label").render()) == "Code", "the code line")
            await _type(pilot, CODE)
            await pilot.press("enter")
            await _main(pilot, app)
            await pilot.press("L")
            await pilot.pause()
            log = "\n".join(str(line.text) for line in app.screen.query_one("#log").lines)
            return prefilled, chosen, log

    prefilled, chosen, log = asyncio.run(scenario())

    assert prefilled == "https://other.example.com"
    assert chosen == (ORIGIN, ACCOUNT["email"])
    sent = {request.url.path: json.loads(request.content) for request in market.requests if request.method == "POST"}
    assert sent["/api/cli/session"]["password"] == PASSWORD
    assert sent["/api/cli/session/two-factor"] == {"challenge": "ch-1", "code": CODE}
    kept = state_path().read_text()
    assert json.loads(kept)["markets"][0] == {"url": ORIGIN, "email": ACCOUNT["email"]}
    for secret in (PASSWORD, CODE, SESSION):
        assert secret not in kept
        assert secret not in log


# --- publishing from Folder -------------------------------------------------------------------


def _build(state):
    return {"release_id": RELEASE_ID, "plugin_id": "weather", "version": "0.1.0", "state": state, "uploaded_at": "2099-01-01T00:00:00Z"}


@pytest.fixture
def publishing(plugin_source, market, tmp_path, monkeypatch, capsys):
    """A plugin folder with its app built and a signing key it remembers, signed in with a
    developer token; the fake market takes the upload, checks the build and takes the submit."""
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    source, spa = plugin_source
    shutil.copytree(spa, source / "spa" / "dist")
    key_prefix = tmp_path / "signing"
    assert main(["keygen", "--out", str(key_prefix)]) == 0
    capsys.readouterr()
    StateFile(state_path()).remember(str(source.resolve()), {"key": str(key_prefix) + ".key"})
    market.answer("POST", "/uploads", httpx.Response(202, json={"release_id": RELEASE_ID, "state": "verifying", "status_url": "x"}))
    market.answer("GET", f"/uploads/{RELEASE_ID}", httpx.Response(200, json=_build("ready")))
    market.answer(
        "GET",
        "/developer/plugins/weather/builds",
        httpx.Response(200, json={"results": [_build("checking")]}),
        httpx.Response(200, json={"results": [_build("in_review")]}),
    )
    market.answer("POST", f"/developer/releases/{RELEASE_ID}/submit", httpx.Response(200, json={"state": "in_review"}))
    return source


async def _idle(pilot, app):
    await _until(pilot, lambda: app.screen.busy is None, "the command")
    await pilot.pause()


def test_folder_validates_packs_uploads_and_lands_on_the_watched_build_which_s_y_submits(publishing, market):
    app = _app(publishing)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1")
            await pilot.press("v")
            await _idle(pilot, app)
            validated = _message(app)
            await pilot.press("p")
            await pilot.pause()
            key_question = _message(app), app.screen.query_one("#prompt-input").value
            await pilot.press("enter")
            await _idle(pilot, app)
            packed = _message(app)
            await pilot.press("u")
            await _until(pilot, lambda: app.screen.current.NAME == PluginsView.NAME, "the Plugins pane")
            plugins = app.screen.current
            builds = plugins.query_one("#builds", Table)
            await _until(pilot, lambda: builds.current is not None and builds.current.data["state"] == "ready", "the build ready")
            await _idle(pilot, app)
            selected = builds.current.key
            await pilot.press("s")
            await pilot.pause()
            question = _message(app)
            await pilot.press("y")
            await _until(pilot, lambda: any(request.url.path.endswith("/submit") for request in market.requests), "the submit")
            await _idle(pilot, app)
            return validated, key_question, packed, selected, question

    validated, key_question, packed, selected, question = asyncio.run(scenario())

    assert "is valid" in validated and "packed and verified" in packed
    assert key_question[0].startswith("Secret key to sign with") and key_question[1].endswith("signing.key")
    paths = [request.url.path for request in market.requests]
    assert "/api/cli/uploads" in paths and f"/api/cli/uploads/{RELEASE_ID}" in paths
    assert selected == RELEASE_ID
    assert question == "Submit weather 0.1.0 for review? y/n"
    assert paths.count(f"/api/cli/developer/releases/{RELEASE_ID}/submit") == 1
    remembered = StateFile(state_path()).values(str(publishing.resolve()))
    assert remembered["uploaded_release"] == RELEASE_ID
    assert remembered["uploaded_release_state"] == "submitted"


def test_a_package_that_fails_its_verification_is_not_offered_for_upload(publishing, market):
    def verification_fails(command_line, **options):
        if command_line[0] == "verify":
            return CommandResult(tuple(command_line), 1, error={"code": "signature_invalid", "message": "bad"})
        return invoke(command_line, **options)

    app = _app(publishing, runner=verification_fails)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1", "p", "enter")
            await _idle(pilot, app)
            message = _message(app)
            await pilot.press("u")
            await pilot.pause()
            return message, _key_bar(app)

    message, keys = asyncio.run(scenario())

    assert message.startswith("verify failed: signature_invalid")
    assert " upload" not in keys
    assert not any(request.url.path == "/api/cli/uploads" for request in market.requests)
    assert "package_built" not in StateFile(state_path()).values(str(publishing.resolve()))


def test_a_failed_build_status_read_leaves_what_is_remembered_of_the_build(publishing, market):
    market.answer("GET", f"/uploads/{RELEASE_ID}", error(404, "release_not_found", "No such release."))
    app = _app(publishing)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1", "p", "enter")
            await _idle(pilot, app)
            await pilot.press("u")
            await _until(pilot, lambda: any(request.url.path == f"/api/cli/uploads/{RELEASE_ID}" for request in market.requests), "the status read")
            await _until(pilot, lambda: not app.screen.watches, "the watch to end")
            await _idle(pilot, app)
            return _message(app)

    message = asyncio.run(scenario())

    assert message.startswith(f"build {RELEASE_ID}: ")
    assert StateFile(state_path()).values(str(publishing.resolve()))["uploaded_release_state"] == "verifying"


# --- the Store page ---------------------------------------------------------------------------

SEEN_REVISION = 7


def _listing(revision):
    return {
        "plugin_id": "weather",
        "revision": revision,
        "listed": False,
        "published": None,
        "open": {"number": 1, "state": "draft", "content": {"name": "Weather"}, "edited_at": "2099-01-01T00:00:00Z"},
        "versions": [],
        "media": [],
    }


@pytest.mark.parametrize(("editor", "saved"), [("rewrites", True), ("leaves", False)])
def test_a_draft_edited_in_the_editor_is_saved_against_the_revision_the_person_saw(market, tmp_path, monkeypatch, capsys, editor, saved):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather", "name": "Weather"}]}))
    # The page changes after the person opened it: a save must not take the newer revision.
    market.answer(
        "GET",
        "/developer/plugins/weather/listing",
        httpx.Response(200, json=_listing(SEEN_REVISION)),
        httpx.Response(200, json=_listing(SEEN_REVISION + 1)),
    )
    market.answer("PUT", "/developer/plugins/weather/listing/draft", httpx.Response(200, json=_listing(SEEN_REVISION + 1)))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    script = tmp_path / "editor.sh"
    script.write_text('#!/bin/sh\nprintf \'{"name": "Weather, rewritten"}\\n\' > "$1"\n' if editor == "rewrites" else "#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    monkeypatch.setenv("VISUAL", str(script))
    # The headless driver cannot give the terminal up; the editor runs for real all the same.
    monkeypatch.setattr(PluginApp, "suspend", lambda self: contextlib.nullcontext())
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("2")
            await _idle(pilot, app)
            await pilot.press("enter")
            await _idle(pilot, app)
            await pilot.press("right_square_bracket")
            await _idle(pilot, app)
            await pilot.press("e")
            await _idle(pilot, app)
            return _message(app)

    message = asyncio.run(scenario())

    puts = [json.loads(request.content) for request in market.requests if request.method == "PUT"]
    if saved:
        assert puts == [{"revision": SEEN_REVISION, "content": {"name": "Weather, rewritten"}}]
    else:
        assert puts == []
        assert message == "the draft is unchanged: nothing saved"
    assert not list(tmp_path.glob("**/epicstaff-*.json"))


# --- the menu, the command line, the market's text ---------------------------------------------


def test_the_command_line_completes_and_runs_a_command(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("colon")
            await _type(pilot, "market who")
            await pilot.press("tab")
            completed = app.screen.query_one("#prompt-input").value
            await pilot.press("enter")
            await _idle(pilot, app)
            return completed, app.screen.query_one("#overlay").text

    completed, output = asyncio.run(scenario())

    assert completed == "market whoami "
    assert f"email: {ACCOUNT['email']}" in output


MARKUP = "[@click=bell]x[/]"
"""Markup that would run an action on a click."""


def test_a_market_s_text_is_shown_as_written_and_never_read_as_markup(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather", "name": MARKUP, "state": MARKUP}]}))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("2")
            await _idle(pilot, app)
            rows = app.screen.current.query_one("#plugin-list", Table).rows
            strip = rows.render_line(0)
            return "".join(segment.text for segment in strip), [segment.style for segment in strip if segment.style]

    text, styles = asyncio.run(scenario())

    assert text.count(MARKUP) == 2
    assert not [style for style in styles if "@click" in (style.meta or {})]



# --- several accounts --------------------------------------------------------------------------


def _menu(app):
    menu = app.screen.query_one(Menu)
    return [str(menu.get_option_at_index(index).id) for index in range(menu.option_count)]


def _bearers(market, path):
    return [request.headers["authorization"].removeprefix("Bearer ") for request in market.requests if request.url.path == f"/api/cli{path}"]


def test_a_second_account_at_a_market_is_kept_beside_the_first_and_s_switches_between_them(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    ops = {"id": "acc-2", "email": "Ops.Admin@example.com"}
    market.answer(
        "POST",
        "/session",
        httpx.Response(201, json={"token": SESSION, "session": {"label": "laptop", "expires_at": "2099-01-01T00:00:00Z"}, "account": ops, "role": "admin"}),
    )
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": []}))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("S")
            await pilot.pause()
            await pilot.press("end", "enter")
            await _until(pilot, lambda: app.screen.query("#sign-in") and app.screen.query_one("#sign-in").display, "the sign-in")
            # Market and e-mail are filled from the history: the person changes the e-mail.
            prefilled = app.screen.query_one("#market").value
            await pilot.press("shift+tab", "end", "ctrl+u")
            await _type(pilot, ops["email"])
            await pilot.press("tab")
            await _type(pilot, PASSWORD)
            await pilot.press("enter")
            await _until(pilot, lambda: isinstance(app.screen, MainScreen) and app.screen.session.account.profile == "ops-admin", "the second account")
            await pilot.pause()
            as_admin = _menu(app), str(app.screen.query_one("#header-left").render())
            await pilot.press("2")
            await _idle(pilot, app)
            await pilot.press("S")
            await pilot.pause()
            await pilot.press("home", "enter")
            await _idle(pilot, app)
            return prefilled, as_admin, _menu(app)

    prefilled, (admin_menu, admin_header), developer_menu = asyncio.run(scenario())

    assert prefilled == ORIGIN
    kept = {profile["name"]: profile["account"]["email"] for profile in list_profiles()["markets"][0]["profiles"]}
    assert kept == {"default": ACCOUNT["email"], "ops-admin": ops["email"]}
    assert "Review" in admin_menu and "Review" not in developer_menu
    assert "ops-admin" in admin_header
    assert _bearers(market, "/developer/plugins") == [SESSION, DEVELOPER_TOKEN]
    history = StateFile(state_path()).markets()
    assert {"url": ORIGIN, "email": ops["email"]} in history and {"url": ORIGIN, "email": ACCOUNT["email"]} in history


def test_a_load_begun_as_one_account_that_ends_after_switching_is_dropped(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("admin", "admin_token")))
    _keep_token(monkeypatch, ADMIN_TOKEN, capsys, profile="admin")
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    released = threading.Event()

    def plugins(request):
        if request.headers["authorization"] == f"Bearer {DEVELOPER_TOKEN}":
            released.wait(10)
            return httpx.Response(200, json={"results": [{"id": "from-developer"}]})
        return httpx.Response(200, json={"results": [{"id": "from-admin"}]})

    market.answer("GET", "/developer/plugins", plugins)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("2")
            await _until(pilot, lambda: app.screen.busy is not None, "the developer's load")
            await pilot.press("S")
            await pilot.pause()
            await pilot.press("home", "enter")
            await pilot.pause()
            switched_to = app.screen.session.account.profile
            released.set()
            await _until(pilot, lambda: len(_bearers(market, "/developer/plugins")) == 2, "the admin's load")
            await _idle(pilot, app)
            return switched_to, [row.key for row in app.screen.current.query_one("#plugin-list", Table).all_rows]

    switched_to, shown = asyncio.run(scenario())

    assert switched_to == "admin"
    assert shown == ["from-admin"]


def test_the_menu_turns_the_tabs_of_its_item(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("4", "h")
            await pilot.pause()
            keys = _key_bar(app)
            await pilot.press("right_square_bracket")
            await pilot.pause()
            return app.screen.query_one(Menu).has_focus, keys, app.screen.current.query_one("#account-tabs").current

    menu_focused, keys, tab = asyncio.run(scenario())

    assert menu_focused and "[ ] tabs" in keys
    assert tab == "Two-factor"
