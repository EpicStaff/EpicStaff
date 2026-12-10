"""The terminal UI driven headless with Textual's pilot, by key presses only, against the fake
market and the real local commands.

- With a kept sign-in the market still accepts, the octopus gives way to the main screen.
- Without one, the sign-in fields appear: a market chosen from the history fills the e-mail, the
  password is sent, the Password line becomes a Code line for the two-factor code, and neither
  the password, the code nor the session reaches the state file or the log.
- From Folder, v validates, p packs and verifies, u uploads that package and lands on the new
  build in Plugins, which is watched until ready; on Versions, n makes its version with that
  build, and s and y submit the version. A package whose verification fails is not offered for
  upload.
- On Versions, the keys are what the market lets the person do to the selected version; a market
  without versions shows its published ones, and only their deprecation changes. A deprecation
  sends the Store page revision read during this visit of the plugin, or none.
- Review is in the menu only for an administrator.
- `:` runs any command, Tab completing its words.
- Text from a market is shown as written, never read as markup.
"""

import asyncio
import threading
import contextlib
import json
import tempfile
import shutil
import time
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("textual")

from epicstaff_store.cli.invoke import CommandResult, invoke  # noqa: E402
from epicstaff_store.cli.main import main  # noqa: E402
from epicstaff_store.tui import engine as engine_module  # noqa: E402
from epicstaff_store.tui.app import PluginApp  # noqa: E402
from epicstaff_store.tui import main as main_module  # noqa: E402
from epicstaff_store.tui.main import MainScreen, Menu  # noqa: E402
from epicstaff_store.tui.session import Session  # noqa: E402
from epicstaff_store.cli.market_service.profiles import list_profiles  # noqa: E402
from epicstaff_store.tui.state import StateFile, state_path  # noqa: E402
from epicstaff_store.tui.views import PluginsView  # noqa: E402
from epicstaff_store.tui.popup import PickMany, Popup  # noqa: E402
from epicstaff_store.tui.widgets import KeyBar, Table  # noqa: E402
from textual.widgets import Input  # noqa: E402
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
        lambda: isinstance(app.screen, MainScreen) and app.screen.is_mounted and app.screen.query(Menu) and _screen(app).query_one(Menu).option_count,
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


def _screen(app):
    """The main screen, under any popup."""
    return next(screen for screen in reversed(app.screen_stack) if isinstance(screen, MainScreen))


def _key_bar(app):
    return _screen(app).query_one(KeyBar).keys


def _message(app):
    return _screen(app).query_one(KeyBar).message


def _popup(app):
    return app.screen if isinstance(app.screen, Popup) else None


def _question(app):
    popup = _popup(app)
    return str(popup.query_one("#popup-question").render()) if popup is not None else None


def _field(app):
    return app.screen.query_one(Input).value


@pytest.fixture
def market(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    fake, _terminal, _clock = install(monkeypatch)
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: None))
    return fake


@pytest.fixture
def clocked_market(tmp_path, monkeypatch):
    """The fake market, and the clock its 429 waits are counted on."""
    clean_user(tmp_path, monkeypatch)
    fake, _terminal, clock = install(monkeypatch)
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: None))
    return fake, clock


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
            return str(_screen(app).query_one("#header-left").render())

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
    return {"release_id": RELEASE_ID, "plugin_id": "weather", "version": "0.1.0", "number": 1, "state": state, "uploaded_at": "2099-01-01T00:00:00Z"}


def _version(name, state, revision=1, **can):
    return {"name": name, "state": state, "revision": revision, "build": {"release_id": RELEASE_ID, "number": 1, "state": "ready"}, "can": can}


@pytest.fixture
def publishing(plugin_source, market, tmp_path, monkeypatch, capsys):
    """A plugin folder with its app built and a signing key it remembers, signed in with a
    developer token; the fake market takes the upload, checks the build, makes its version and
    takes the version's submit."""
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
        httpx.Response(200, json={"results": [_build("ready")]}),
    )
    # The plugin's view is read when it opens, again once its build left the check, then after the
    # version is made and after it is submitted (a market older than views answers with none).
    market.answer(
        "GET",
        "/developer/plugins/weather",
        httpx.Response(200, json={"id": "weather", "versions": []}),
        httpx.Response(200, json={"id": "weather", "versions": []}),
        httpx.Response(200, json={"id": "weather", "versions": [_version("0.1.0", "draft", submit=True, rename=True, delete=True)]}),
        httpx.Response(200, json={"id": "weather", "versions": [_version("0.1.0", "in_review", 2, withdraw=True)]}),
    )
    market.answer("POST", "/developer/plugins/weather/versions", httpx.Response(201, json=_version("0.1.0", "draft")))
    submitted = _version("0.1.0", "in_review", 2) | {"page": {"number": 1, "state": "in_review"}}
    market.answer("POST", "/developer/plugins/weather/versions/0.1.0/submit", httpx.Response(200, json=submitted))
    return source


async def _idle(pilot, app):
    await _until(pilot, lambda: _screen(app).busy is None, "the command")
    await pilot.pause()


