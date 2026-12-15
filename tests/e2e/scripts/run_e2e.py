"""Run the e2e suite on a fresh, isolated stack with one command (stdlib only).

    make e2e                                   # whole suite, images tagged `developer`
    make e2e-ui                                # browser journeys only
    make e2e ARGS="--build frontend -- -k flows"
    make e2e ARGS="--from-checkout"           # every image built from this checkout (a release branch)

or directly, from the repository root:

    uv run --project tests/e2e python tests/e2e/scripts/run_e2e.py [options] [-- pytest args]

Steps: remove the previous e2e stack and its volumes, pull the images (or, with
--from-checkout, build them all from this checkout), build the services named with --build,
start the stack, wait for it, run pytest, save the container logs when a test failed, and
remove the stack again (keep it with --keep).

The stack runs under its own compose project (`epicstaff-e2e`) with its own volumes, so the
dev database is never touched; but the containers have fixed names and publish port 80, so
the dev stack must be stopped first.

The exit code is pytest's, or 10 when the stack could not be started.
"""

import argparse
import os
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SUITE_DIRECTORY = "tests/e2e"
COMPOSE_PROJECT = "epicstaff-e2e"
# Forward slashes, relative to the repository root: wait_for_stack.py splits the command with shlex.
COMPOSE_COMMAND = [
    "docker",
    "compose",
    "-p",
    COMPOSE_PROJECT,
    "--env-file",
    "src/.env",
    "--env-file",
    f"{SUITE_DIRECTORY}/e2e.env",
    "-f",
    "src/docker-compose.yaml",
    "-f",
    f"{SUITE_DIRECTORY}/docker-compose.e2e.yaml",
]
PUBLISHED_PORTS = (80, 18080)
# Published only with --with-mail: mailpit's HTTP API on the host's loopback (18025, read by the
# tests), and the SMTP and web UI ports the main compose file publishes for the dev stack.
MAIL_PUBLISHED_PORTS = (18025, 1025, 8025)
PYYAML_REQUIREMENTS = ".github/requirements/pyyaml.txt"
LOGS_DIRECTORY = Path(SUITE_DIRECTORY) / ".logs"
# The whole stack runs at once; with less, a run can stall or the machine run out of memory.
RECOMMENDED_DOCKER_MEMORY_GIGABYTES = 8
# --from-checkout tags what it builds with this, so the pulled images (developer, latest) stay as
# they were and the next normal run does not pick up a branch's build by accident.
CHECKOUT_IMAGE_TAG = "e2e-checkout"
# Outside pytest's own exit codes (0-5).
STACK_START_FAILED = 10
# Voice (the realtime service) is on in every run, as e2e.env sets it: its profile stays in the list
# when a flag below replaces COMPOSE_PROFILES.
REALTIME_PROFILE = "realtime"
# Optional parts of the stack, each off in e2e.env and turned on for one run by its flag: the
# compose profile it needs and the settings that switch it on. The shell environment wins over
# every --env-file, so these override e2e.env.
# Audit trail: OpenSearch gets half its default memory, which a test run's few events fit in,
# and the stack wait covers its slow first start (up to 6 min).
AUDIT_PROFILE = "auditor"
AUDIT_ENVIRONMENT = {
    "SESSION_AUDIT_TRAIL_ENABLED": "true",
    "USER_AUDIT_TRAIL_ENABLED": "true",
    "OPENSEARCH_MEMORY": "1g",
    "OPENSEARCH_JAVA_OPTS": "-Xms512m -Xmx512m",
    "E2E_STACK_TIMEOUT": "900",
}
# Chat service: its own Postgres (chatdb); it runs its migrations at start.
CHAT_PROFILE = "chat"
CHAT_ENVIRONMENT = {"CHAT_ENABLED": "true"}
# Mail: the `dev` profile holds only mailpit, an SMTP catcher. e2e.env leaves Django without an SMTP
# host (so the reset endpoint says "unavailable"); here Django mails mailpit, which takes plain SMTP.
MAIL_PROFILE = "dev"
MAIL_ENVIRONMENT = {
    "DJANGO_EMAIL_HOST": "mailpit",
    "DJANGO_EMAIL_PORT": "1025",
    "DJANGO_EMAIL_USE_TLS": "false",
    "DJANGO_EMAIL_USE_SSL": "false",
}


# Audio transcription runs on the stack that is already there (the sandbox image carries the model),
# so there is no profile to start: the flag only tells the audio tests (marker `audio`) to run
# instead of skipping, because a CPU speech-to-text run is slow.
AUDIO_ENVIRONMENT = {"E2E_WITH_AUDIO": "1"}


