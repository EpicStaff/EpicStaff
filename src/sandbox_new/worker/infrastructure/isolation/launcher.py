"""Trusted handoff between privilege drop and untrusted user code.

Runs as `sandboxuser` -- the parent process has already dropped privileges via
the `user=`/`group=` subprocess kwargs before spawning this. Everything in
this file executes *before* the ruleset is applied, while the filesystem is
still fully open to `sandboxuser`, so `launcher.py` and the `landlock`
package it imports are read from disk with no Landlock restriction in effect
and need no allowlist entry of their own. Applying the restrictions then
irreversibly confines this process (and everything `execv` replaces it with)
to the given plan; only code that runs after that point -- the untrusted job
code -- is confined.

Invoked by file path, not as a module: the launch step spawns
`python <this file> <status-fd> <plan-json> <venv-python> <code-path>`, which puts
this file's directory first on ``sys.path`` so its ``seccomp`` sibling imports without
the package being reachable. The Landlock binding is shared with the manager's source
builds and lives in ``common/``, so the sandbox's root is added after it. Neither
reaches the job's code: ``execv`` starts a fresh interpreter with its own path.

argv: [launcher.py, <status-fd>, <plan-json>, <venv-python>, <code-path>]

<status-fd> is the write end of a pipe only the launch step reads. Anything that stops
the launcher before the job's code runs -- a restriction that cannot be applied, a
plan it cannot read, an ``execv`` that fails -- is reported there as the stage it
failed in and the name of the error, and nothing else; the launcher then exits without
running the job's code. The descriptor is close-on-exec, so the kernel closes it the
moment the job's code takes over: its exit code, its stderr and the files in its
workspace are all its own to write, but a refusal of its own run is not something it
can fake. That rests on the job's code also being unable to reach the launch step's
read end: it runs as another user than the worker, and with Landlock inside a jail. A
worker without privilege drop whose kernel lacks Landlock (seccomp alone, or local
development) cannot rule out the job's code reopening the pipe through ``/proc``.
Nothing user-facing is printed; what the user reads for a refusal is chosen by the
sandbox's result publisher.

<plan-json> is:
    {
    "jail": {
        "read_write": [...],
        "read_only": [...],
        "read_exec": [...]
    } | null,
    "network": {"mode": "unrestricted"}
             | {"mode": "block_all"}
             | {"mode": "allow_ports", "ports": [int, ...]},
    "isolate_signals": bool,
    }

`jail` is null when the kernel lacks Landlock but network blocking is still
requested -- the launcher then runs for seccomp alone. The "mode" field makes
the policy unrepresentable as two conflicting fields (there is no state where
both a full block and a port allowlist could be set at once).

`isolate_signals` asks the Landlock ruleset to also block signals and
abstract-UNIX-socket connects to processes outside this execution's domain.
It rides on the jail's ruleset, so it has no effect when `jail` is null.
"""

import json
import os
import sys
from pathlib import Path

# The sandbox's root, which holds common/: run by path, only this file's own
# directory is on sys.path.
sys.path.insert(1, str(Path(__file__).resolve().parents[3]))

import seccomp
from common import landlock


def main() -> None:
    status_fd = int(sys.argv[1])
    # Close-on-exec: a successful execv closes the pipe atomically, so the job's code
    # never holds it, while a failed one leaves it open to report on.
    os.set_inheritable(status_fd, False)

    stage = "setup"
    try:
        plan = json.loads(sys.argv[2])
        venv_python, code_path = sys.argv[3], sys.argv[4]
        stage = "isolation"
        _confine(plan)
        stage = "exec"
        os.execv(venv_python, [venv_python, code_path])
    # Broad on purpose: this is the last trusted code before the job's, so whatever goes
    # wrong must fail closed and reach the launch step on the pipe -- never as a raw
    # traceback on the stderr the user reads, never as a run of the job's code.
    except Exception as error:
        _refuse(status_fd, stage, error)


def _confine(plan: dict) -> None:
    network = plan["network"]
    mode = network["mode"]
    allowed_tcp_ports = tuple(network["ports"]) if mode == "allow_ports" else None

    jail = plan["jail"]
    if jail is not None:
        landlock.apply(
            rw_paths=jail["read_write"],
            ro_paths=jail["read_only"],
            roexec_paths=jail["read_exec"],
            allowed_tcp_ports=allowed_tcp_ports,
            isolate_signals=plan["isolate_signals"],
        )
    if mode == "block_all":
        seccomp.block_network()


def _refuse(status_fd: int, stage: str, error: Exception) -> None:
    """Report where the launcher stopped and stop before the job's code.

    The stage and the error's class name only: its message can quote kernel detail
    that is the operator's to read, and the launch step logs what it is told.
    """
    os.write(status_fd, f"{stage} {type(error).__name__}".encode())
    os.close(status_fd)
    sys.exit(1)


if __name__ == "__main__":
    main()