def test_folder_validates_packs_uploads_and_lands_on_the_watched_build_whose_version_n_makes_and_s_y_submits(publishing, market):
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
            # The app has no lock: pack may go without one (it warns), so the question takes empty.
            lock_question = _question(app), _field(app)
            await pilot.press("enter")
            await pilot.pause()
            key_question = _question(app), _field(app)
            await pilot.press("enter")
            await _idle(pilot, app)
            packed = _message(app)
            await pilot.press("escape")  # the pack's warnings: no lock
            await pilot.press("u")
            await _until(pilot, lambda: _screen(app).current.NAME == PluginsView.NAME, "the Plugins pane")
            plugins = _screen(app).current
            builds = plugins.query_one("#builds", Table)
            await _until(pilot, lambda: builds.current is not None and builds.current.data["state"] == "ready", "the build ready")
            await _idle(pilot, app)
            selected = builds.current.key
            build_keys = _key_bar(app)
            await pilot.press("left_square_bracket")
            await _idle(pilot, app)
            await pilot.press("n")
            await _idle(pilot, app)
            await _until(pilot, lambda: _popup(app) is not None, "the new version popup")
            await pilot.press("enter")
            await pilot.pause()
            name = _field(app)
            await pilot.press("enter", "enter")
            await _idle(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            question = _question(app), app.screen.query_one("#popup-box").border_title
            await pilot.press("y")
            await _until(pilot, lambda: any(request.url.path.endswith("/submit") for request in market.requests), "the submit")
            await _idle(pilot, app)
            return validated, lock_question, key_question, packed, selected, build_keys, name, question, _message(app)

    validated, lock_question, key_question, packed, selected, build_keys, name, question, submitted = asyncio.run(scenario())

    assert "is valid" in validated and "packed and verified" in packed and "warning" in packed
    # What went with the version outlives the versions read again after it.
    assert submitted.endswith("submitted for review; Store page draft #1 went with it")
    assert "leave empty to pack without a lock" in lock_question[0] and lock_question[1] == ""
    assert key_question[0].startswith("The secret key to sign the package with") and key_question[1].endswith("signing.key")
    paths = [request.url.path for request in market.requests]
    assert "/api/cli/uploads" in paths and f"/api/cli/uploads/{RELEASE_ID}" in paths
    assert selected == RELEASE_ID
    assert "submit" not in build_keys
    assert name == "0.1.0"
    created = [json.loads(request.content) for request in market.requests if request.url.path == "/api/cli/developer/plugins/weather/versions"]
    assert created == [{"name": "0.1.0", "release_id": RELEASE_ID}]
    assert question[0] == "Submit weather 0.1.0 with build (1) for review?" and "Submit for review" in str(question[1])
    submitted = [json.loads(request.content) for request in market.requests if request.url.path.endswith("/submit")]
    assert submitted == [{"revision": 1}]
    assert StateFile(state_path()).values(str(publishing.resolve()))["uploaded_release"] == RELEASE_ID


def test_a_package_that_fails_its_verification_is_not_offered_for_upload(publishing, market):
    def verification_fails(command_line, **options):
        if command_line[0] == "verify":
            return CommandResult(tuple(command_line), 1, error={"code": "signature_invalid", "message": "bad"})
        return invoke(command_line, **options)

    app = _app(publishing, runner=verification_fails)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1", "p", "enter", "enter")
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
            await pilot.press("1", "p", "enter", "enter")
            await _idle(pilot, app)
            await pilot.press("escape", "u")  # past the pack's warnings: no lock
            await _until(pilot, lambda: any(request.url.path == f"/api/cli/uploads/{RELEASE_ID}" for request in market.requests), "the status read")
            await _until(pilot, lambda: not _screen(app).watches, "the watch to end")
            await _idle(pilot, app)
            return _message(app)

    message = asyncio.run(scenario())

    assert message.startswith(f"build {RELEASE_ID}: ")
    assert StateFile(state_path()).values(str(publishing.resolve()))["uploaded_release_state"] == "verifying"


# --- versions ---------------------------------------------------------------------------------


VERSION_ACTIONS = frozenset({"new version", "build", "what's new", "rename", "submit", "withdraw", "delete", "deprecate", "undeprecate"})


def _version_actions(keys):
    """The version actions the key bar offers, by their whole labels (`U undeprecate` is not
    `D deprecate`)."""
    labels = {entry[4:] if entry.startswith("[ ] ") else entry.partition(" ")[2] for entry in keys.split("  ")}
    return labels & VERSION_ACTIONS


async def _open_versions(pilot, app):
    await _main(pilot, app)
    await pilot.press("2")
    await _idle(pilot, app)
    await pilot.press("enter")
    await _idle(pilot, app)
    await pilot.press("left_square_bracket")
    await _idle(pilot, app)


def _key_bars_per_row(market, tmp_path, monkeypatch, capsys, rows):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather", "name": "Weather"}]}))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_versions(pilot, app)
            keys = []
            for _ in range(rows):
                keys.append(_version_actions(_key_bar(app)))
                await pilot.press("down")
                await pilot.pause()
            return keys

    return asyncio.run(scenario())


def test_the_versions_keys_are_what_the_market_lets_the_person_do_to_the_selected_version(market, tmp_path, monkeypatch, capsys):
    versions = [
        _version("2.1.0", "draft", submit=True, rename=True, delete=True),
        _version("2.0.1", "in_review", withdraw=True),
        _version("2.0.0", "released", deprecate=True),
        _version("1.0.0", "released", undeprecate=True),
        _version("0.9.0", "revoked"),
        _version("0.8.0", "cannot_be_published"),
    ]
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather", "versions": versions}))

    keys = _key_bars_per_row(market, tmp_path, monkeypatch, capsys, len(versions))

    # A draft exists, so no new version is offered: a plugin has one unreleased version at a time.
    assert keys == [
        {"build", "what's new", "rename", "submit", "delete"},
        {"withdraw"},
        {"deprecate"},
        {"undeprecate"},
        set(),
        set(),
    ]


@pytest.mark.parametrize(
    ("states", "offered"),
    [
        (["released", "revoked", "cannot_be_published"], True),
        (["released", "approved"], False),
        (["released", "a_state_from_a_newer_market"], False),
    ],
    ids=["only settled versions", "one being published", "an unknown state"],
)
def test_a_new_version_is_offered_only_when_the_plugin_has_no_unreleased_one(market, tmp_path, monkeypatch, capsys, states, offered):
    versions = [_version(f"1.{index}.0", state) for index, state in enumerate(states)]
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather", "versions": versions}))

    keys = _key_bars_per_row(market, tmp_path, monkeypatch, capsys, 1)

    assert ("new version" in keys[0]) is offered


def test_a_market_without_versions_lists_the_published_ones_and_only_their_deprecation_changes(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather"}))
    published = [{"version": "1.0.0", "deprecation": None}, {"version": "0.9.0", "deprecation": {"message": "old"}}]
    market.answer("GET", "/developer/plugins/weather/listing", httpx.Response(200, json={**_listing(SEEN_REVISION), "versions": published}))

    keys = _key_bars_per_row(market, tmp_path, monkeypatch, capsys, len(published))

    assert keys == [{"deprecate"}, {"undeprecate"}]


class _StorePages:
    """The Store pages of two plugins with a revision each; a deprecation names the current one
    or is refused, and raises it."""

    def __init__(self, market):
        self.revisions = {"weather": SEEN_REVISION, "sun": 3}
        self.deprecated = set()
        self.sent = []
        for plugin in self.revisions:
            base = f"/developer/plugins/{plugin}"
            market.answer("GET", f"{base}/listing", lambda request, plugin=plugin: httpx.Response(200, json=_listing(self.revisions[plugin])))
            market.answer("GET", base, lambda request, plugin=plugin: httpx.Response(200, json={"id": plugin, "versions": [self._version(plugin)]}))
            for method in ("PUT", "DELETE"):
                market.answer(method, f"{base}/versions/2.0.0/deprecation", lambda request, plugin=plugin: self._deprecation(plugin, request))

    def _version(self, plugin):
        deprecated = plugin in self.deprecated
        return _version("2.0.0", "released", deprecate=not deprecated, undeprecate=deprecated)

    def _deprecation(self, plugin, request):
        revision = json.loads(request.content)["revision"]
        self.sent.append((plugin, request.method, revision))
        if revision != self.revisions[plugin]:
            return error(409, "revision_conflict", "The page changed.")
        self.revisions[plugin] += 1
        (self.deprecated.add if request.method == "PUT" else self.deprecated.discard)(plugin)
        return httpx.Response(200, json=_listing(self.revisions[plugin]))


def test_d_then_u_send_the_store_page_s_current_revision_and_never_another_plugin_s(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather"}, {"id": "sun"}]}))
    market.answer("GET", "/developer/plugins/weather/builds", httpx.Response(200, json={"results": []}))
    market.answer("GET", "/developer/plugins/sun/builds", httpx.Response(200, json={"results": []}))
    pages = _StorePages(market)
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    async def deprecate(pilot):
        await pilot.press("D")
        await pilot.pause()
        await _type(pilot, "use 3.0.0")
        await pilot.press("enter")
        await _until(pilot, lambda: pages.sent and pages.sent[-1][1] == "PUT", "the deprecation")
        await _idle(pilot, app)
        await _idle(pilot, app)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("2")
            await _idle(pilot, app)
            # weather: its Store page read on this visit, then D and U on Versions.
            await pilot.press("enter")
            await _idle(pilot, app)
            await pilot.press("right_square_bracket")
            await _idle(pilot, app)
            await pilot.press("right_square_bracket")
            await _idle(pilot, app)
            await deprecate(pilot)
            await pilot.press("U")
            await pilot.pause()
            await pilot.press("y")
            await _until(pilot, lambda: len(pages.sent) == 2, "the undeprecation")
            await _idle(pilot, app)
            await _idle(pilot, app)
            # sun: its Store page never read; weather's revision must not travel to it.
            await pilot.press("escape")
            await _idle(pilot, app)
            await pilot.press("down", "enter")
            await _idle(pilot, app)
            await pilot.press("left_square_bracket")
            await _idle(pilot, app)
            await deprecate(pilot)

    asyncio.run(scenario())

    assert pages.sent == [("weather", "PUT", SEEN_REVISION), ("weather", "DELETE", SEEN_REVISION + 1), ("sun", "PUT", 3)]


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


# A draft refused because the page changed meanwhile is not lost: it stays in its file, and `y`
# opens it again on top of the page as it is now, sent with the new revision.
def test_a_draft_refused_for_a_newer_page_is_kept_and_opened_again_on_top_of_it(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather", "name": "Weather"}]}))
    market.answer(
        "GET",
        "/developer/plugins/weather/listing",
        httpx.Response(200, json=_listing(SEEN_REVISION)),
        httpx.Response(200, json=_listing(SEEN_REVISION + 1)),
    )
    market.answer(
        "PUT",
        "/developer/plugins/weather/listing/draft",
        error(409, "revision_conflict", "The page changed."),
        httpx.Response(200, json=_listing(SEEN_REVISION + 2)),
    )
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    script = tmp_path / "editor.sh"
    # The first edit writes "Mine"; opened again, the editor finds it there and adds to it.
    script.write_text('#!/bin/sh\nif grep -q Mine "$1"; then printf \'{"name": "Mine again"}\\n\' > "$1"; else printf \'{"name": "Mine"}\\n\' > "$1"; fi\n')
    script.chmod(0o755)
    monkeypatch.setenv("VISUAL", str(script))
    monkeypatch.setattr(PluginApp, "suspend", lambda self: contextlib.nullcontext())
    edits = tmp_path / "edits"
    edits.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(edits))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await _press_through(pilot, app, ["2"])
            await _idle(pilot, app)
            await _press_through(pilot, app, ["enter"])
            await _idle(pilot, app)
            await _press_through(pilot, app, ["right_square_bracket", "e"])
            await _until(pilot, lambda: _popup(app) is not None, "the offer to edit again")
            kept = [path.read_text() for path in edits.iterdir()]
            await _idle(pilot, app)
            await pilot.press("y")
            await _until(pilot, lambda: len([request for request in market.requests if request.method == "PUT"]) == 2, "the second save")
            await _idle(pilot, app)
            return kept

    kept = asyncio.run(scenario())

    puts = [json.loads(request.content) for request in market.requests if request.method == "PUT"]
    assert puts == [
        {"revision": SEEN_REVISION, "content": {"name": "Mine"}},
        {"revision": SEEN_REVISION + 1, "content": {"name": "Mine again"}},
    ]
    assert kept == ['{"name": "Mine"}\n']
    assert list(edits.iterdir()) == []


# A current market sends a Store page draft with the next version (`listing submit` is refused);
# one without versions sends it on its own, so only there is `s` offered.
@pytest.mark.parametrize(("plugin", "offered"), [({"id": "weather", "versions": []}, False), ({"id": "weather"}, True)], ids=["a current market", "a market without versions"])
def test_the_store_page_is_submitted_on_its_own_only_on_a_market_without_versions(market, tmp_path, monkeypatch, capsys, plugin, offered):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather", "name": "Weather"}]}))
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json=plugin))
    market.answer("GET", "/developer/plugins/weather/listing", httpx.Response(200, json=_listing(SEEN_REVISION)))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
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
            return _key_bar(app)

    assert ("submit listing" in asyncio.run(scenario())) is offered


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
            completed = _field(app)
            await pilot.press("enter")
            await _idle(pilot, app)
            return completed, _screen(app).query_one("#overlay").text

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
            rows = _screen(app).current.query_one("#plugin-list", Table).rows
            strip = rows.render_line(0)
            return "".join(segment.text for segment in strip), [segment.style for segment in strip if segment.style]

    text, styles = asyncio.run(scenario())

    assert text.count(MARKUP) == 2
    assert not [style for style in styles if "@click" in (style.meta or {})]



def _token(identifier, label, **state):
    return {"id": identifier, "label": label, "scopes": ["plugins:read"], "expires_at": "2099-01-01T00:00:00Z", "state": "active", "revoked": None, **state}


def test_revoked_and_expired_tokens_are_hidden_until_r_and_hidden_again_after_leaving(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    first_page = [
        _token("tok-1", "ci"),
        _token("tok-2", "old-ci", state="revoked", revoked={"at": "2026-01-01T00:00:00Z"}),
        _token("tok-3", "gone-ci", state="expired", expires_at="2026-01-01T00:00:00Z"),
    ]
    # As an administrator's token reads: no state, only a past expiry.
    admin_shaped = {"id": "tok-4", "label": "old-admin", "scopes": [], "expires_at": "2026-01-01T00:00:00Z", "revoked": None}
    tokens = [*first_page, admin_shaped, _token("tok-5", "deploy")]
    market.answer("GET", "/developer/tokens", httpx.Response(200, json={"count": 5, "results": tokens}))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    app = _app(tmp_path)

    def listed():
        return [row.key for row in _screen(app).current.query_one("#account-rows", Table).all_rows]

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("4", *["right_square_bracket"] * 4)
            await _idle(pilot, app)
            seen = {"first": listed(), "bar": _key_bar(app)}
            await pilot.press("R")
            await pilot.pause()
            seen["shown"] = listed()
            await pilot.press("1", "4")
            await _idle(pilot, app)
            seen["again"] = listed()
            return seen

    seen = asyncio.run(scenario())

    assert seen["first"] == ["tok-1", "tok-5"]
    assert "3 revoked/expired hidden" in seen["bar"]
    assert seen["shown"] == ["tok-1", "tok-2", "tok-3", "tok-4", "tok-5"]
    assert seen["again"] == ["tok-1", "tok-5"]


# --- forgetting what Folder remembers ------------------------------------------------------------


# `c` forgets one remembered path of the folder and `x` the folder itself, each after a yes; only
# the memory file changes, never a folder or a file on disk.
def test_folder_forgets_a_remembered_path_then_the_folder_and_leaves_the_disk_alone(plugin_source, market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    source, _spa = plugin_source
    folder = str(source.resolve())
    lock, key = tmp_path / "package-lock.json", tmp_path / "signing.key"
    lock.write_text("{}")
    key.write_text("secret")
    state = StateFile(state_path())
    state.remember_folder(folder)
    state.remember(folder, {"spa_lock": str(lock), "key": str(key)})
    state.remember_key_file(str(key))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1", "c")
            await _until(pilot, lambda: _popup(app) is not None, "the paths")
            offered = [choice.value for choice in _popup(app).steps[0].choices]
            await pilot.press("enter")
            await _until(pilot, lambda: (_question(app) or "").startswith("Forget the app's lock"), "the confirmation")
            await pilot.press("y")
            await pilot.pause()
            after_path = StateFile(state_path()).values(folder)
            await pilot.press("x")
            await _until(pilot, lambda: _popup(app) is not None, "the folder's confirmation")
            await pilot.press("y")
            await pilot.pause()
            return offered, after_path

    offered, after_path = asyncio.run(scenario())

    assert offered == ["the app's lock", "the signing key"]
    assert "spa_lock" not in after_path and after_path["key"] == str(key)
    kept = json.loads(state_path().read_text())
    assert folder not in kept["folders"] and folder not in kept.get("folder_history", [])
    assert lock.read_text() == "{}" and key.read_text() == "secret" and (source / "manifest.json").is_file()


# --- popups ------------------------------------------------------------------------------------

NEW_TOKEN = "esm_dt_" + "N" * 43


def _as_session(market, monkeypatch, capsys):
    """Signed in as a person (a CLI session), which token and key changes need."""
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", SESSION)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "cli_session")))


async def _tokens_tab(pilot, app):
    await _main(pilot, app)
    await pilot.press("4", *["right_square_bracket"] * 4)
    await _idle(pilot, app)


def _token_popup_to_password(pilot, app):
    """`n` on Tokens: a label, two scopes ticked, no days; then the command asks the password."""
    return _press_through(pilot, app, ["n", *"github", "enter", "space", "j", "j", "space", "enter", "enter"])


async def _press_through(pilot, app, keys):
    for key in keys:
        await pilot.press(key)
    await pilot.pause()


async def _asked(pilot, app, prompt):
    await _until(pilot, lambda: _popup(app) is not None and (_question(app) or "").startswith(prompt), prompt)


def test_a_ci_token_is_made_from_one_popup_label_ticked_scopes_and_days_then_shown_once(market, tmp_path, monkeypatch, capsys):
    _as_session(market, monkeypatch, capsys)
    market.answer("GET", "/developer/tokens", httpx.Response(200, json={"count": 0, "results": []}))
    market.answer("POST", "/developer/tokens", httpx.Response(201, json={**_token("tok-9", "github"), "token": NEW_TOKEN}))
    app = _app(tmp_path)

    async def scenario():
        seen = {}
        async with app.run_test(size=(80, 24)) as pilot:
            await _tokens_tab(pilot, app)
            await _press_through(pilot, app, ["n", *"github", "enter"])
            # Nothing ticked: enter stays on the scopes.
            await _press_through(pilot, app, ["enter"])
            seen["held"] = isinstance(app.screen.step, PickMany)
            await _press_through(pilot, app, ["space", "j", "j", "space", "enter", "escape"])
            seen["back"] = sorted(app.screen.values.get("scopes", []))
            await _press_through(pilot, app, ["enter", "enter"])
            await _asked(pilot, app, "Password")
            seen["masked"] = app.screen.query_one(Input).password
            await _type(pilot, PASSWORD)
            await pilot.press("enter")
            await _asked(pilot, app, "Code")
            await _type(pilot, CODE)
            await pilot.press("enter")
            await _until(pilot, lambda: _popup(app) is not None and NEW_TOKEN in (_question(app) or ""), "the token shown once")
            await pilot.press("enter")
            await pilot.pause()
            seen["closed"] = _popup(app) is None
            seen["log"] = "\n".join(str(line.text) for line in _screen(app).query_one("#log").lines)
            return seen

    seen = asyncio.run(scenario())

    assert seen["held"] and seen["back"] == ["builds:read", "plugins:read"]
    assert seen["masked"] and seen["closed"]
    created = [json.loads(request.content) for request in market.requests if request.method == "POST"]
    assert len(created) == 1
    body = created[0]
    assert (body["label"], sorted(body["scopes"])) == ("github", ["builds:read", "plugins:read"])
    assert "expires_in_days" not in body and body["confirm"]["password"] == PASSWORD
    kept = state_path().read_text() if state_path().exists() else ""
    for secret in (PASSWORD, CODE, NEW_TOKEN):
        assert secret not in seen["log"] and secret not in kept


def test_esc_on_the_password_step_stops_the_command_and_sends_nothing(market, tmp_path, monkeypatch, capsys):
    _as_session(market, monkeypatch, capsys)
    market.answer("GET", "/developer/tokens", httpx.Response(200, json={"count": 0, "results": []}))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _tokens_tab(pilot, app)
            await _token_popup_to_password(pilot, app)
            await _asked(pilot, app, "Password")
            await pilot.press("escape")
            await _idle(pilot, app)
            return _popup(app), _screen(app).busy

    popup, busy = asyncio.run(scenario())

    assert popup is None and busy is None
    assert not [request for request in market.requests if request.method == "POST"]


def test_esc_hides_a_popup_whose_command_runs_and_the_ui_takes_keys_meanwhile(market, tmp_path, monkeypatch, capsys):
    _as_session(market, monkeypatch, capsys)
    released = threading.Event()

    def blocking(command_line, **options):
        if list(command_line[:3]) == ["market", "account", "password"]:
            released.wait(10)
            return CommandResult(tuple(command_line), 0, data={})
        return invoke(command_line, **options)

    app = _app(tmp_path, runner=blocking)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("4")
            await _idle(pilot, app)
            await pilot.press("P")
            await _until(pilot, lambda: _screen(app).busy is not None and _popup(app) is not None, "the command")
            await pilot.press("escape")
            await pilot.pause()
            hidden = _popup(app) is None
            await pilot.press("L")
            await pilot.pause()
            log_open = _screen(app).query_one("#log").display
            running = _screen(app).busy is not None
            released.set()
            await _idle(pilot, app)
            return hidden, log_open, running, _popup(app)

    hidden, log_open, running, popup = asyncio.run(scenario())

    assert hidden and log_open and running
    assert popup is None


def test_a_destructive_confirmation_takes_only_y_and_a_failed_revoke_keeps_the_token(market, tmp_path, monkeypatch, capsys):
    _as_session(market, monkeypatch, capsys)
    market.answer("GET", "/developer/tokens", httpx.Response(200, json={"count": 1, "results": [_token("tok-1", "ci")]}))
    market.answer("POST", "/developer/tokens/tok-1/revoke", error(503, "unavailable", "Try later."))
    app = _app(tmp_path)

    def posts():
        return [request for request in market.requests if request.method == "POST"]

    async def scenario():
        seen = {}
        async with app.run_test(size=SIZE) as pilot:
            await _tokens_tab(pilot, app)
            await _press_through(pilot, app, ["x", "enter"])
            seen["enter"] = _popup(app) is not None and not posts()
            await _press_through(pilot, app, ["n"])
            await _idle(pilot, app)
            seen["n"] = _popup(app) is None and not posts()
            await _press_through(pilot, app, ["x", "y"])
            await _until(pilot, lambda: posts(), "the revoke")
            await _idle(pilot, app)
            seen["listed"] = [row.key for row in _screen(app).current.query_one("#account-rows", Table).all_rows]
            return seen

    seen = asyncio.run(scenario())

    assert seen["enter"] and seen["n"]
    assert len(posts()) == 1
    assert seen["listed"] == ["tok-1"]


# --- reading from the market --------------------------------------------------------------------


def _gets(market, path, since=0):
    return [request for request in market.requests[since:] if request.method == "GET" and request.url.path == f"/api/cli{path}"]


def _account_view(*tokens):
    return {
        "view": "account",
        "generated_at": "2026-12-09T10:00:00Z",
        "profile": whoami("developer", "cli_session"),
        "two_factor": {"enabled": True},
        "sessions": {"results": []},
        "pending_actions": {"results": []},
        "tokens": {"count": len(tokens), "results": list(tokens)},
    }


# Every pane and tab of it is one view, kept 15 seconds: moving around reads nothing again; ctrl+r
# reads it once however often it is pressed within 2 seconds; a change is one request whose
# answer holds the pane, drawn with no read of its own.
def test_a_pane_is_one_view_read_once_and_a_change_is_one_request_answered_with_it(market, tmp_path, monkeypatch, capsys):
    _as_session(market, monkeypatch, capsys)
    after = _account_view(_token("tok-1", "ci", state="revoked"), _token("tok-2", "deploy"))
    market.answer("GET", "/views/account", httpx.Response(200, json=_account_view(_token("tok-1", "ci"))))
    market.answer("GET", "/views/keys", httpx.Response(200, json={"view": "keys", "generated_at": "now", "keys": {"count": 0, "results": []}}))
    market.answer("POST", "/developer/tokens/tok-1/revoke", httpx.Response(200, json={**_token("tok-1", "ci", state="revoked"), "view": after}))
    app = _app(tmp_path)

    async def scenario():
        seen = {}
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            started = len(market.requests)
            await _tokens_tab(pilot, app)
            for _round in range(3):
                # Around the five Account tabs back to Tokens, then to Keys and back.
                await _press_through(pilot, app, ["right"] * 5)
                await _idle(pilot, app)
                await _press_through(pilot, app, ["3"])
                await _idle(pilot, app)
                await _press_through(pilot, app, ["4"])
                await _idle(pilot, app)
            seen["shown"] = (len(_gets(market, "/views/account", started)), len(_gets(market, "/views/keys", started)), len(market.requests) - started)
            # Folder reads no market: its ctrl+r does not start the 2 s wait of the next one.
            await _press_through(pilot, app, ["1", "ctrl+r", "4"])
            await _idle(pilot, app)
            await _press_through(pilot, app, ["ctrl+r"])
            await _idle(pilot, app)
            await _press_through(pilot, app, ["ctrl+r"])
            await _idle(pilot, app)
            seen["ctrl+r"] = len(_gets(market, "/views/account", started)), _message(app)
            before = len(market.requests)
            await _press_through(pilot, app, ["x", "y"])
            await _until(pilot, lambda: len(market.requests) > before, "the revoke")
            await _idle(pilot, app)
            seen["change"] = market.requests[before:], [row.key for row in _screen(app).current.query_one("#account-rows", Table).all_rows]
            return seen

    seen = asyncio.run(scenario())

    assert seen["shown"] == (1, 1, 2)
    assert seen["ctrl+r"] == (2, "just reloaded")
    sent, listed = seen["change"]
    assert [(request.method, request.url.path, request.url.params.get("return_view")) for request in sent] == [
        ("POST", "/api/cli/developer/tokens/tok-1/revoke", "/views/account")
    ]
    assert listed == ["tok-2"]


# A 429 holds every read of the market until its Retry-After: a pane asked meanwhile sends nothing,
# the header counts down, and nothing is read again by itself once the wait is over.
def test_a_429_holds_the_market_s_reads_until_its_wait_ends_and_nothing_retries_by_itself(clocked_market, tmp_path, monkeypatch, capsys):
    market, clock = clocked_market
    monkeypatch.setattr(main_module, "RELOAD_SECONDS", 0)
    _as_session(market, monkeypatch, capsys)
    market.answer(
        "GET",
        "/developer/keys",
        error(429, "too_many_requests", "Too many requests from this address.", headers={"Retry-After": "30"}),
        httpx.Response(200, json={"count": 0, "results": []}),
    )
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("3")
            await _until(pilot, lambda: "wait 30s" in _message(app), "the wait")
            await _idle(pilot, app)
            reads = [len(_gets(market, "/developer/keys"))]
            await pilot.press("ctrl+r")
            await _idle(pilot, app)
            reads.append(len(_gets(market, "/developer/keys")))
            await pilot.pause(0.3)
            header = str(_screen(app).query_one("#header-right").render())
            clock.now += 31
            await pilot.pause(0.5)
            reads.append(len(_gets(market, "/developer/keys")))
            await pilot.press("ctrl+r")
            await _idle(pilot, app)
            reads.append(len(_gets(market, "/developer/keys")))
            return reads, header

    reads, header = asyncio.run(scenario())

    assert reads == [1, 1, 1, 2]
    assert "market: wait 30s" in header


def test_another_account_never_sees_the_lists_read_for_the_one_before(market, tmp_path, monkeypatch, capsys):
    other = "esm_dt_" + "E" * 43
    market.secrets.add(other)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    _keep_token(monkeypatch, other, capsys, profile="other")

    def keys(request):
        mine = request.headers["authorization"].endswith(other)
        key = {"id": "key-2" if mine else "key-1", "key_id": "OTHER" if mine else "FIRST", "label": "k", "purpose": "production", "state": "active"}
        return httpx.Response(200, json={"count": 1, "results": [key]})

    market.answer("GET", "/developer/keys", keys)
    app = _app(tmp_path)

    def listed():
        return [row.key for row in _screen(app).views["Keys"].query_one(Table).all_rows]

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("3")
            await _idle(pilot, app)
            first = listed()
            await pilot.press("S")
            await pilot.pause()
            accounts = _screen(app).query_one("#accounts", Table).all_rows
            index = next(position for position, row in enumerate(accounts) if "other" in row.cells)
            await _press_through(pilot, app, ["home", *["down"] * index, "enter"])
            await _idle(pilot, app)
            await pilot.press("3")
            await _idle(pilot, app)
            return first, listed()

    first, then = asyncio.run(scenario())

    assert first == ["FIRST"] and then == ["OTHER"]


def _draft(name, revision):
    return {"name": name, "state": "draft", "revision": revision, "build": None, "can": {"submit": True, "rename": True, "delete": True}}


def _ready_build(version, number, release):
    return {"release_id": release, "plugin_id": "weather", "version": version, "number": number, "state": "ready", "uploaded_at": "2099-01-01T00:00:00Z"}


def test_a_build_that_finishes_its_check_is_offered_by_b_at_once(plugin_source, market, tmp_path, monkeypatch, capsys):
    source, _spa = plugin_source
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    StateFile(state_path()).remember(str(source.resolve()), {"uploaded_release": RELEASE_ID, "uploaded_release_state": "checking"})
    finished = threading.Event()
    allowed = threading.Event()

    def status(request):
        if allowed.is_set():
            finished.set()
            return httpx.Response(200, json=_build("ready"))
        return httpx.Response(200, json=_build("checking"))

    market.answer("GET", f"/uploads/{RELEASE_ID}", status)
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather"}]}))
    market.answer("GET", "/developer/plugins/weather/builds", lambda request: httpx.Response(200, json={"results": [_build("ready" if finished.is_set() else "checking")]}))
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather", "versions": [_draft("0.1.0", 1)]}))
    app = _app(source)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_versions(pilot, app)
            await pilot.press("b")
            await _idle(pilot, app)
            before = _message(app)
            allowed.set()
            await _until(pilot, lambda: "is ready" in _message(app), "the check to end")
            await pilot.press("b")
            await _idle(pilot, app)
            popup = _popup(app)
            return before, [choice.value for choice in popup.steps[0].choices] if popup else None

    before, offered = asyncio.run(scenario())

    assert "no ready build" in before
    assert offered is not None and "0.1.0 (1)" in offered


# `b` asks with the builds shown, reading nothing, and its answer is one request for the version
# selected when it was pressed, with the revision shown.
def test_b_asks_from_the_builds_shown_and_sends_one_request(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather"}]}))
    market.answer("GET", "/developer/plugins/weather/builds", httpx.Response(200, json={"results": [_ready_build("2.1.0", 3, "rel-21"), _ready_build("2.0.0", 2, "rel-20")]}))
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather", "versions": [_draft("2.1.0", 5), _draft("2.0.0", 9)]}))
    market.answer("PUT", "/developer/plugins/weather/versions/2.1.0", httpx.Response(200, json=_draft("2.1.0", 6)))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_versions(pilot, app)
            before = len(market.requests)
            await pilot.press("b")
            await _until(pilot, lambda: _popup(app) is not None, "the build popup", timeout=5)
            asked = market.requests[before:]
            await pilot.press("enter")
            await _until(pilot, lambda: any(request.method == "PUT" for request in market.requests), "the change")
            await _idle(pilot, app)
            return asked

    asked = asyncio.run(scenario())

    assert asked == []
    (put,) = [request for request in market.requests if request.method == "PUT"]
    assert put.url.path == "/api/cli/developer/plugins/weather/versions/2.1.0"
    assert json.loads(put.content) == {"revision": 5, "release_id": "rel-21"}


# A change refused because the version changed meanwhile brings the plugin as it is now: Versions
# shows it at once, read from the refusal, not from another request.
def test_a_conflict_that_carries_the_view_shows_it_with_no_read_of_its_own(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    market.answer("GET", "/views/account", httpx.Response(200, json={"view": "account", "generated_at": "now", "profile": whoami("developer", "developer_token")}))
    market.answer("GET", "/views/plugins", httpx.Response(200, json={"view": "plugins", "generated_at": "now", "plugins": {"results": [{"id": "weather"}]}}))
    shown = {"view": "plugin", "generated_at": "now", "plugin": {"id": "weather", "versions": [_draft("2.1.0", 5)]}, "builds": {"results": []}}
    now = {**shown, "plugin": {"id": "weather", "versions": [{**_draft("2.1.0", 6), "state": "in_review", "can": {"withdraw": True}}]}}
    market.answer("GET", "/views/plugins/weather", httpx.Response(200, json=shown))
    market.answer(
        "POST",
        "/developer/plugins/weather/versions/2.1.0/submit",
        httpx.Response(409, json={"code": "revision_conflict", "message": "The version changed.", "view": now}),
    )
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_versions(pilot, app)
            await pilot.press("s")
            await _until(pilot, lambda: _popup(app) is not None, "the confirmation")
            await pilot.press("y")
            await _until(pilot, lambda: any(request.method == "POST" for request in market.requests), "the submit")
            await _idle(pilot, app)
            rows = _screen(app).current.query_one("#versions", Table).all_rows
            return [row.data["state"] for row in rows], _message(app)

    states, said = asyncio.run(scenario())

    assert states == ["in_review"]
    assert "changed meanwhile" in said
    assert len(_gets(market, "/views/plugins/weather")) == 1
    (post,) = [request for request in market.requests if request.method == "POST"]
    assert post.url.params["return_view"] == "/views/plugins/weather"


# The plugin's view holds the first page of its builds: `b` reads every build when there are more,
# so an older one can still be chosen.
def test_b_reads_every_build_when_the_view_holds_only_the_first_page(market, tmp_path, monkeypatch, capsys):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather"}]}))
    first = [_ready_build("2.1.0", 3, "rel-21"), _ready_build("2.0.0", 2, "rel-20")]

    def builds(request):
        page = request.url.params.get("page")
        return httpx.Response(200, json={"count": 3, "results": [_ready_build("1.0.0", 1, "rel-10")] if page == "2" else first})

    market.answer("GET", "/developer/plugins/weather/builds", builds)
    market.answer("GET", "/developer/plugins/weather", httpx.Response(200, json={"id": "weather", "versions": [_draft("1.0.0", 5)]}))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_versions(pilot, app)
            await pilot.press("b")
            await _until(pilot, lambda: _popup(app) is not None, "the build popup", timeout=5)
            return [choice.value for choice in _popup(app).steps[0].choices]

    offered = asyncio.run(scenario())

    assert any(value.startswith("1.0.0") for value in offered)


# --- several accounts --------------------------------------------------------------------------


def _menu(app):
    menu = _screen(app).query_one(Menu)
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
            await _until(pilot, lambda: isinstance(app.screen, MainScreen) and _screen(app).session.account.profile == "ops-admin", "the second account")
            await pilot.pause()
            as_admin = _menu(app), str(_screen(app).query_one("#header-left").render())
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


def _keep_two_accounts(market, monkeypatch, capsys):
    """A developer kept as `default` and an administrator as `admin`, at the fake market; the
    UI starts as the developer."""
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    _keep_token(monkeypatch, DEVELOPER_TOKEN, capsys)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("admin", "admin_token")))
    _keep_token(monkeypatch, ADMIN_TOKEN, capsys, profile="admin")
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))


def test_the_account_is_not_switched_while_a_command_runs_and_its_result_is_shown(market, tmp_path, monkeypatch, capsys):
    _keep_two_accounts(market, monkeypatch, capsys)
    released = threading.Event()

    def plugins(request):
        released.wait(10)
        return httpx.Response(200, json={"results": [{"id": "weather"}]})

    market.answer("GET", "/developer/plugins", plugins)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("2")
            await _until(pilot, lambda: _screen(app).busy is not None, "the load")
            await pilot.press("S")
            await pilot.pause()
            refused = _message(app), _screen(app).overlay_open
            released.set()
            await _idle(pilot, app)
            return refused, _screen(app).session.account.profile, [row.key for row in _screen(app).current.query_one("#plugin-list", Table).all_rows]

    (message, listed), profile, shown = asyncio.run(scenario())

    assert message == "wait: loading plugins" and not listed
    assert profile == "default" and shown == ["weather"]


def test_a_pack_running_when_s_is_pressed_still_records_its_package(publishing, monkeypatch):
    released = threading.Event()

    def slow_pack(command_line, **options):
        if command_line[0] == "pack":
            released.wait(10)
        return invoke(command_line, **options)

    app = _app(publishing, runner=slow_pack)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await pilot.press("1", "p", "enter", "enter")
            await _until(pilot, lambda: _screen(app).busy is not None, "the pack")
            await pilot.press("S")
            await pilot.pause()
            message = _message(app)
            released.set()
            await _idle(pilot, app)
            return message

    message = asyncio.run(scenario())

    assert message == "wait: packing"
    assert StateFile(state_path()).values(str(publishing.resolve()))["package_built"].endswith(".esplugin")


@pytest.mark.parametrize("change", ["switch", "cancel-sign-in"])
def test_a_build_in_the_market_check_is_still_followed_after_s(plugin_source, market, monkeypatch, capsys, change):
    _keep_two_accounts(market, monkeypatch, capsys)
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: time.sleep(0.01)))
    market.answer("GET", f"/uploads/{RELEASE_ID}", httpx.Response(200, json=_build("checking")))
    source, _spa = plugin_source
    StateFile(state_path()).remember(str(source.resolve()), {"uploaded_release": RELEASE_ID, "uploaded_release_state": "checking"})
    app = _app(source)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            await _until(pilot, lambda: _bearers(market, f"/uploads/{RELEASE_ID}"), "the watch")
            await pilot.press("S")
            await pilot.pause()
            if change == "switch":
                await pilot.press("home", "enter")
            else:
                await pilot.press("end", "enter")
                await _until(pilot, lambda: not isinstance(app.screen, MainScreen), "the sign-in")
                await pilot.press("escape")
                await _until(pilot, lambda: isinstance(app.screen, MainScreen), "the main screen")
            asked = len(_bearers(market, f"/uploads/{RELEASE_ID}"))
            await _until(pilot, lambda: len(_bearers(market, f"/uploads/{RELEASE_ID}")) > asked + 2, "the watch to go on")
            return _screen(app).watches, _bearers(market, f"/uploads/{RELEASE_ID}")[-1]

    watches, last_bearer = asyncio.run(scenario())

    assert watches
    assert last_bearer == (ADMIN_TOKEN if change == "switch" else DEVELOPER_TOKEN)


