"""Human-only market actions from the command line: a person confirms with the password and a code
read from the terminal, a token never confirms, a token's request becomes a pending action that
`--wait` follows to its documented exit code, and every refusal of the market ends with the exit
code its error code maps to."""

import json
import ssl

import httpx
import pytest

from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.market_service import client as client_module
from epicstaff_plugin.cli.market_service.render import exit_code_for
from fake_market import ADMIN_TOKEN, CODE, DEVELOPER_TOKEN, ORIGIN, PASSWORD, SESSION, clean_user, error, install

APPROVE = ["market", "admin", "releases", "approve", "rel-1", "--market", ORIGIN]
APPROVE_PATH = "/releases/rel-1/approve"
PENDING_ID = "pa-1"
PENDING = {
    "pending_action": {
        "id": PENDING_ID,
        "status": "pending",
        "summary": f"POST {APPROVE_PATH}",
        "expires_at": "2099-01-01T00:00:00Z",
    }
}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    market, terminal, clock = install(monkeypatch)
    market.answer("POST", APPROVE_PATH, httpx.Response(200, json={"state": "published"}))
    return market, terminal, clock


def _as(monkeypatch, secret):
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", secret)


def _action(status, result=None):
    return httpx.Response(200, json={"id": PENDING_ID, "status": status, "result": result})


# --- a person confirms --------------------------------------------------------------------------


