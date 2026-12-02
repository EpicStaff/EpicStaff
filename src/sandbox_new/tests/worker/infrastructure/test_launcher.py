"""How the launcher reports that it stopped before the job's code.

The launcher runs as a script with its own directory on ``sys.path``, so it is imported
the same way here. The kernel calls and ``execv`` are replaced: whether the host kernel
supports a restriction is not under test, only that any failure before the job's code
stops the run, says where and with what on the status pipe and nothing on stderr, and
that a run that goes ahead hands over with the pipe marked close-on-exec.
"""

import errno
import json
import os
import sys
from pathlib import Path

import pytest

ISOLATION_DIR = Path(__file__).parents[3] / "worker" / "infrastructure" / "isolation"
# Only for the import: the rest of the session must not resolve other modules here.
sys.path.insert(0, str(ISOLATION_DIR))
try:
    import launcher
finally:
    sys.path.remove(str(ISOLATION_DIR))

JAIL = {"read_write": [], "read_only": [], "read_exec": []}
JAILED_PLAN = {"jail": JAIL, "network": {"mode": "unrestricted"}, "isolate_signals": True}


def raising(error: Exception):
    def call(*args, **kwargs):
        raise error

    return call


@pytest.fixture
def status_pipe():
    """The pipe the launch step hands the launcher: (read end, write end, handed over).

    The launcher closes the write end itself when it stops. A test whose launcher
    "execs" (the stand-in returns) leaves it open, and only then does the fixture close
    it: closing it again otherwise could close a descriptor reused since.
    """
    read_fd, write_fd = os.pipe()
    handed_over: list[bool] = []
    yield read_fd, write_fd, handed_over
    os.close(read_fd)
    if handed_over:
        os.close(write_fd)


@pytest.fixture
def exec_calls(monkeypatch, status_pipe) -> list:
    """The execv calls made, each noting whether the status pipe was inheritable then."""
    _, write_fd, handed_over = status_pipe
    calls: list = []

    def record(path, argv):
        handed_over.append(True)
        calls.append((argv, os.get_inheritable(write_fd)))

    monkeypatch.setattr(launcher.os, "execv", record)
    return calls


def run_launcher(monkeypatch, status_pipe, plan: dict) -> None:
    _, write_fd, _ = status_pipe
    # Inheritable, as `pass_fds` hands it to the launcher.
    os.set_inheritable(write_fd, True)
    monkeypatch.setattr(
        sys,
        "argv",
        ["launcher.py", str(write_fd), json.dumps(plan), "/venv/bin/python", "/exec/code.py"],
    )
    launcher.main()


def reported(status_pipe) -> bytes:
    read_fd, _, _ = status_pipe
    os.set_blocking(read_fd, False)
    try:
        return os.read(read_fd, 256)
    except BlockingIOError:
        return b""


@pytest.mark.parametrize(
    "error",
    [
        launcher.landlock.LandlockUnavailableError("raw kernel detail"),
        launcher.landlock.LandlockNetworkUnavailableError("raw kernel detail"),
        launcher.landlock.LandlockSignalIsolationUnavailableError("raw kernel detail"),
        # A Landlock syscall's own failure, as `_raise_on_syscall_error` raises it.
        OSError(errno.EINVAL, "raw kernel detail"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_jail_that_cannot_be_applied_is_reported_on_the_status_pipe_only(
    monkeypatch, capsys, status_pipe, exec_calls, error
):
    monkeypatch.setattr(launcher.landlock, "apply", raising(error))

    with pytest.raises(SystemExit) as exited:
        run_launcher(monkeypatch, status_pipe, JAILED_PLAN)

    assert exited.value.code != 0
    assert reported(status_pipe) == f"isolation {type(error).__name__}".encode()
    assert capsys.readouterr() == ("", "")
    assert exec_calls == []


def test_a_network_block_that_cannot_be_applied_is_reported_on_the_status_pipe_only(
    monkeypatch, capsys, status_pipe, exec_calls
):
    monkeypatch.setattr(
        launcher.seccomp,
        "block_network",
        raising(launcher.seccomp.SeccompUnavailableError("raw kernel detail")),
    )

    with pytest.raises(SystemExit) as exited:
        run_launcher(
            monkeypatch,
            status_pipe,
            {"jail": None, "network": {"mode": "block_all"}, "isolate_signals": False},
        )

    assert exited.value.code != 0
    assert reported(status_pipe) == b"isolation SeccompUnavailableError"
    assert capsys.readouterr() == ("", "")
    assert exec_calls == []


def test_an_execv_that_fails_is_reported_on_the_status_pipe_not_as_a_traceback(
    monkeypatch, capsys, status_pipe
):
    monkeypatch.setattr(launcher.landlock, "apply", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        launcher.os, "execv", raising(FileNotFoundError(errno.ENOENT, "/venv/bin/python"))
    )

    with pytest.raises(SystemExit) as exited:
        run_launcher(monkeypatch, status_pipe, JAILED_PLAN)

    assert exited.value.code != 0
    assert reported(status_pipe) == b"exec FileNotFoundError"
    assert capsys.readouterr() == ("", "")


def test_a_plan_missing_a_field_is_reported_and_the_code_is_not_run(
    monkeypatch, capsys, status_pipe, exec_calls
):
    with pytest.raises(SystemExit):
        run_launcher(monkeypatch, status_pipe, {"jail": JAIL})

    assert reported(status_pipe) == b"isolation KeyError"
    assert capsys.readouterr() == ("", "")
    assert exec_calls == []


def test_a_run_that_goes_ahead_hands_over_with_the_status_pipe_closed_on_exec(
    monkeypatch, capsys, status_pipe, exec_calls
):
    monkeypatch.setattr(launcher.landlock, "apply", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher.seccomp, "block_network", lambda: None)

    run_launcher(
        monkeypatch,
        status_pipe,
        {"jail": JAIL, "network": {"mode": "block_all"}, "isolate_signals": True},
    )

    assert exec_calls == [(["/venv/bin/python", "/exec/code.py"], False)]
    assert reported(status_pipe) == b""
    assert capsys.readouterr() == ("", "")