class RunnerError(Exception):
    """A step before pytest failed; the run stops with STACK_START_FAILED."""


def log(message: str) -> None:
    print(f">> {message}", flush=True)


def run(command: list[str], environment: dict[str, str], check: bool = True) -> int:
    log(" ".join(command))
    completed = subprocess.run(command, cwd=REPOSITORY_ROOT, env=environment)
    if check and completed.returncode != 0:
        raise RunnerError(f"command failed with exit code {completed.returncode}: {' '.join(command)}")
    return completed.returncode


def parse_arguments() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--image-tag",
        default=None,
        help="tag of the ghcr.io/epicstaff images to pull: developer, latest, a release or branch tag "
        f"(default: $IMAGE_TAG or developer; with --from-checkout, {CHECKOUT_IMAGE_TAG})",
    )
    parser.add_argument(
        "--from-checkout",
        action="store_true",
        help="test this checkout as it is (a release or fix branch, any commit): build every EpicStaff "
        "image from it instead of pulling; the first build takes a while, later ones use the cache",
    )
    parser.add_argument(
        "--build",
        nargs="+",
        default=[],
        metavar="SERVICE",
        help="build these services from this checkout instead of using the pulled image, "
        "e.g. --build frontend when the branch changes the frontend",
    )
    parser.add_argument("--no-pull", action="store_true", help="use the images already on this machine")
    parser.add_argument("--keep", action="store_true", help="leave the stack running after the tests")
    parser.add_argument("--ui-only", action="store_true", help="run only the browser journeys (pytest -m ui)")
    parser.add_argument(
        "--with-audit",
        action="store_true",
        help="also start the audit trail (OpenSearch + auditor, about 1.5 GB more) so the audit tests run",
    )
    parser.add_argument(
        "--with-chat",
        action="store_true",
        help="also start the chat service (chat + chatdb, about 1.5 GB more) so the chat tests run",
    )
    parser.add_argument(
        "--with-mail",
        action="store_true",
        help="also start mailpit (a small SMTP catcher) and point Django's email at it so the password-reset "
        "mail tests run",
    )
    parser.add_argument(
        "--with-audio",
        action="store_true",
        help="also run the audio transcription tests (marker `audio`): no extra service, but the first run "
        "loads a speech model on the CPU and can take minutes",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="--with-audit, --with-chat, --with-mail and --with-audio together: every optional test runs "
        "in one pass; needs a lot of memory (about 3 GB more than the base stack: give Docker 12 GB or more)",
    )
    arguments, pytest_arguments = parser.parse_known_args()
    if arguments.full:
        arguments.with_audit = arguments.with_chat = arguments.with_mail = arguments.with_audio = True
    if arguments.image_tag is None:
        arguments.image_tag = (
            CHECKOUT_IMAGE_TAG if arguments.from_checkout else os.environ.get("IMAGE_TAG", "developer")
        )
    if pytest_arguments[:1] == ["--"]:
        pytest_arguments = pytest_arguments[1:]
    if arguments.ui_only:
        pytest_arguments = ["-m", "ui", *pytest_arguments]
    return arguments, pytest_arguments


