"""`market dev versions` and `market dev plugins remove` against a fake market: a version change
names the version's revision (read first when not given), an older market without versions is
refused before anything is sent, creating a version that exists names the command that chooses its
build instead, and removing a plugin needs its id typed again and the password and code."""

import json

import httpx
import pytest

from epicstaff_plugin.cli.main import main
from fake_market import CODE, ORIGIN, PASSWORD, SESSION, clean_user, error, install

PLUGIN_PATH = "/developer/plugins/weather"
SUBMIT_PATH = f"{PLUGIN_PATH}/versions/2.1.0/submit"
REMOVAL_PATH = f"{PLUGIN_PATH}/removal"
RELEASE_ID = "rel-1"


def _version(**fields):
    return {"id": "ver-1", "name": "2.1.0", "state": "draft", "revision": 4, **fields}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", SESSION)
    market, terminal, _clock = install(monkeypatch)
    return market, terminal


def _posted(market, path):
    return [json.loads(request.content) for request in market.requests if request.method == "POST" and request.url.path == f"/api/cli{path}"]


# --- versions ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "sent", "reads"),
    [([], 4, 1), (["--revision", "9"], 9, 0)],
    ids=["read from the market", "as given"],
)
def test_versions_submit_posts_the_version_s_revision_to_the_version_path(fake, given, sent, reads, capsys):
    market, _ = fake
    market.answer("GET", PLUGIN_PATH, httpx.Response(200, json={"id": "weather", "versions": [_version(name="2.0.0", revision=1), _version()]}))
    market.answer("POST", SUBMIT_PATH, httpx.Response(200, json=_version(state="in_review", revision=5)))

    assert main(["market", "dev", "versions", "submit", "weather", "2.1.0", "--market", ORIGIN, *given]) == 0

    assert _posted(market, SUBMIT_PATH) == [{"revision": sent}]
    assert sum(request.method == "GET" for request in market.requests) == reads


def test_a_market_without_versions_is_refused_and_nothing_is_sent(fake, capsys):
    market, _ = fake
    market.answer("GET", PLUGIN_PATH, httpx.Response(200, json={"id": "weather", "builds": []}))

    assert main(["market", "dev", "versions", "submit", "weather", "2.1.0", "--market", ORIGIN, "--json"]) == 1

    assert json.loads(capsys.readouterr().out)["error"]["code"] == "versions_unsupported"
    assert [request.method for request in market.requests] == ["GET"]


# --- plugins remove ---------------------------------------------------------------------------


def test_removing_a_plugin_refuses_an_id_typed_otherwise_before_asking_or_sending_anything(fake, capsys):
    market, terminal = fake
    terminal.answers = ["weathr", PASSWORD, CODE]

    assert main(["market", "dev", "plugins", "remove", "weather", "--market", ORIGIN]) == 1

    assert "plugin_id_mismatch" in capsys.readouterr().err
    assert market.requests == []
    assert terminal.prompts == ["Type the plugin id (weather) to remove it: "]


def test_removing_a_plugin_sends_its_id_with_the_password_and_code(fake, capsys):
    market, terminal = fake
    terminal.answers = ["weather", PASSWORD, CODE]
    market.answer("POST", REMOVAL_PATH, httpx.Response(200, json={"id": "weather", "removed_at": "2099-01-01T00:00:00Z"}))

    assert main(["market", "dev", "plugins", "remove", "weather", "--market", ORIGIN]) == 0

    assert _posted(market, REMOVAL_PATH) == [{"plugin_id": "weather", "confirm": {"password": PASSWORD, "code": CODE}}]
    assert PASSWORD not in capsys.readouterr().out


def test_a_plugin_with_a_version_in_review_is_not_removed_and_the_refusal_says_what_to_do(fake, capsys):
    market, terminal = fake
    terminal.answers = ["weather", PASSWORD, CODE]
    market.answer("POST", REMOVAL_PATH, error(409, "version_in_review", "A version is in review."))

    assert main(["market", "dev", "plugins", "remove", "weather", "--market", ORIGIN]) == 1

    refusal = capsys.readouterr().err
    assert "version_in_review" in refusal and "versions withdraw" in refusal


# --- versions create -------------------------------------------------------------------------


def test_creating_a_version_that_exists_with_a_build_names_the_command_that_chooses_it(fake, capsys):
    market, _ = fake
    market.answer("POST", f"{PLUGIN_PATH}/versions", error(409, "version_exists", "The version exists."))

    assert main(["market", "dev", "versions", "create", "weather", "2.1.0", "--build", RELEASE_ID, "--market", ORIGIN]) == 1

    refusal = capsys.readouterr().err
    assert "version_exists" in refusal
    assert f"it exists already: `market dev versions set weather 2.1.0 --build {RELEASE_ID}`" in refusal
