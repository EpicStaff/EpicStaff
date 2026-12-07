"""`--json` and `EPICSTAFF_PLUGIN_OUTPUT=json`: a command prints exactly one JSON document on
standard output, its result or its failure with a stable code, and the exit code it has without.

The commands' own families pin their `data` beside their other tests (keygen, sign and verify,
pack, the market folder, dev, the market service).
"""

import json
import re

import pytest

from conftest import REPO_ROOT
from epicstaff_plugin.cli import validate as validate_command
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.output import ERROR_CODES
from epicstaff_plugin.testing import service_account_key
from package_helpers import assert_declared_data

OUTPUT_VARIABLE = "EPICSTAFF_PLUGIN_OUTPUT"


@pytest.mark.parametrize("asked_by", ["option", "environment"])
def test_validate_prints_its_summary_and_warnings_as_one_document(plugin_source, monkeypatch, capsys, asked_by):
    source, _ = plugin_source
    options = ["--json"] if asked_by == "option" else []
    if asked_by == "environment":
        monkeypatch.setenv(OUTPUT_VARIABLE, "json")

    assert main(["validate", str(source), *options]) == 0

    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert document["ok"] is True
    assert (document["data"]["kind"], document["data"]["id"]) == ("source", "weather")
    assert_declared_data("validate", document["data"])
    assert [warning["code"] for warning in document["data"]["warnings"]] == ["spa_not_checked"]
    assert captured.err == ""


def test_a_source_that_breaks_a_rule_is_package_invalid_with_each_problem_and_its_code(plugin_source, capsys):
    source, spa = plugin_source
    key = service_account_key()
    (spa / "assets" / "settings.js").write_text(f"const key = '{key}';\n")

    assert main(["validate", str(source), "--spa-dir", str(spa), "--json"]) == 1

    out = capsys.readouterr().out
    document = json.loads(out)
    assert (document["ok"], document["exit_code"], document["error"]["code"]) == (False, 1, "package_invalid")
    problems = document["error"]["details"]["problems"]
    assert {"loc": "package.spa/assets/settings.js", "code": "secret_found"}.items() <= problems[0].items()
    assert key not in out


@pytest.mark.parametrize(
    ("command_line", "environment"),
    [(["validate", "--json"], None), (["pack", "somewhere"], "json")],
    ids=["option", "environment"],
)
def test_a_command_line_the_parser_refuses_is_the_usage_document(monkeypatch, capsys, command_line, environment):
    if environment:
        monkeypatch.setenv(OUTPUT_VARIABLE, environment)

    with pytest.raises(SystemExit) as exited:
        main(command_line)

    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert exited.value.code == document["exit_code"] == 2
    assert document["error"]["code"] == "usage"
    assert document["error"]["details"]["usage"].startswith(f"usage: epicstaff-plugin {command_line[0]}")
    assert captured.err == ""


@pytest.mark.parametrize(
    ("command_line", "environment", "message"),
    [
        (["validate"], "text", "the following arguments are required: target"),
        # After `--` every word is a value, `--json` included.
        (["validate", "here", "--", "--json"], None, "unrecognized arguments: --json"),
    ],
    ids=["another value of the variable", "--json after --"],
)
def test_without_json_asked_for_a_refused_command_line_is_argparse_text(monkeypatch, capsys, command_line, environment, message):
    if environment:
        monkeypatch.setenv(OUTPUT_VARIABLE, environment)

    with pytest.raises(SystemExit) as exited:
        main(command_line)

    captured = capsys.readouterr()
    assert exited.value.code == 2
    assert captured.out == ""
    assert message in captured.err


def test_an_output_that_cannot_be_written_is_the_usage_document(plugin_source, tmp_path, capsys):
    source, spa = plugin_source
    output = tmp_path / "missing" / "weather.esplugin"

    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(output), "--json"]) == 2

    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "usage"
    assert str(output) in error["message"]


@pytest.mark.parametrize(
    ("raised", "code", "exit_code", "message"),
    [
        (RuntimeError("the disk caught fire"), "internal_error", 1, "RuntimeError: the disk caught fire"),
        (KeyboardInterrupt(), "interrupted", 3, "stopped"),
    ],
    ids=["unexpected exception", "ctrl-c"],
)
def test_an_unexpected_end_is_still_the_one_document(plugin_source, monkeypatch, capsys, raised, code, exit_code, message):
    source, _ = plugin_source

    def collect_source(*arguments):
        raise raised

    monkeypatch.setattr(validate_command, "collect_source", collect_source)

    assert main(["validate", str(source), "--json"]) == exit_code

    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert (document["error"]["code"], document["error"]["message"], document["exit_code"]) == (code, message, exit_code)


def test_the_reference_lists_every_error_code_with_its_exit_code():
    text = (REPO_ROOT / "docs" / "plugins" / "reference" / "cli.md").read_text(encoding="utf-8")
    documented = dict(re.findall(r"^\| `([a-z_]+)` \| `(\d)` \|", text, re.MULTILINE))

    assert documented == {error_code.name: str(error_code.exit_code) for error_code in ERROR_CODES}
