"""`epicstaff-plugin market login|logout|whoami` against a fake market: which addresses are a
market, where a credential is kept and who may read it, which credential is sent where, and that
no secret is ever printed or logged."""

import io
import json
import logging
import os
import stat

import httpx
import pytest

from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.market_service.profiles import Secret, market_origin, read_profiles
from fake_market import (
    ACCOUNT,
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

SIGN_IN = {
    "token": SESSION,
    "session": {"label": "laptop", "expires_at": "2099-01-01T00:00:00Z"},
    "account": ACCOUNT,
    "role": "developer",
}


@pytest.fixture
def credentials_file(tmp_path, monkeypatch):
    return clean_user(tmp_path, monkeypatch)


@pytest.fixture
def fake(credentials_file, monkeypatch):
    market, terminal, _ = install(monkeypatch)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    market.answer("DELETE", "/session", httpx.Response(204))
    return market, terminal


def _keep_token(monkeypatch, text=DEVELOPER_TOKEN, *options, market=ORIGIN):
    monkeypatch.setattr("sys.stdin", io.StringIO(text + "\n"))
    return main(["market", "login", "--market", market, "--token-stdin", *options])


@pytest.fixture
def kept_token(fake, monkeypatch, capsys):
    assert _keep_token(monkeypatch) == 0
    capsys.readouterr()
    fake[0].requests.clear()


def _whoami(*options, market=ORIGIN):
    return main(["market", "whoami", "--market", market, *options])


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def _authorizations(market):
    return [request.headers.get("authorization") for request in market.requests]


# --- which addresses are a market ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://market.example.com/", "https://market.example.com"),
        ("HTTPS://Market.Example.COM:443/", "https://market.example.com"),
        ("https://market.example.com:8443", "https://market.example.com:8443"),
        ("http://localhost:8090", "http://localhost:8090"),
        ("http://127.0.0.1:80/", "http://127.0.0.1"),
        ("http://[::1]:8090", "http://[::1]:8090"),
        ("localhost:8090", "http://localhost:8090"),
        ("market.example.com", "https://market.example.com"),
        (" 127.0.0.1:8090 ", "http://127.0.0.1:8090"),
    ],
)
def test_a_market_address_is_normalised_to_its_origin(url, origin):
    assert market_origin(url) == origin


@pytest.mark.parametrize(
    "url",
    [
        "http://market.example.com",
        "http://192.168.1.5",
        "http://host.docker.internal:8090",
        "http://printer.local",
        "http://127.0.0.2",
        "ftp://market.example.com",
        "https://market.example.com/api",
        "https://market.example.com/?x=1",
        "https://alice:secret@market.example.com",
        "https://market.example.com:99999",
        "https://mårket.example.com",
        "https:// market.example.com",
    ],
)
def test_an_address_that_is_not_a_market_origin_is_refused(url):
    with pytest.raises(ValueError):
        market_origin(url)


@pytest.mark.parametrize(
    ("market", "environment"),
    [("http://192.168.1.5:8090", None), (None, "http://host.docker.internal:8090")],
    ids=["option", "environment"],
)
def test_http_to_another_machine_is_exit_2_before_anything_is_sent(fake, monkeypatch, market, environment, capsys):
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)
    if environment:
        monkeypatch.setenv("EPICSTAFF_MARKET_URL", environment)
    arguments = ["market", "whoami", *(["--market", market] if market else [])]

    assert main(arguments) == 2

    assert "plain http:// is refused for a market on another machine" in capsys.readouterr().err
    assert fake[0].requests == []


def test_a_market_on_this_machine_is_reached_over_http_without_a_flag(fake, monkeypatch, capsys):
    assert _keep_token(monkeypatch, DEVELOPER_TOKEN, market="localhost:8080") == 0

    assert _whoami(market="http://localhost:8080") == 0

    assert [str(request.url) for request in fake[0].requests] == ["http://localhost:8080/api/cli/whoami"] * 2


# --- signing in and where the credential is kept -----------------------------------------------


