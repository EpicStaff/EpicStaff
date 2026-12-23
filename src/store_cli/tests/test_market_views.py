"""The market's views in the client layer: one copy per (market, profile, view), kept 15 seconds;
requests for the same copy at the same time share one read; a write that asked for a view keeps
the view it answered with (a 409's too) and expires it when it brought none; a market older than
views is found by `/views/account` (or a `not_found` on a view without an id), asked again once a
minute, and never sent `return_view`; signing in or out forgets that profile's reads; a 429 holds
every read of that market until its `Retry-After`, without sending or retrying it."""

import email.utils
import io
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from epicstaff_store.cli.invoke import invoke
from epicstaff_store.cli.main import main
from epicstaff_store.cli.market_service import views
from epicstaff_store.cli.market_service.client import NETWORK, MarketClient, MarketError
from fake_market import ORIGIN, SESSION, clean_user, error, install, whoami

ACCOUNT_VIEW = {
    "view": "account",
    "generated_at": "2026-12-09T10:00:00Z",
    "profile": whoami("developer", "cli_session"),
    "tokens": {"count": 0, "results": []},
}
ACCOUNT_KEY = (ORIGIN, None, views.ACCOUNT)
PLUGIN_KEY = (ORIGIN, None, "/views/plugins/weather")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", SESSION)
    market, _terminal, clock = install(monkeypatch)
    return market, clock


def _gets(market, path):
    return [request for request in market.requests if request.method == "GET" and request.url.path == f"/api/cli{path}"]


def _run(*words, **options):
    return invoke([*words, "--market", ORIGIN], **options)


# --- the cache --------------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize(("age", "reads"), [(14.9, 1), (15.0, 2)], ids=["fresh", "expired"])
def test_a_copy_is_kept_for_15_seconds_then_read_again(age, reads):
    clock = Clock()
    cache = views.ViewCache(clock=clock)
    fetched = []

    def fetch():
        fetched.append(clock.now)
        return {"read": len(fetched)}

    cache.read(ACCOUNT_KEY, fetch)
    clock.now += age

    assert cache.read(ACCOUNT_KEY, fetch) == {"read": reads}
    assert len(fetched) == reads


@pytest.mark.parametrize("fails", [False, True], ids=["answer", "refusal"])
def test_simultaneous_reads_of_one_copy_share_one_request_and_its_outcome(fails):
    cache = views.ViewCache()
    started, release = threading.Event(), threading.Event()
    calls = []

    def fetch():
        calls.append(1)
        started.set()
        release.wait(5)
        if fails:
            raise MarketError("busy", code="unavailable", status=503)
        return {"view": "keys"}

    outcomes = []

    def reader():
        try:
            outcomes.append(cache.read(ACCOUNT_KEY, fetch))
        except MarketError as refused:
            outcomes.append(refused.code)

    first = threading.Thread(target=reader)
    first.start()
    started.wait(5)
    second = threading.Thread(target=reader)
    second.start()
    release.set()
    first.join(5)
    second.join(5)

    assert len(calls) == 1
    assert outcomes == (["unavailable"] * 2 if fails else [{"view": "keys"}] * 2)


# --- writes that answer with the view ----------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ({"display_name": "Alice", "view": {**ACCOUNT_VIEW, "generated_at": "later"}}, {**ACCOUNT_VIEW, "generated_at": "later"}),
        ({"display_name": "Alice", "view": None, "view_error": {"code": "view_timeout", "message": "slow"}}, None),
        ({"display_name": "Alice"}, None),
    ],
    ids=["view", "view null", "no view key"],
)
def test_a_write_s_view_replaces_the_copy_and_a_write_without_one_expires_it(fake, answer, kept):
    market, _clock = fake
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("PUT", "/account/display-name", httpx.Response(200, json=answer))
    assert _run("market", "view", "account").ok

    result = _run("market", "account", "name", "set", "Alice", return_view=views.ACCOUNT)

    assert result.ok
    (put,) = [request for request in market.requests if request.method == "PUT"]
    assert put.url.params["return_view"] == views.ACCOUNT
    assert views.CACHE.peek(ACCOUNT_KEY) == kept