def test_with_a_token_in_the_environment_the_header_shows_whose_it_is_and_s_says_why_it_cannot_switch(market, tmp_path, monkeypatch, capsys):
    _keep_two_accounts(market, monkeypatch, capsys)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", ADMIN_TOKEN)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("admin", "admin_token")))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _main(pilot, app)
            header = str(_screen(app).query_one("#header-left").render())
            await pilot.press("S")
            await pilot.pause()
            return header, _menu(app), _message(app), _screen(app).overlay_open

    header, menu, message, listed = asyncio.run(scenario())

    assert "(admin) · account from EPICSTAFF_MARKET_TOKEN" in header
    assert "Review" in menu
    assert message.startswith("EPICSTAFF_MARKET_TOKEN is set") and not listed


# --- review -----------------------------------------------------------------------------------


def _review(market, monkeypatch, capsys, queued_submission, shown_submission, approval=None, ships=None):
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("admin", "admin_token")))
    _keep_token(monkeypatch, ADMIN_TOKEN, capsys)
    queued = {"id": RELEASE_ID, "plugin_id": "weather", "version": "0.1.0", "state": "in_review"}
    if queued_submission is not None:
        queued["submission_number"] = queued_submission
    shown = {"id": RELEASE_ID, "state": "awaiting_review", "submission": {"number": shown_submission, "submitted_at": "2099-01-01T00:00:00Z"}}
    shown |= ships or {}
    market.answer("GET", "/releases", httpx.Response(200, json={"count": 1, "results": [queued]}))
    market.answer("GET", f"/releases/{RELEASE_ID}", httpx.Response(200, json=shown))
    market.answer("GET", f"/releases/{RELEASE_ID}/findings", httpx.Response(200, json={"count": 0, "results": []}))
    if approval is not None:
        market.answer("POST", f"/releases/{RELEASE_ID}/approve", approval)


