"""Asking for a value left out: never where nobody can answer (`--no-input`, `--json`, the output
variable, `CI`, a standard input that is not a terminal), in declaration order at a terminal,
again after an answer that does not fit, stopped by Ctrl-C or Ctrl-D as `interrupted` (exit 3),
and a secret read from the terminal without being echoed."""

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import WEATHER_SAMPLE
import epicstaff_plugin
from epicstaff_plugin.cli import prompts
from epicstaff_plugin.cli.main import main


class TypedAnswers(io.StringIO):
    """Standard input as a terminal a person types the given lines into; counts the reads."""

    def __init__(self, text: str = "", *, terminal: bool = True):
        super().__init__(text)
        self.terminal = terminal
        self.reads = 0

    def isatty(self) -> bool:
        return self.terminal

    def readline(self, *arguments) -> str:
        self.reads += 1
        return super().readline(*arguments)


@pytest.fixture
def person(monkeypatch, tmp_path):
    """A person at a terminal in an empty folder, with no CI and no JSON output variable."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("EPICSTAFF_PLUGIN_OUTPUT", raising=False)
    monkeypatch.chdir(tmp_path)

    def typing(text: str = "", *, terminal: bool = True) -> TypedAnswers:
        answers = TypedAnswers(text, terminal=terminal)
        monkeypatch.setattr(sys, "stdin", answers)
        return answers

    return typing


def _secret_key(tmp_path, capsys):
    prefix = tmp_path / "keys" / "market"
    prefix.parent.mkdir()
    assert main(["keygen", "--out", str(prefix), "--no-input"]) == 0
    capsys.readouterr()
    return prefix.with_suffix(".key")


@pytest.mark.parametrize(
    ("options", "environment", "terminal"),
    [
        (["--no-input"], {}, True),
        (["--json"], {}, True),
        ([], {"EPICSTAFF_PLUGIN_OUTPUT": "json"}, True),
        ([], {"CI": "true"}, True),
        ([], {}, False),
    ],
    ids=["--no-input", "--json", "output variable", "CI", "standard input not a terminal"],
)
def test_nothing_is_asked_where_nobody_can_answer(person, monkeypatch, options, environment, terminal, capsys):
    answers = person("weather\n", terminal=terminal)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as exited:
        main(["validate", *options])

    assert exited.value.code == 2
    assert answers.reads == 0
    captured = capsys.readouterr()
    assert "Package path" not in captured.err
    if "--json" in options or environment.get("EPICSTAFF_PLUGIN_OUTPUT"):
        assert json.loads(captured.out)["error"]["code"] == "usage"


@pytest.mark.parametrize("abbreviation", ["--no-in", "--js"])
def test_an_abbreviated_option_is_refused_and_nothing_is_asked(person, abbreviation, capsys):
    answers = person("weather\n")

    with pytest.raises(SystemExit) as exited:
        main(["validate", abbreviation])

    assert exited.value.code == 2
    assert answers.reads == 0
    assert f"unrecognized arguments: {abbreviation}" in capsys.readouterr().err


def test_an_empty_ci_variable_still_asks(person, monkeypatch, capsys):
    monkeypatch.setenv("CI", " ")
    person(f"{WEATHER_SAMPLE}\n")

    assert main(["validate"]) == 0

    assert "Package path (folder or .esplugin): " in capsys.readouterr().err


def test_values_left_out_are_asked_in_declaration_order_and_a_bad_path_again(person, tmp_path, capsys):
    key = _secret_key(tmp_path, capsys)
    answers = person(f"acme-market\n{tmp_path / 'missing.key'}\n{key}\nAcme plugins\n")

    assert main(["market", "init"]) == 0

    captured = capsys.readouterr()
    assert (
        "Market folder (made if missing): "
        "Secret key file: "
        f"  no file {tmp_path / 'missing.key'}\n"
        "Secret key file: "
        "Market name (shown in EpicStaff): "
    ) in captured.err
    assert "Market folder" not in captured.out
    assert answers.reads == 4
    assert json.loads((tmp_path / "acme-market" / "market.json").read_text())["name"] == "Acme plugins"


def test_a_value_on_the_command_line_is_not_asked_for(person, tmp_path, capsys):
    key = _secret_key(tmp_path, capsys)
    answers = person("acme-market\n")

    assert main(["market", "init", "--key", str(key), "--name", "Acme plugins"]) == 0

    assert "Secret key file" not in capsys.readouterr().err
    assert answers.reads == 1


def test_a_plugin_source_here_is_the_default(person, monkeypatch, capsys):
    monkeypatch.chdir(WEATHER_SAMPLE)
    person("\n")

    assert main(["validate"]) == 0

    captured = capsys.readouterr()
    assert "Package path (folder or .esplugin) [.]: " in captured.err
    assert "weather" in captured.out and "is valid (source)" in captured.out


def test_a_choice_names_its_values_and_refuses_another(person, tmp_path, capsys):
    key = _secret_key(tmp_path, capsys)
    assert main(["market", "init", str(tmp_path / "market"), "--key", str(key), "--name", "Acme", "--no-input"]) == 0
    capsys.readouterr()
    person("private\ntoken\n")

    assert main(["market", "set-access", str(tmp_path / "market"), "--key", str(key)]) == 0

    err = capsys.readouterr().err
    assert "[public/token]" in err
    assert "  choose one of: public, token\n" in err
    assert json.loads((tmp_path / "market" / "market.json").read_text())["access"] == "token"


@pytest.mark.parametrize("stop", ["ctrl-d", "ctrl-c"])
def test_stopping_at_a_question_is_interrupted_exit_3_without_a_traceback(person, monkeypatch, stop, capsys):
    person("")  # Ctrl-D: the end of input
    if stop == "ctrl-c":

        def pressed_ctrl_c(*arguments, **options):
            raise KeyboardInterrupt

        monkeypatch.setattr(prompts, "read_answer", pressed_ctrl_c)

    assert main(["validate"]) == 3

    captured = capsys.readouterr()
    assert "interrupted" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.skipif(os.name == "nt", reason="a pseudo-terminal is POSIX only")
def test_a_secret_is_read_from_the_terminal_without_being_echoed():
    import pty
    import termios

    controller, terminal = pty.openpty()
    os.set_blocking(controller, False)
    shown = bytearray()

    def drain() -> None:
        # What the terminal shows the person; TCSAFLUSH waits until it is read.
        try:
            shown.extend(os.read(controller, 4096))
        except (BlockingIOError, OSError):
            pass

    try:
        answer = {}
        reader = threading.Thread(
            target=lambda: answer.update(
                line=prompts._read_posix_terminal("Password: ", echo=False, device=os.ttyname(terminal))
            ),
            daemon=True,
        )
        reader.start()
        deadline = time.monotonic() + 10
        while termios.tcgetattr(terminal)[3] & termios.ECHO:
            assert time.monotonic() < deadline, "echo was never turned off"
            drain()
            time.sleep(0.01)
        os.write(controller, b"s3cret-answer\n")
        while reader.is_alive() and time.monotonic() < deadline:
            drain()
            time.sleep(0.01)
        drain()

        assert answer["line"] == "s3cret-answer"
        assert termios.tcgetattr(terminal)[3] & termios.ECHO, "echo is turned back on"
        assert b"Password: " in shown
        assert b"s3cret-answer" not in shown
    finally:
        os.close(controller)
        os.close(terminal)


def test_a_command_with_standard_input_from_a_pipe_fails_at_once_instead_of_waiting(tmp_path):
    environment = _environment()

    finished = subprocess.run(
        [sys.executable, "-c", "from epicstaff_plugin.cli.main import run; run()", "validate"],
        input="\n",
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=environment,
        timeout=60,
    )

    assert finished.returncode == 2
    assert "the following arguments are required: target" in finished.stderr


@pytest.mark.skipif(os.name == "nt", reason="a pseudo-terminal is POSIX only")
def test_at_a_terminal_with_standard_output_redirected_the_question_is_asked_and_answered(tmp_path):
    import pty

    controller, terminal = pty.openpty()
    environment = _environment()
    shown = bytearray()
    answered = threading.Event()

    def converse() -> None:
        while True:
            try:
                chunk = os.read(controller, 4096)
            except OSError:
                return
            if not chunk:
                return
            shown.extend(chunk)
            if not answered.is_set() and b"Package path" in shown:
                answered.set()
                os.write(controller, f"{WEATHER_SAMPLE}\n".encode())

    process = subprocess.Popen(
        [sys.executable, "-c", "from epicstaff_plugin.cli.main import run; run()", "validate"],
        stdin=terminal,
        stdout=subprocess.PIPE,
        stderr=terminal,
        cwd=tmp_path,
        env=environment,
    )
    os.close(terminal)
    talker = threading.Thread(target=converse, daemon=True)
    talker.start()
    try:
        result, _ = process.communicate(timeout=60)
    finally:
        process.kill()
        os.close(controller)

    assert answered.is_set(), shown.decode(errors="replace")
    assert process.returncode == 0, shown.decode(errors="replace")
    assert b"is valid (source)" in result
    assert b"a value is needed" not in shown


def _environment():
    """This environment for a child Python started in another folder: without `CI` and the JSON
    switch, and with the SDK importable even when the project is not installed in the venv (CI
    syncs with --no-install-project)."""
    environment = {key: value for key, value in os.environ.items() if key not in ("CI", "EPICSTAFF_PLUGIN_OUTPUT")}
    sdk_root = str(Path(epicstaff_plugin.__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(filter(None, (sdk_root, environment.get("PYTHONPATH"))))
    return environment
