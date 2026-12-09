"""The bare `epicstaff-plugin` opens the terminal UI only for a person at a terminal: never with
a word on the command line, `EPICSTAFF_PLUGIN_OUTPUT=json`, `CI`, `TERM=dumb`, or a standard stream
that is not a terminal. Where it does not open, it exits 2 with the usage at once, in a
pseudo-terminal too; without Textual it names the extra to install. Importing the SDK or the
command line never loads Textual."""

import io
import os
import select
import subprocess
import sys
import time

import pytest

from epicstaff_plugin.tui.launch import terminal_ui_wanted

TIMEOUT_SECONDS = 30


class Stream(io.StringIO):
    def __init__(self, terminal: bool):
        super().__init__()
        self.terminal = terminal

    def isatty(self) -> bool:
        return self.terminal


PERSON = {"TERM": "xterm-256color"}


@pytest.mark.parametrize(
    ("command_line", "environment", "terminals", "opens"),
    [
        ([], PERSON, (True, True, True), True),
        (["--json"], PERSON, (True, True, True), False),
        (["--no-input"], PERSON, (True, True, True), False),
        (["validate", "."], PERSON, (True, True, True), False),
        ([], {**PERSON, "EPICSTAFF_PLUGIN_OUTPUT": "json"}, (True, True, True), False),
        ([], {**PERSON, "CI": "true"}, (True, True, True), False),
        ([], {"TERM": "dumb"}, (True, True, True), False),
        ([], PERSON, (False, True, True), False),
        ([], PERSON, (True, False, True), False),
        ([], PERSON, (True, True, False), False),
    ],
    ids=[
        "person",
        "json",
        "no-input",
        "a-command",
        "output-variable",
        "ci",
        "dumb-terminal",
        "stdin-piped",
        "stdout-piped",
        "stderr-piped",
    ],
)
def test_the_terminal_ui_opens_only_for_a_person(command_line, environment, terminals, opens):
    streams = [Stream(terminal) for terminal in terminals]

    assert terminal_ui_wanted(command_line, environment=environment, streams=streams) is opens


def _run_in_pseudo_terminal(code: str, environment: dict[str, str]) -> tuple[int, str]:
    """Run Python `code` with its three standard streams on a new pseudo-terminal, as an agent's
    terminal tool does; fail if it is still running after the timeout."""
    import pty

    primary, secondary = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=secondary,
        stdout=secondary,
        stderr=secondary,
        env=environment,
        close_fds=True,
    )
    os.close(secondary)
    output = b""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([primary], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(primary, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
            elif process.poll() is not None:
                break
        try:
            exit_code = process.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            process.kill()
            pytest.fail(f"the bare command was still running after {TIMEOUT_SECONDS}s: {output!r}")
    finally:
        os.close(primary)
    return exit_code, output.decode("utf-8", errors="replace")


def _environment(**extra: str) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"CI", "EPICSTAFF_PLUGIN_OUTPUT", "TERM"}
    }
    return {**environment, "TERM": "xterm-256color", **extra}


BARE_COMMAND = "import sys\nfrom epicstaff_plugin.cli.main import main\nsys.exit(main([]))\n"


@pytest.mark.skipif(os.name == "nt", reason="a pseudo-terminal is POSIX only")
def test_in_a_pseudo_terminal_with_ci_set_the_bare_command_exits_with_its_usage():
    exit_code, output = _run_in_pseudo_terminal(BARE_COMMAND, _environment(CI="true"))

    assert exit_code == 2
    assert "usage: epicstaff-plugin" in output


@pytest.mark.skipif(os.name == "nt", reason="a pseudo-terminal is POSIX only")
def test_without_textual_the_bare_command_names_the_extra_and_prints_its_usage():
    code = "import sys\nsys.modules['textual'] = None\n" + BARE_COMMAND

    exit_code, output = _run_in_pseudo_terminal(code, _environment())

    assert exit_code == 2
    assert "epicstaff-plugin[tui]" in output
    assert "usage: epicstaff-plugin" in output


def test_the_sdk_and_the_command_line_never_import_textual():
    code = (
        "import sys\n"
        "import epicstaff_plugin.asgi, epicstaff_plugin.gateway, epicstaff_plugin.hooks\n"
        "import epicstaff_plugin.client, epicstaff_plugin.database, epicstaff_plugin.serve\n"
        "from epicstaff_plugin.cli.main import main\n"
        "main(['describe', '--json'])\n"
        "loaded = [name for name in sys.modules if name.split('.')[0] == 'textual']\n"
        "sys.exit(f'textual was imported: {loaded}' if loaded else 0)\n"
    )

    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=TIMEOUT_SECONDS
    )

    assert completed.returncode == 0, completed.stderr


# `epicstaff-plugin --insecure` opens the UI with TLS checks off, as EPICSTAFF_PLUGIN_INSECURE does:
# its market connections are unverified and its header says so.
def test_the_bare_insecure_option_opens_the_ui_with_certificate_checks_off(monkeypatch):
    from epicstaff_plugin.cli.main import main
    from epicstaff_plugin.cli.market_service import tls
    from epicstaff_plugin.tui import app as app_module, launch

    for name in ("CI", "EPICSTAFF_PLUGIN_OUTPUT", "EPICSTAFF_PLUGIN_INSECURE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(launch, "_is_terminal", lambda stream: True)
    monkeypatch.setattr(tls, "_launched_insecure", False)
    opened = []

    def run_app():
        said = []
        with tls.run(asked=False, say=said.append):
            opened.append((tls.verify("https://market.example.com"), tls.insecure(), len(said)))
        return 0

    monkeypatch.setattr(app_module, "run_app", run_app)

    assert main(["--insecure"]) == 0

    # verify off, the header's badge on, the warning said
    assert opened == [(False, True, 1)]