async def _open_review(pilot, app):
    await _main(pilot, app)
    await pilot.press("5")
    await _idle(pilot, app)
    await pilot.press("enter")
    await _idle(pilot, app)


def _approvals(market):
    return [json.loads(request.content) for request in market.requests if request.url.path.endswith("/approve")]


def _queue_reads(market):
    return sum(request.url.path == "/api/cli/releases" for request in market.requests)


# The number sent is the one of the release read when its details opened and shown at their top,
# never the queue's (its row here names none) and never one read again at the key.
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(200, json={"state": "approved"}), "✓ weather 0.1.0 approved"),
        (error(409, "submission_changed", "Submitted again."), "it was submitted again"),
    ],
    ids=["decided", "submitted again since"],
)
def test_approving_from_review_names_the_submission_of_the_release_shown(market, tmp_path, monkeypatch, capsys, answer, message):
    _review(market, monkeypatch, capsys, None, 3, approval=answer)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_review(pilot, app)
            details = _screen(app).current.query_one("#review-text").text
            await pilot.press("a")
            await _until(pilot, lambda: _popup(app) is not None, "the confirmation")
            await pilot.press("y")
            await _until(pilot, lambda: _approvals(market), "the approval")
            await _idle(pilot, app)
            return details, _message(app)

    details, said = asyncio.run(scenario())

    assert details.startswith("submission #3")
    assert _approvals(market) == [{"submission": 3}]
    assert sum(request.url.path == f"/api/cli/releases/{RELEASE_ID}" for request in market.requests) == 1
    assert said.startswith(message)
    # The queue is read again after the decision, refused or not.
    assert _queue_reads(market) == 2