def test_a_409_that_carries_the_view_keeps_it_as_the_fresh_copy(fake):
    market, _clock = fake
    fresh = {"view": "plugin", "generated_at": "now", "plugin": {"id": "weather", "versions": [{"name": "2.1.0", "state": "in_review", "revision": 5}]}}
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer(
        "POST",
        "/developer/plugins/weather/versions/2.1.0/submit",
        httpx.Response(409, json={"code": "revision_conflict", "message": "Changed.", "view": fresh}),
    )
    assert _run("market", "view", "account").ok

    result = _run("market", "dev", "versions", "submit", "weather", "2.1.0", "--revision", "4", return_view="/views/plugins/weather")

    assert result.code == "revision_conflict"
    assert views.CACHE.peek(PLUGIN_KEY) == fresh


def test_a_market_without_views_is_never_sent_return_view_and_its_copy_expires(fake):
    market, _clock = fake
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "cli_session")))
    market.answer("PUT", "/account/display-name", httpx.Response(200, json={"display_name": "Alice"}))
    assert _run("market", "view", "account").ok
    assert views.CACHE.peek(ACCOUNT_KEY) is not None

    assert _run("market", "account", "name", "set", "Alice", return_view=views.ACCOUNT).ok

    (put,) = [request for request in market.requests if request.method == "PUT"]
    assert "return_view" not in put.url.params
    assert views.CACHE.peek(ACCOUNT_KEY) is None


# --- finding a market older than views ----------------------------------------------------------


def test_a_404_on_the_account_view_means_an_older_market_whose_views_are_composed_from_their_parts(fake):
    market, _clock = fake
    market.answer("GET", "/developer/plugins", httpx.Response(200, json={"results": [{"id": "weather"}]}))
    market.answer("GET", "/developer/keys", httpx.Response(200, json={"count": 0, "results": []}))

    plugins = _run("market", "view", "plugins")
    keys = _run("market", "view", "keys")

    assert plugins.ok and plugins.data["view"] == "plugins"
    assert plugins.data["plugins"] == {"results": [{"id": "weather"}]}
    # A part the market does not serve (plugin ids, here 404) is left out, as a view leaves it.
    assert "plugin_ids" not in plugins.data
    assert keys.ok and keys.data["keys"] == {"count": 0, "results": []}
    assert len(_gets(market, views.ACCOUNT)) == 1
    assert _gets(market, "/views/plugins") == [] and _gets(market, views.KEYS) == []


def test_a_404_of_a_plugin_s_view_is_that_plugin_s_and_not_a_sign_of_an_older_market(fake):
    market, _clock = fake
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("GET", "/views/plugins/gone", error(404, "not_found", "No such plugin."))
    market.answer("GET", "/views/plugins/weather", httpx.Response(200, json={"view": "plugin", "plugin": {"id": "weather"}}))

    gone = _run("market", "view", "plugins", "gone")
    weather = _run("market", "view", "plugins", "weather")

    assert gone.code == "not_found"
    assert weather.ok and weather.data["plugin"] == {"id": "weather"}
    assert _gets(market, "/developer/plugins/weather") == []


# --- the market's limit -----------------------------------------------------------------------


def test_a_429_holds_every_read_of_that_market_until_its_retry_after_and_sends_none_meanwhile(fake):
    market, clock = fake
    market.answer(
        "GET",
        "/developer/keys",
        error(429, "too_many_requests", "Too many requests.", headers={"Retry-After": "30"}),
        httpx.Response(200, json={"count": 0, "results": []}),
    )
    market.answer("DELETE", "/account/cli-sessions/s-1", httpx.Response(204))
    client = MarketClient(ORIGIN, None)
    market.secrets.add("")

    with pytest.raises(MarketError) as refused:
        client.request_json("GET", "/developer/keys")
    clock.now += 29
    with pytest.raises(MarketError) as held:
        client.request_json("GET", "/developer/plugins")
    client.request_json("DELETE", "/account/cli-sessions/s-1")
    clock.now += 1
    answer = client.request_json("GET", "/developer/keys")

    assert refused.value.status == 429
    assert (held.value.code, held.value.status, held.value.retry_after) == ("too_many_requests", 429, "1")
    assert [request.url.path for request in market.requests] == [
        "/api/cli/developer/keys",
        "/api/cli/account/cli-sessions/s-1",
        "/api/cli/developer/keys",
    ]
    assert answer.data == {"count": 0, "results": []}