def test_login_signs_in_with_password_and_code_and_keeps_the_session_privately(
    fake, credentials_file, capsys
):
    market, terminal = fake
    market.answer(
        "POST",
        "/session",
        httpx.Response(200, json={"two_factor_required": True, "challenge": "ch-1", "expires_at": "x"}),
    )
    market.answer("POST", "/session/two-factor", httpx.Response(201, json=SIGN_IN))
    terminal.answers = [PASSWORD, CODE]

    assert main(["market", "login", "--market", ORIGIN, "--email", ACCOUNT["email"], "--label", "laptop"]) == 0

    assert terminal.prompts == ["Password: ", "Code from your authenticator app: "]
    assert [json.loads(request.read()) for request in market.requests] == [
        {"email": ACCOUNT["email"], "password": PASSWORD, "label": "laptop"},
        {"challenge": "ch-1", "code": CODE},
    ]
    output = capsys.readouterr()
    assert "kind: cli_session" in output.out
    assert SESSION not in output.out + output.err
    assert PASSWORD not in output.out + output.err
    profile = json.loads(credentials_file.read_text())["markets"][ORIGIN]["profiles"]["default"]
    assert (profile["kind"], profile["secret"]) == ("cli_session", SESSION)
    assert _mode(credentials_file) == 0o600
    assert _mode(credentials_file.parent) == 0o700
    assert [path.name for path in credentials_file.parent.iterdir()] == [credentials_file.name]


def test_a_sign_in_the_market_refuses_keeps_nothing(fake, credentials_file, capsys):
    market, terminal = fake
    market.answer("POST", "/session", error(401, "invalid_credentials", "Wrong e-mail or password."))
    terminal.answers = [PASSWORD]

    assert main(["market", "login", "--market", ORIGIN, "--email", ACCOUNT["email"]]) == 4

    assert "invalid_credentials" in capsys.readouterr().err
    assert not credentials_file.exists()


def test_login_without_a_terminal_is_exit_6_and_sends_nothing(fake, credentials_file, capsys):
    market, terminal = fake
    terminal.present = False

    assert main(["market", "login", "--market", ORIGIN, "--email", ACCOUNT["email"]]) == 6

    assert market.requests == []
    assert not credentials_file.exists()


@pytest.mark.parametrize("text", ["", "esm_rt_" + "Q" * 43, "Bearer " + DEVELOPER_TOKEN, DEVELOPER_TOKEN + "!"])
def test_text_that_is_not_a_market_credential_is_exit_2_never_sent_nor_shown(
    fake, monkeypatch, credentials_file, text, capsys
):
    assert _keep_token(monkeypatch, text) == 2

    output = capsys.readouterr()
    assert "this is not a market credential" in output.err
    assert not text or text not in output.out + output.err
    assert fake[0].requests == []
    assert not credentials_file.exists()


def test_a_token_the_market_refuses_is_not_kept(fake, monkeypatch, credentials_file, capsys):
    fake[0].answer("GET", "/whoami", error(401, "token_revoked", "The token was revoked."))

    assert _keep_token(monkeypatch) == 4

    assert not credentials_file.exists()


def test_logout_ends_the_cli_session_on_the_market_and_forgets_it(fake, credentials_file, monkeypatch, capsys):
    market, _ = fake
    # A session kept for the market, then the developer token as a second profile.
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "cli_session")))
    monkeypatch.setattr("sys.stdin", io.StringIO(SESSION + "\n"))
    assert main(["market", "login", "--market", ORIGIN, "--token-stdin"]) == 0
    market.requests.clear()

    assert main(["market", "logout", "--market", ORIGIN]) == 0

    assert [(request.method, request.url.path) for request in market.requests] == [("DELETE", "/api/cli/session")]
    assert _authorizations(market) == [f"Bearer {SESSION}"]
    assert not credentials_file.exists()


def test_logout_ends_the_kept_session_even_when_the_environment_holds_a_credential(
    fake, credentials_file, monkeypatch, capsys
):
    market, _ = fake
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "cli_session")))
    monkeypatch.setattr("sys.stdin", io.StringIO(SESSION + "\n"))
    assert main(["market", "login", "--market", ORIGIN, "--token-stdin"]) == 0
    market.requests.clear()
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)

    assert main(["market", "logout", "--market", ORIGIN]) == 0

    assert [(request.method, request.url.path) for request in market.requests] == [("DELETE", "/api/cli/session")]
    assert _authorizations(market) == [f"Bearer {SESSION}"]
    assert not credentials_file.exists()
    assert "EPICSTAFF_MARKET_TOKEN is set, and is still used" in capsys.readouterr().err


