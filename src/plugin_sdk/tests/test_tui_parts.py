"""The terminal UI's parts that need no screen: the profile a sign-in is kept under, a new plugin
made from the weather sample, and the file it remembers things in."""

import json

import pytest

from epicstaff_plugin.tui.session import Account, Session, new_plugin, profile_name_for
from epicstaff_plugin.tui.state import StateFile


def _kept(*accounts):
    return [{"profile": profile, "email": email} for profile, email in accounts]


@pytest.mark.parametrize(
    ("email", "kept", "profile"),
    [
        ("dev@example.com", [], "dev"),
        ("Admin.Ops@example.com", [], "admin-ops"),
        ("dev@example.com", _kept(("dev", "dev@other.example")), "dev-2"),
        ("dev@example.com", _kept(("dev", "a@x.example"), ("dev-2", "b@x.example")), "dev-3"),
        ("DEV@example.com", _kept(("default", "dev@example.com"), ("dev", "a@x.example")), "default"),
        ("...@example.com", [], "account"),
        ("a" * 40 + "@example.com", _kept(("a" * 32, "x@x.example")), "a" * 30 + "-2"),
    ],
    ids=["local-part", "slugged", "taken", "taken-twice", "same-account-keeps-its-name", "nothing-left", "long"],
)
def test_a_sign_in_is_kept_under_the_account_s_own_profile_name(email, kept, profile):
    assert profile_name_for(email, kept) == profile


@pytest.mark.parametrize(
    ("typed", "run"),
    [
        (["market", "whoami"], ["market", "whoami", "--market", "https://m.example", "--profile", "ops"]),
        (["market", "whoami", "--profile", "dev"], ["market", "whoami", "--profile", "dev", "--market", "https://m.example"]),
        (["market", "whoami", "--market", "https://other.example"], ["market", "whoami", "--market", "https://other.example"]),
        (["validate", "."], ["validate", "."]),
    ],
    ids=["signed-in-account", "profile-named", "market-named", "not-a-market-command"],
)
def test_a_command_runs_as_the_signed_in_account_unless_it_names_its_own(tmp_path, typed, run):
    session = Session(tmp_path, StateFile(tmp_path / "state.json"))
    session.account = Account("https://m.example", "ops", "ops@m.example", "admin")

    assert session.with_market(typed) == run


def test_a_new_plugin_is_the_sample_with_its_own_id_and_a_first_version(plugin_source, tmp_path):
    sample, _spa = plugin_source
    (sample / "node_modules").mkdir()

    folder = new_plugin(sample, tmp_path / "notes", "notes")

    manifest = json.loads((tmp_path / "notes" / "manifest.json").read_text())
    assert (manifest["id"], manifest["version"]) == ("notes", "0.1.0")
    assert (folder.plugin_id, folder.version) == ("notes", "0.1.0")
    assert not (tmp_path / "notes" / "node_modules").exists()
    with pytest.raises(ValueError, match="exists"):
        new_plugin(sample, tmp_path / "notes", "notes")


def test_the_state_file_keeps_only_what_it_lists_never_a_secret_and_only_for_its_owner(tmp_path):
    from epicstaff_plugin.tui.state import StateFile

    path = tmp_path / "tui.json"
    state = StateFile(path)
    state.remember("/work/weather", {"profile": "esm_dt_" + "D" * 43, "key": "/keys/signing.key", "password": "hunter2"})
    state.remember_market("https://market.example.com", "esm_dt_" + "D" * 43)

    assert state.values("/work/weather") == {"key": "/keys/signing.key"}
    assert state.markets() == [{"url": "https://market.example.com"}]
    assert "hunter2" not in path.read_text() and "esm_dt_" not in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