def test_a_read_in_flight_when_its_copy_expires_keeps_nothing():
    cache = views.ViewCache()

    def fetch():
        # A write lands while the read is on its way: what it brings back may predate the write.
        cache.expire(ORIGIN, None, (views.ACCOUNT,))
        return {"read": "before the write"}

    assert cache.read(ACCOUNT_KEY, fetch) == {"read": "before the write"}
    assert cache.peek(ACCOUNT_KEY) is None


# --- what a write expires -----------------------------------------------------------------------

KEPT = (
    views.ACCOUNT,
    views.KEYS,
    views.PLUGINS,
    "/views/plugins/weather",
    views.REVIEW,
    "/views/review/rel-1",
    "/developer/plugins/weather/builds?all=1",
)


@pytest.mark.parametrize(
    ("write_path", "expired"),
    [
        ("/account/display-name", {views.ACCOUNT}),
        ("/developer/tokens/tok-1/revoke", {views.ACCOUNT}),
        ("/admin-tokens/tok-1/revoke", {views.ACCOUNT}),
        # A revoked key makes the builds it signed unpublishable.
        ("/developer/keys/key-1/revoke", {views.KEYS, views.PLUGINS, "/views/plugins/weather"}),
        ("/developer/plugins/weather/versions/2.1.0/submit", {views.PLUGINS, "/views/plugins/weather"}),
        ("/uploads", {views.PLUGINS, "/views/plugins/weather"}),
        ("/releases/rel-1/approve", {views.REVIEW, "/views/review/rel-1"}),
        ("/page-reviews/7/reject", {views.REVIEW, "/views/review/rel-1"}),
        ("/pending-actions/p-1/approve", set(KEPT)),
        ("/something/new", set(KEPT)),
    ],
)
def test_a_write_expires_the_views_of_what_it_changed_and_only_its_own_profile_s(write_path, expired):
    views.reset()
    for path in KEPT:
        views.CACHE.put((ORIGIN, "work", path), {"path": path})
        views.CACHE.put((ORIGIN, "home", path), {"path": path})

    views.written(ORIGIN, "work", write_path, None, {})

    kept = {path for path in KEPT if views.CACHE.peek((ORIGIN, "work", path)) is not None}
    assert kept == set(KEPT) - expired
    assert all(views.CACHE.peek((ORIGIN, "home", path)) is not None for path in KEPT)


@pytest.mark.parametrize(("answer", "expired"), [(error(503, "unavailable", "Down."), True), (error(400, "invalid", "Bad name."), False)], ids=["server error", "refusal"])
def test_a_write_whose_outcome_is_unknown_expires_the_copy_and_a_plain_refusal_keeps_it(fake, answer, expired):
    market, _clock = fake
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("PUT", "/account/display-name", answer)
    assert _run("market", "view", "account").ok

    assert not _run("market", "account", "name", "set", "Alice", return_view=views.ACCOUNT).ok

    assert (views.CACHE.peek(ACCOUNT_KEY) is None) is expired


# --- signing in and out -----------------------------------------------------------------------


@pytest.fixture
def kept_session(tmp_path, monkeypatch, capsys):
    clean_user(tmp_path, monkeypatch)
    market, _terminal, _clock = install(monkeypatch)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "cli_session")))
    market.answer("DELETE", "/session", httpx.Response(204))
    monkeypatch.setattr("sys.stdin", io.StringIO(SESSION + "\n"))
    assert main(["market", "login", "--market", ORIGIN, "--token-stdin"]) == 0
    return monkeypatch


