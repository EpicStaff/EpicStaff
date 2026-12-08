"""The terminal UI's parts that need no screen: the octopus it draws, the address a person types
into the Market field, a new plugin made from the weather sample, and the file it remembers
things in."""

import json

import pytest

from epicstaff_plugin.tui import octopus
from epicstaff_plugin.tui.session import market_address, new_plugin


def test_the_octopus_blinks_its_left_eye_and_nothing_else():
    opened, closed = octopus.lines(), octopus.lines(left_eye_closed=True)

    assert len(opened) == octopus.HEIGHT and {len(line) for line in opened} == {octopus.WIDTH}
    changed = [(row, column) for row in range(octopus.HEIGHT) for column in range(octopus.WIDTH) if opened[row][column] != closed[row][column]]
    assert changed
    assert all(column < octopus.WIDTH // 2 for _row, column in changed)


@pytest.mark.parametrize(
    ("typed", "origin"),
    [
        ("localhost:8090", "http://localhost:8090"),
        (" 127.0.0.1:8090 ", "http://127.0.0.1:8090"),
        ("market.example.com", "https://market.example.com"),
        ("https://market.example.com/", "https://market.example.com"),
    ],
)
def test_an_address_without_a_scheme_is_plain_http_only_on_this_machine(typed, origin):
    assert market_address(typed) == origin


def test_plain_http_to_another_machine_is_refused():
    with pytest.raises(ValueError, match="https://"):
        market_address("http://192.168.1.5:8090")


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