def test_a_decision_from_a_cli_session_sends_the_password_and_code_typed_at_the_terminal(fake, monkeypatch, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    terminal.answers = [PASSWORD, f" {CODE} "]

    assert main(APPROVE) == 0

    assert terminal.prompts == ["Password: ", "Code from your authenticator app: "]
    assert json.loads(market.requests[0].read()) == {"confirm": {"password": PASSWORD, "code": CODE}}
    output = capsys.readouterr()
    assert output.out == "state: published\n"
    assert PASSWORD not in output.out + output.err


# With --json alone nothing is asked either, though a terminal is there: an agent never waits.
@pytest.mark.parametrize("how", ["--no-input", "no terminal", "--json"])
def test_a_decision_nobody_can_confirm_is_exit_6_with_the_command_and_sends_nothing(fake, monkeypatch, how, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    terminal.answers = [PASSWORD, CODE]
    options = ["--no-input"] if how == "--no-input" else []
    terminal.present = how != "no terminal"

    assert main([*APPROVE, "--json", *options]) == 6

    envelope = json.loads(capsys.readouterr().out)
    assert envelope["error"]["code"] == "human_confirmation_required"
    assert envelope["error"]["details"]["command"] == "epicstaff-plugin " + " ".join(APPROVE)
    assert market.requests == []
    assert terminal.prompts == []


# The number is the one the reviewer read: never read again at decision time, which would decide a
# build submitted since, unseen.
def test_approving_an_upload_sends_the_submission_as_given_and_reads_nothing(fake, monkeypatch, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    terminal.answers = [PASSWORD, CODE]

    assert main([*APPROVE, "--submission", "3"]) == 0

    assert [request.method for request in market.requests] == ["POST"]
    assert json.loads(market.requests[0].read()) == {"submission": 3, "confirm": {"password": PASSWORD, "code": CODE}}


def test_approving_an_upload_without_its_submission_says_where_to_read_it(fake, monkeypatch, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    terminal.answers = [PASSWORD, CODE]
    market.answer("POST", APPROVE_PATH, error(400, "submission_required", "Name the submission."))

    assert main(APPROVE) == 2

    assert "market admin releases show rel-1" in capsys.readouterr().err


def test_a_route_the_market_confirms_asks_once_and_sends_again(fake, monkeypatch, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    market.answer(
        "POST",
        "/developer/plugin-ids",
        error(403, "confirmation_required", "Confirm it."),
        httpx.Response(201, json={"id": "weather"}),
    )
    terminal.answers = [PASSWORD, ""]

    assert main(["market", "dev", "plugin-ids", "register", "weather", "--market", ORIGIN]) == 0

    assert [json.loads(request.read()) for request in market.requests] == [
        {"id": "weather"},
        {"id": "weather", "confirm": {"password": PASSWORD}},
    ]


@pytest.mark.parametrize(
    "command",
    [
        ["dev", "tokens", "create", "--label", "ci", "--scope", "builds:read"],
        ["account", "pending", "approve", PENDING_ID],
    ],
    ids=["dev tokens create", "account pending approve"],
)
def test_a_token_cannot_do_what_needs_a_personal_sign_in(fake, monkeypatch, command, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, DEVELOPER_TOKEN)
    terminal.answers = [PASSWORD, CODE]

    assert main(["market", *command, "--market", ORIGIN, "--json"]) == 5

    assert json.loads(capsys.readouterr().out)["error"]["code"] == "personal_sign_in_required"
    assert terminal.prompts == []
    assert market.requests == []


# --- a token asks ---------------------------------------------------------------------------------


def test_a_token_never_confirms_and_without_the_request_scope_is_exit_6(fake, monkeypatch, capsys):
    market, terminal, _ = fake
    _as(monkeypatch, ADMIN_TOKEN)
    terminal.answers = [PASSWORD, CODE]
    market.answer("POST", APPROVE_PATH, error(403, "human_decision_required", "A person decides this."))

    assert main([*APPROVE, "--profile", "ci", "--wait", "--json"]) == 6

    assert terminal.prompts == []
    assert market.requests[0].read() == b""
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["error"]["code"] == "human_decision_required"
    assert envelope["error"]["details"]["command"] == "epicstaff-plugin " + " ".join(APPROVE)


def test_a_token_s_request_becomes_a_pending_action_and_exits_0_without_wait(fake, monkeypatch, capsys):
    market, _, clock = fake
    _as(monkeypatch, ADMIN_TOKEN)
    market.answer("POST", APPROVE_PATH, httpx.Response(202, json=PENDING))

    assert main([*APPROVE, "--json"]) == 0

    output = capsys.readouterr()
    assert json.loads(output.out)["data"] == PENDING
    assert json.loads(output.err) == {
        "event": "pending_action_created",
        "id": PENDING_ID,
        "summary": PENDING["pending_action"]["summary"],
        "expires_at": PENDING["pending_action"]["expires_at"],
    }
    assert len(market.requests) == 1
    assert clock.pauses == []


@pytest.mark.parametrize(
    ("answers", "exit_code", "code"),
    [
        ([_action("pending"), _action("approved"), _action("approved", {"status": 200})], 0, None),
        ([_action("rejected")], 1, "pending_action_rejected"),
        ([_action("expired")], 1, "pending_action_expired"),
        ([_action("approved", {"status": 409})], 1, "pending_action_approved"),
        ([_action("pending")], 3, "outcome_unknown"),
        ([error(404, "not_found", "No such action.")], 3, "outcome_unknown"),
    ],
    ids=["approved and done", "rejected", "expired", "approved but failed", "still pending at the timeout", "refused read"],
)
def test_wait_follows_the_pending_action_to_its_exit_code(fake, monkeypatch, answers, exit_code, code, capsys):
    market, _, _ = fake
    _as(monkeypatch, ADMIN_TOKEN)
    market.answer("POST", APPROVE_PATH, httpx.Response(202, json=PENDING))
    market.answer("GET", f"/pending-actions/{PENDING_ID}", *answers)

    assert main([*APPROVE, "--wait", "--wait-timeout", "1", "--json"]) == exit_code

    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is (exit_code == 0)
    if code is not None:
        assert envelope["error"]["code"] == code


@pytest.mark.parametrize(("status", "exit_code"), [("approved", 0), ("failed", 1)])
def test_approving_a_pending_action_asks_for_password_and_code_and_reports_a_failed_run(
    fake, monkeypatch, status, exit_code, capsys
):
    market, terminal, _ = fake
    _as(monkeypatch, SESSION)
    terminal.answers = [PASSWORD, CODE]
    market.answer("POST", f"/pending-actions/{PENDING_ID}/approve", _action(status))

    assert main(["market", "account", "pending", "approve", PENDING_ID, "--market", ORIGIN]) == exit_code

    assert json.loads(market.requests[0].read()) == {"confirm": {"password": PASSWORD, "code": CODE}}


# --- exit codes ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "status", "unreachable", "exit_code"),
    [
        ("unreachable", None, True, 7),
        ("http_502", 502, False, 7),
        ("too_many_requests", 429, False, 7),
        ("human_decision_required", 403, False, 6),
        ("confirmation_required", 403, False, 6),
        ("token_expired", 401, False, 4),
        ("scope_missing", 403, False, 5),
        ("two_factor_required_for_cli_decisions", 403, False, 5),
        ("forbidden", 403, False, 5),
        ("not_found", 404, False, 1),
        ("version_already_published", 409, False, 1),
        ("answer_invalid", None, False, 1),
    ],
)
def test_a_market_error_code_maps_to_its_documented_exit_code(code, status, unreachable, exit_code):
    assert exit_code_for(code, status, unreachable=unreachable) == exit_code


def _handshake_failed_with_reason(request):
    """An https:// request reaching a plain-http server: the TLS error carries the reason."""
    try:
        handshake = ssl.SSLError(1, "handshake failed")
        handshake.reason = "WRONG_VERSION_NUMBER"
        raise handshake
    except ssl.SSLError as error:
        raise httpx.ConnectError("connection failed", request=request) from error


def _handshake_failed_in_message(request):
    """The same, as a transport that only words it: the reason is in the message alone."""
    raise httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1000)", request=request)


@pytest.mark.parametrize(
    ("origin", "hint", "transport"),
    [
        ("https://localhost:8090", "use http://localhost:8090", _handshake_failed_with_reason),
        ("https://market.example.com", "the server does not speak https", _handshake_failed_in_message),
    ],
    ids=["local-reason", "remote-message"],
)
def test_an_https_address_that_answers_plain_http_is_a_usage_error_not_try_later(origin, hint, transport, fake, monkeypatch, capsys):
    _as(monkeypatch, DEVELOPER_TOKEN)
    monkeypatch.setattr(client_module, "_create_transport", lambda: httpx.MockTransport(transport))

    assert main(["market", "whoami", "--market", origin, "--json"]) == 2

    failure = json.loads(capsys.readouterr().out)["error"]
    assert failure["code"] == "market_not_https"
    assert "answers plain http, not https" in failure["message"] and hint in failure["message"]


def test_a_refusal_with_json_is_one_envelope_with_the_market_s_error(fake, monkeypatch, capsys):
    market, _, _ = fake
    _as(monkeypatch, DEVELOPER_TOKEN)
    market.answer("GET", "/whoami", error(429, "too_many_requests", "Slow down.", headers={"Retry-After": "120"}))

    assert main(["market", "whoami", "--market", ORIGIN, "--json"]) == 7

    assert json.loads(capsys.readouterr().out) == {
        "ok": False,
        "error": {"code": "too_many_requests", "message": "Slow down.", "status": 429, "retry_after": "120", "details": None},
        "exit_code": 7,
    }