@pytest.mark.parametrize("command", ["login", "logout"])
def test_signing_in_or_out_forgets_what_was_read_with_that_profile(kept_session, command):
    for profile in ("default", "other"):
        views.CACHE.put((ORIGIN, profile, views.KEYS), {"keys": profile})
    kept_session.setattr("sys.stdin", io.StringIO(SESSION + "\n"))
    words = ["market", "login", "--token-stdin"] if command == "login" else ["market", "logout"]

    assert main([*words, "--market", ORIGIN]) == 0

    assert views.CACHE.peek((ORIGIN, "default", views.KEYS)) is None
    assert views.CACHE.peek((ORIGIN, "other", views.KEYS)) == {"keys": "other"}


# --- a market that changes -----------------------------------------------------------------------


@pytest.fixture
def clocked(fake, monkeypatch):
    market, clock = fake
    monkeypatch.setattr(views, "time", SimpleNamespace(monotonic=clock.monotonic))
    return market, clock


def test_a_market_that_stops_serving_views_is_composed_from_then_on(clocked):
    market, _clock = clocked
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("GET", views.KEYS, error(404, "not_found", "Not found."))
    market.answer("GET", "/developer/keys", httpx.Response(200, json={"count": 0, "results": []}))
    assert _run("market", "view", "account").ok

    keys = _run("market", "view", "keys")

    assert keys.ok and keys.data["keys"] == {"count": 0, "results": []}
    assert views.supports(ORIGIN) is False


def test_a_server_error_on_a_view_says_nothing_of_whether_the_market_serves_views(clocked):
    market, _clock = clocked
    market.answer("GET", views.ACCOUNT, httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("GET", views.KEYS, error(503, "unavailable", "Down."))
    assert _run("market", "view", "account").ok

    assert _run("market", "view", "keys").code == "unavailable"
    assert views.supports(ORIGIN) is True
    assert _gets(market, "/developer/keys") == []


@pytest.mark.parametrize(("after", "asked"), [(59, 1), (60, 2)], ids=["within a minute", "a minute on"])
def test_an_older_market_is_asked_again_once_a_minute_so_an_upgrade_is_noticed(clocked, after, asked):
    market, clock = clocked
    market.answer("GET", views.ACCOUNT, error(404, "not_found", "Not found."), httpx.Response(200, json=ACCOUNT_VIEW))
    market.answer("GET", views.KEYS, httpx.Response(200, json={"view": "keys", "keys": {"count": 1, "results": []}}))
    market.answer("GET", "/developer/keys", httpx.Response(200, json={"count": 0, "results": []}))
    assert _run("market", "view", "keys").ok
    clock.now += after
    views.CACHE.clear()

    keys = _run("market", "view", "keys")

    assert len(_gets(market, views.ACCOUNT)) == asked
    assert views.supports(ORIGIN) is (asked == 2)
    assert keys.data["keys"]["count"] == (1 if asked == 2 else 0)


# --- how long a 429 holds -------------------------------------------------------------------------


def _in(seconds):
    return email.utils.format_datetime(datetime.now(UTC) + timedelta(seconds=seconds), usegmt=True)


@pytest.mark.parametrize(
    ("retry_after", "held"),
    [("30", {30}), (45, {44, 45, 46}), (-5, {0}), ("999999", {3600}), (None, {60}), ("soon", {60})],
    ids=["seconds", "an HTTP date", "a past date", "past the cap", "none", "unreadable"],
)
def test_a_429_holds_reads_as_long_as_its_retry_after_says_never_past_an_hour(fake, retry_after, held):
    # A number here is an HTTP date that many seconds from now, made when the test runs.
    NETWORK.hold(ORIGIN, _in(retry_after) if isinstance(retry_after, int) else retry_after)

    assert NETWORK.held_seconds(ORIGIN) in held