# --- which credential is sent where ------------------------------------------------------------


@pytest.mark.parametrize("market", ["https://market.example.com:8443", "https://other.example.com"])
def test_a_kept_credential_is_never_sent_to_another_origin(fake, kept_token, market, capsys):
    assert _whoami(market=market) == 4

    assert f"nothing is kept for {market}" in capsys.readouterr().err
    assert fake[0].requests == []


def test_an_http_market_kept_as_the_default_is_used_without_naming_it(fake, monkeypatch, capsys):
    assert _keep_token(monkeypatch, DEVELOPER_TOKEN, "--default", market="http://localhost:8090") == 0

    assert main(["market", "whoami"]) == 0

    assert str(fake[0].requests[-1].url) == "http://localhost:8090/api/cli/whoami"


def test_a_kept_credential_is_found_under_the_normalised_origin(fake, kept_token, capsys):
    assert _whoami(market="HTTPS://Market.Example.com:443/") == 0

    assert _authorizations(fake[0]) == [f"Bearer {DEVELOPER_TOKEN}"]


def test_the_environment_credential_wins_and_is_never_written(fake, kept_token, monkeypatch, credentials_file, capsys):
    before = credentials_file.read_bytes()
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", SESSION)

    assert _whoami() == 0

    assert _authorizations(fake[0]) == [f"Bearer {SESSION}"]
    assert credentials_file.read_bytes() == before


def test_an_environment_variable_that_holds_no_credential_is_exit_2_and_not_shown(fake, monkeypatch, capsys):
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", "hunter2-secret")

    assert _whoami() == 2

    error_text = capsys.readouterr().err
    assert "EPICSTAFF_MARKET_TOKEN: this is not a market credential" in error_text
    assert "hunter2-secret" not in error_text
    assert fake[0].requests == []


# --- a credentials file nobody else may use ------------------------------------------------------


@pytest.mark.parametrize("mode", [0o640, 0o602])
def test_a_credentials_file_open_to_other_users_is_refused(fake, kept_token, credentials_file, mode, capsys):
    os.chmod(credentials_file, mode)

    assert _whoami() == 2

    error_text = capsys.readouterr().err
    assert f"is open to other users (mode {mode:04o})" in error_text
    assert DEVELOPER_TOKEN not in error_text
    assert fake[0].requests == []


def test_a_credentials_file_replaced_by_a_symbolic_link_is_refused(fake, kept_token, credentials_file, tmp_path, capsys):
    target = tmp_path / "elsewhere.json"
    target.write_bytes(credentials_file.read_bytes())
    os.chmod(target, 0o600)
    credentials_file.unlink()
    credentials_file.symlink_to(target)

    assert _whoami() == 2

    assert "cannot read" in capsys.readouterr().err
    assert fake[0].requests == []


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"version": 3, "markets": {}}),
        json.dumps({"version": 2, "markets": {ORIGIN: {"profiles": {"default": {"kind": "developer_token"}}}}}),
    ],
    ids=["not json", "not an object", "unknown version", "profile without its fields"],
)
def test_a_credentials_file_this_tool_did_not_write_is_refused(fake, credentials_file, content, capsys):
    credentials_file.parent.mkdir(parents=True)
    credentials_file.write_text(content)
    os.chmod(credentials_file, 0o600)

    assert _whoami() == 2

    assert "is not a credentials file of this tool" in capsys.readouterr().err
    assert fake[0].requests == []


def test_a_kept_profile_that_holds_no_credential_is_exit_2_and_not_shown(fake, credentials_file, capsys):
    credentials_file.parent.mkdir(parents=True)
    entry = {"kind": "developer_token", "secret": "not-a-token", "saved_at": "2026-01-01T00:00:00Z"}
    credentials_file.write_text(
        json.dumps({"version": 2, "default_market": ORIGIN, "markets": {ORIGIN: {"default_profile": "default", "profiles": {"default": entry}}}})
    )
    os.chmod(credentials_file, 0o600)

    assert _whoami() == 2

    error_text = capsys.readouterr().err
    assert "the profile default: this is not a market credential" in error_text
    assert "not-a-token" not in error_text