def check_prerequisites(environment: dict[str, str]) -> None:
    for program in ("docker", "uv"):
        if shutil.which(program) is None:
            raise RunnerError(f"{program} is not on PATH")
    memory = subprocess.run(
        ["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, text=True, env=environment
    )
    if memory.returncode != 0:
        raise RunnerError("docker is not running (docker info failed)")
    # Decimal gigabytes, as Docker Desktop's memory setting counts them.
    gigabytes = int(memory.stdout.strip() or 0) / 1000**3
    if gigabytes < RECOMMENDED_DOCKER_MEMORY_GIGABYTES:
        log(
            f"warning: Docker has {gigabytes:.1f} GB of memory; the stack and a browser need "
            f"{RECOMMENDED_DOCKER_MEMORY_GIGABYTES} GB or more. Close other heavy apps or raise Docker's limit."
        )


def check_ports_free(ports: tuple[int, ...]) -> None:
    """Another stack (usually the dev one) on the published ports would make `up` fail late."""
    busy = []
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                busy.append(port)
    if busy:
        raise RunnerError(f"port(s) {busy} are in use: stop the dev stack (or whatever holds them) first")


def prepare_environment_file(environment: dict[str, str]) -> None:
    """Create src/.env with dev values when it is missing; otherwise only append missing variables.

    envtool.py needs PyYAML: it runs with the hash-pinned requirement file CI installs it from.
    """
    mode = ["--dev", "--update"] if (REPOSITORY_ROOT / "src" / ".env").exists() else ["--dev"]
    run(
        [
            "uv",
            "run",
            "--no-project",
            "--with-requirements",
            PYYAML_REQUIREMENTS,
            "python",
            "scripts/envtool.py",
            *mode,
        ],
        environment,
    )


def ensure_network(environment: dict[str, str]) -> None:
    # Declared external in src/docker-compose.yaml.
    exists = subprocess.run(["docker", "network", "inspect", "mcp-network"], capture_output=True, env=environment)
    if exists.returncode != 0:
        run(["docker", "network", "create", "mcp-network"], environment)


def save_logs(environment: dict[str, str]) -> None:
    directory = REPOSITORY_ROOT / LOGS_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    services = subprocess.run(
        [*COMPOSE_COMMAND, "config", "--services"],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
    ).stdout.split()
    for service in services:
        with open(directory / f"{service}.log", "w", encoding="utf-8") as log_file:
            subprocess.run(
                [*COMPOSE_COMMAND, "logs", "--no-color", "--timestamps", service],
                cwd=REPOSITORY_ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
    log(f"container logs saved to {LOGS_DIRECTORY.as_posix()}/")


def optional_stack_environment(arguments: argparse.Namespace) -> dict[str, str]:
    """Settings that turn on the optional parts asked for; their profiles join the realtime one."""
    environment: dict[str, str] = {}
    profiles: list[str] = []
    if arguments.with_audit:
        profiles.append(AUDIT_PROFILE)
        environment.update(AUDIT_ENVIRONMENT)
    if arguments.with_chat:
        profiles.append(CHAT_PROFILE)
        environment.update(CHAT_ENVIRONMENT)
    if arguments.with_mail:
        profiles.append(MAIL_PROFILE)
        environment.update(MAIL_ENVIRONMENT)
    if arguments.with_audio:
        environment.update(AUDIO_ENVIRONMENT)
    if profiles:
        environment["COMPOSE_PROFILES"] = ",".join([REALTIME_PROFILE, *profiles])
    return environment


def main() -> int:
    arguments, pytest_arguments = parse_arguments()
    environment = {**os.environ, "IMAGE_TAG": arguments.image_tag, **optional_stack_environment(arguments)}
    try:
        return run_suite(arguments, pytest_arguments, environment)
    except RunnerError as error:
        print(f"e2e run stopped: {error}", file=sys.stderr)
        return STACK_START_FAILED


def run_suite(arguments: argparse.Namespace, pytest_arguments: list[str], environment: dict[str, str]) -> int:
    check_prerequisites(environment)
    prepare_environment_file(environment)
    ensure_network(environment)
    run([*COMPOSE_COMMAND, "down", "-v", "--remove-orphans"], environment)
    check_ports_free(PUBLISHED_PORTS + (MAIL_PUBLISHED_PORTS if arguments.with_mail else ()))
    if arguments.from_checkout:
        # Every service with a build section; `up` pulls the third-party images it lacks.
        run([*COMPOSE_COMMAND, "build"], environment)
    elif not arguments.no_pull:
        # Everything is pulled; services named with --build are then rebuilt over their pulled image.
        if run([*COMPOSE_COMMAND, "pull", "--quiet"], environment, check=False) != 0:
            raise RunnerError(f"could not pull the images tagged {arguments.image_tag!r}; try another --image-tag")
    if arguments.build:
        run([*COMPOSE_COMMAND, "build", *arguments.build], environment)
    run(["uv", "run", "--locked", "--project", SUITE_DIRECTORY, "playwright", "install", "chromium"], environment)

    exit_code = STACK_START_FAILED
    try:
        run([*COMPOSE_COMMAND, "up", "-d", "--no-build"], environment)
        wait_environment = {**environment, "E2E_COMPOSE_CMD": shlex.join(COMPOSE_COMMAND)}
        run(
            [
                "uv",
                "run",
                "--locked",
                "--project",
                SUITE_DIRECTORY,
                "python",
                f"{SUITE_DIRECTORY}/scripts/wait_for_stack.py",
            ],
            wait_environment,
        )
        exit_code = run(
            ["uv", "run", "--locked", "--project", SUITE_DIRECTORY, "pytest", SUITE_DIRECTORY, "-v", *pytest_arguments],
            environment,
            check=False,
        )
    finally:
        if exit_code != 0:
            save_logs(environment)
        if arguments.keep:
            log(f"stack left running; remove it with: {shlex.join(COMPOSE_COMMAND)} down -v --remove-orphans")
        else:
            run([*COMPOSE_COMMAND, "down", "-v", "--remove-orphans"], environment, check=False)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
