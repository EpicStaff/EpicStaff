"""The terminal UI's parts that need no screen: a new plugin made from the weather sample, and
the file it remembers things in."""

import json

import pytest

from epicstaff_plugin.tui.session import new_plugin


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