def test_a_file_from_an_earlier_version_asks_to_sign_in_again(fake, credentials_file, capsys):
    credentials_file.parent.mkdir(parents=True)
    credentials_file.write_text(json.dumps({ORIGIN: {"token": DEVELOPER_TOKEN}}))
    os.chmod(credentials_file, 0o600)

    assert _whoami() == 4

    assert "log in again" in capsys.readouterr().err
    assert fake[0].requests == []


def _with_an_expired_session(credentials_file, expires_at="2020-01-01T00:00:00Z"):
    credentials_file.parent.mkdir(parents=True)
    expired = {"kind": "cli_session", "secret": SESSION, "expires_at": expires_at, "saved_at": "2020-01-01T00:00:00Z"}
    token = {"kind": "developer_token", "secret": DEVELOPER_TOKEN, "saved_at": "2020-01-01T00:00:00Z"}
    credentials_file.write_text(
        json.dumps(
            {
                "version": 2,
                "default_market": ORIGIN,
                "markets": {ORIGIN: {"default_profile": "admin", "profiles": {"admin": expired, "dev": token}}},
            }
        )
    )
    os.chmod(credentials_file, 0o600)


def test_an_expired_cli_session_is_dropped_from_the_file_and_not_sent(fake, credentials_file, capsys):
    _with_an_expired_session(credentials_file)

    assert _whoami("--profile", "admin") == 4

    assert fake[0].requests == []
    kept = json.loads(credentials_file.read_text())["markets"][ORIGIN]
    assert (kept["default_profile"], sorted(kept["profiles"])) == ("dev", ["dev"])


@pytest.mark.parametrize("expires_at", ["2020-01-01T00:00:00Z", "2020-01-01T00:00:00"], ids=["utc", "no-timezone-is-utc"])
def test_reading_the_kept_sign_ins_lists_an_expired_session_and_never_writes_the_file(fake, credentials_file, expires_at):
    _with_an_expired_session(credentials_file, expires_at)
    before = credentials_file.read_bytes()

    listed = {profile["name"]: profile["expired"] for profile in read_profiles()["markets"][0]["profiles"]}

    assert listed == {"admin": True, "dev": False}
    assert credentials_file.read_bytes() == before


# --- no secret is printed or logged ---------------------------------------------------------------


def test_no_secret_is_in_any_output_or_log_record(fake, monkeypatch, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    fake[0].answer("GET", "/whoami", error(403, "scope_missing", "Needs a scope.", details={"scope": "builds:read"}))

    assert _keep_token(monkeypatch, DEVELOPER_TOKEN, "--json") == 5
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", SESSION)
    assert _whoami("--json") == 5

    output = capsys.readouterr()
    assert DEVELOPER_TOKEN not in output.out + output.err + caplog.text
    assert SESSION not in output.out + output.err + caplog.text
    assert caplog.records, "httpx logs each request"


def test_a_credential_logged_by_the_http_libraries_is_masked(fake, kept_token, caplog, capsys):
    assert _whoami() == 0
    caplog.set_level(logging.DEBUG)

    logging.getLogger("httpx").debug("headers: %s", {"authorization": f"Bearer {DEVELOPER_TOKEN}"})
    logging.getLogger("httpcore.http11").debug("send_request_headers.started %s", SESSION)

    assert DEVELOPER_TOKEN not in caplog.text and SESSION not in caplog.text
    assert caplog.text.count("esm_<redacted>") == 2


def test_a_secret_object_never_shows_its_value():
    secret = Secret(SESSION)

    assert SESSION not in repr(secret) + str(secret) + f"{secret}" + repr([secret])
    assert secret.reveal() == SESSION


# --- the JSON document -----------------------------------------------------------------------------


def test_a_refusal_is_the_same_document_with_json_or_the_output_variable(fake, monkeypatch, capsys):
    refusal = error(403, "scope_missing", "Needs a scope.", details={"scope": "builds:read"})
    fake[0].answer("GET", "/whoami", refusal, refusal)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)

    assert _whoami("--json") == 5
    with_option = capsys.readouterr().out
    monkeypatch.setenv("EPICSTAFF_PLUGIN_OUTPUT", "json")
    assert _whoami() == 5
    with_variable = capsys.readouterr().out

    assert with_option == with_variable
    assert json.loads(with_option) == {
        "ok": False,
        "error": {
            "code": "scope_missing",
            "message": "Needs a scope.",
            "status": 403,
            "retry_after": None,
            "details": {"scope": "builds:read"},
        },
        "exit_code": 5,
    }