PUBLISHED_PAGE = {"summary": "Weather where you are", "description": "Forecasts.", "categories": ["weather"], "tags": [], "icon": "a" * 64, "screenshots": [], "homepage": None, "support_url": None, "privacy_policy_url": None, "data_disclosure": None}
SHIPS = {
    "version_name": "0.1.0",
    "whats_new": "Hourly forecasts.",
    "page": {"number": 4, "content": PUBLISHED_PAGE | {"summary": "Weather anywhere", "icon": "b" * 64}, "published_content": PUBLISHED_PAGE},
}


# An approval publishes the What's new and the Store page change with the build: the reviewer reads
# them first, a changed field published against submitted, and is sent to the console for images.
def test_what_ships_shows_a_changed_store_page_field_and_sends_images_to_the_console(market, tmp_path, monkeypatch, capsys):
    _review(market, monkeypatch, capsys, 1, 1, ships=SHIPS)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_review(pilot, app)
            return _screen(app).current.query_one("#review-text").text

    details = asyncio.run(scenario())

    lines = [line.strip() for line in details.splitlines()]
    summary = lines.index("summary          changed")
    assert lines[summary + 1 : summary + 5] == ["published", "Weather where you are", "submitted", "Weather anywhere"]
    assert "description      unchanged" in lines
    assert "Hourly forecasts." in lines
    assert any(line.startswith("check images in the console: the icon changed") for line in lines)


