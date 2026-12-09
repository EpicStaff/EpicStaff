"""Certificate checks on market connections: on unless this run turns them off (`--insecure` or
`EPICSTAFF_PLUGIN_INSECURE`), and a run that turns them off says so once."""

import json

import httpx
import pytest

from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.market_service import client as client_module
from epicstaff_plugin.cli.market_service import tls
from fake_market import DEVELOPER_TOKEN, ORIGIN, clean_user, install, whoami

WARNING = "warning: TLS certificate checks are off"
WHOAMI = ["market", "whoami", "--market", ORIGIN]


@pytest.fixture
def verified(tmp_path, monkeypatch):
    """The `verify` each market client was built with."""
    clean_user(tmp_path, monkeypatch)
    monkeypatch.delenv("EPICSTAFF_PLUGIN_INSECURE", raising=False)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)
    market, _terminal, _clock = install(monkeypatch)
    market.answer("GET", "/whoami", httpx.Response(200, json=whoami("developer", "developer_token")))
    built = []
    real = httpx.Client

    def client(*arguments, **options):
        built.append(options.get("verify", True))
        return real(*arguments, **options)

    monkeypatch.setattr(client_module.httpx, "Client", client)
    return built


@pytest.mark.parametrize(
    ("options", "environment", "verify"),
    [
        ([], None, True),
        (["--insecure"], None, False),
        ([], "1", False),
        ([], "yes", False),
        ([], "0", True),
    ],
    ids=["by default", "--insecure", "variable 1", "variable yes", "variable 0"],
)
def test_certificates_are_checked_unless_this_run_turns_the_checks_off(verified, monkeypatch, options, environment, verify):
    if environment is not None:
        monkeypatch.setenv("EPICSTAFF_PLUGIN_INSECURE", environment)

    assert main([*WHOAMI, *options]) == 0

    assert verified == [verify]


def test_a_run_without_checks_warns_once_on_standard_error(verified, capsys):
    assert main([*WHOAMI, "--insecure"]) == 0

    err = capsys.readouterr().err
    assert err.count(WARNING) == 1
    assert ORIGIN in err


def test_with_json_the_warning_is_a_note_and_the_result_stays_clean(verified, capsys):
    assert main([*WHOAMI, "--insecure", "--json"]) == 0

    output = capsys.readouterr()
    assert json.loads(output.out)["ok"] is True
    events = [json.loads(line) for line in output.err.splitlines() if line.startswith("{")]
    notes = [event for event in events if event.get("event") == "note" and event["message"].startswith(WARNING)]
    assert len(notes) == 1


# A run may open more than one client (a sign-in, then the command): the warning is said once.
def test_the_warning_is_said_once_per_run_however_many_clients_it_opens(monkeypatch):
    monkeypatch.delenv("EPICSTAFF_PLUGIN_INSECURE", raising=False)
    said = []

    with tls.run(asked=True, say=said.append):
        assert tls.verify(ORIGIN) is False
        assert tls.verify(ORIGIN) is False

    assert said == [tls.warning(ORIGIN)]
