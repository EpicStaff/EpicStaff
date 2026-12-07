"""Progress events with `--json`: standard output stays exactly one document, and standard error
carries one JSON object per line, each a known event with its declared fields."""

import json

from epicstaff_plugin.cli.events import KINDS
from epicstaff_plugin.cli.main import main
from package_helpers import assert_declared_data


def _events(error_text: str) -> list[dict]:
    events = []
    for line in error_text.splitlines():
        event = json.loads(line)
        assert set(event) - {"event"} <= set(KINDS[event["event"]].fields), event
        events.append(event)
    return events


def test_pack_json_reports_its_phases_as_events_beside_one_document(plugin_source, tmp_path, capsys):
    source, spa = plugin_source

    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(tmp_path / "w.esplugin"), "--json"]) == 0

    captured = capsys.readouterr()
    assert_declared_data("pack", json.loads(captured.out)["data"])
    events = _events(captured.err)
    assert [(event["event"], event["phase"]) for event in events if event["event"].startswith("phase_")] == [
        ("phase_started", "check_source"),
        ("phase_finished", "check_source"),
        ("phase_started", "write_package"),
        ("phase_finished", "write_package"),
        ("phase_started", "read_back"),
        ("phase_finished", "read_back"),
    ]


def test_without_json_there_are_no_event_lines(plugin_source, tmp_path, capsys):
    source, spa = plugin_source

    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(tmp_path / "w.esplugin")]) == 0

    assert '{"event"' not in capsys.readouterr().err