def _what_ships(market, tmp_path, monkeypatch, capsys, page):
    _review(market, monkeypatch, capsys, 1, 1, ships={"version_name": "0.1.0", "whats_new": "", "page": page})
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_review(pilot, app)
            return _screen(app).current.query_one("#review-text").text

    return asyncio.run(scenario())


# Long page text is read whole: a change past the first 500 characters shows as the changed line.
def test_a_change_deep_in_a_long_description_shows_as_a_line_diff(market, tmp_path, monkeypatch, capsys):
    lines = [f"line {number:02d} " + "x" * 52 for number in range(20)]  # 1,200 characters
    published = "\n".join(lines)
    submitted = published[:900] + "CHANGED" + published[907:]
    page = {"number": 4, "content": PUBLISHED_PAGE | {"description": submitted}, "published_content": PUBLISHED_PAGE | {"description": published}}

    details = _what_ships(market, tmp_path, monkeypatch, capsys, page)

    changed = next(line for line in lines if published.index(line) <= 900 < published.index(line) + len(line))
    shown = [line.strip() for line in details.splitlines()]
    assert f"- {changed}" in shown
    assert f"+ {changed[: 900 - published.index(changed)]}CHANGED{changed[907 - published.index(changed) :]}" in shown


def test_a_long_data_disclosure_is_shown_whole(market, tmp_path, monkeypatch, capsys):
    disclosure = "Sends your city to the forecast service. " * 20 + "THE END"
    page = {"number": 4, "content": PUBLISHED_PAGE | {"data_disclosure": disclosure}, "published_content": None}

    details = _what_ships(market, tmp_path, monkeypatch, capsys, page)

    assert "THE END" in details


def test_the_approval_names_the_store_page_that_goes_with_the_release(market, tmp_path, monkeypatch, capsys):
    _review(market, monkeypatch, capsys, 1, 1, ships=SHIPS)
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_review(pilot, app)
            await pilot.press("a")
            await _until(pilot, lambda: _popup(app) is not None, "the confirmation")
            return str(_popup(app).query_one("#popup-note").render())

    note = asyncio.run(scenario())

    assert f"Approves build {RELEASE_ID} of weather 0.1.0 and its What's new, and Store page #4." in note


# The queue was read before the developer submitted again; the release shown is newer. Nothing is
# decided on either: both are read again.
def test_a_queue_that_names_another_submission_than_the_release_shown_decides_nothing(market, tmp_path, monkeypatch, capsys):
    _review(market, monkeypatch, capsys, 2, 1, approval=httpx.Response(200, json={"state": "approved"}))
    app = _app(tmp_path)

    async def scenario():
        async with app.run_test(size=SIZE) as pilot:
            await _open_review(pilot, app)
            await pilot.press("a")
            await _idle(pilot, app)
            return _popup(app), _screen(app).current.release, _message(app)

    popup, release, said = asyncio.run(scenario())

    assert popup is None and _approvals(market) == []
    assert said.startswith("it was submitted again since the queue was read")
    assert release is None and _queue_reads(market) == 2
