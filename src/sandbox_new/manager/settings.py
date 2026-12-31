"""The manager process's settings: everything shared plus its own.

The worker container never gets these variables (database, Redis, result channels,
storage admin credentials, intake caps), which is why they live here and not in
``common.settings``. A missing or invalid one refuses the manager's startup at import.
"""

import re
from datetime import time

from common.settings import *
from common.settings import BASE_DIR, VENVS_DIR, env

DEBUG = env.bool("SANDBOX_DEBUG", False)

# Answers /metrics and /health; never published, and nginx does not proxy it.
MONITORING_PORT = env.int("SANDBOX_MONITORING_PORT")

VENV_STAGING_DIR = VENVS_DIR / "builds"


# Local shared packages the execution wrapper imports unconditionally (dotdict,
# epicstaff_secrets) plus the shared tool helpers (epicstaff_common). They are NOT
# optional libraries: every venv must have them or no execution can run, so they are
# installed on every venv build, never exposed through a venv's `libs`.
PREDEFINED_VENV_PACKAGES = (
    "dotdict",
    "epicstaff-secrets",
    "epicstaff-common",
    "epicstaff-storage",
)
# Wheels of those packages and their dependencies, built into the image by
# Dockerfile.manager, so a venv build installs them without the network.
PREDEFINED_WHEELHOUSE_DIR = BASE_DIR / "predefined_wheelhouse"
# Wheels of the system venvs' libraries (SYSTEM_VENV_LIBS) and their dependencies, built
# into the image, so the manager builds those venvs at startup without the network.
SYSTEM_WHEELHOUSE_DIR = BASE_DIR / "system_wheelhouse"

# Seconds a job may wait for its venv to finish building before it is failed instead of
# run. Keep it below the producers' result backstops (CREW_CODE_RESULT_TIMEOUT,
# AGENT_CODE_RESULT_TIMEOUT, REALTIME_CODE_RESULT_TIMEOUT, 40 minutes by default), so a
# producer learns the job was not run before it gives up waiting.
HOLD_TIMEOUT = env.time("SANDBOX_HOLD_TIMEOUT")
if HOLD_TIMEOUT is None or HOLD_TIMEOUT <= 0:
    raise ValueError("SANDBOX_HOLD_TIMEOUT must be a duration above zero, not none.")

# Venv builds the manager runs at once, for all organizations together; one organization
# never has more than one of them (see VenvBuildSlots).
MAX_CONCURRENT_VENV_BUILDS = env.int("SANDBOX_MAX_CONCURRENT_VENV_BUILDS")
if MAX_CONCURRENT_VENV_BUILDS is None or MAX_CONCURRENT_VENV_BUILDS < 1:
    raise ValueError("SANDBOX_MAX_CONCURRENT_VENV_BUILDS must be at least 1.")

# Seconds a venv build may take before it is killed and failed; None never cuts one short.
# It frees a build that never ends without anyone stopping it; a build that really needs
# longer fails, and the operator raises the limit.
VENV_BUILD_TIMEOUT = env.time("SANDBOX_VENV_BUILD_TIMEOUT")
if VENV_BUILD_TIMEOUT is not None and VENV_BUILD_TIMEOUT <= 0:
    raise ValueError("SANDBOX_VENV_BUILD_TIMEOUT must be a duration above zero, or none.")

# Executions accepted and not yet finished (queued or running) before intake answers 503.
# Bounds the memory accepted jobs can hold. Held jobs are capped apart, below.
MAX_ACCEPTED_EXECUTIONS = env.int("SANDBOX_MAX_ACCEPTED_EXECUTIONS", 1000)
if MAX_ACCEPTED_EXECUTIONS is None or MAX_ACCEPTED_EXECUTIONS < 1:
    raise ValueError("SANDBOX_MAX_ACCEPTED_EXECUTIONS must be at least 1.")

# Executions waiting for their venv to finish building before intake answers 503 to
# another one that would wait.
MAX_HELD_EXECUTIONS = env.int("SANDBOX_MAX_HELD_EXECUTIONS", 100)
if MAX_HELD_EXECUTIONS is None or MAX_HELD_EXECUTIONS < 1:
    raise ValueError("SANDBOX_MAX_HELD_EXECUTIONS must be at least 1.")

# One organization's executions accepted at once (held, queued or running) before intake
# answers it 503 while still accepting other organizations' work. It bounds how much of
# the in-flight and held caps one organization can fill; below the held cap, one
# organization cannot take every held place. Turn-taking in the job queue, not this cap,
# keeps one organization's backlog from delaying the others' runs. Run slots are shared:
# one organization's long runs can hold every slot until they finish unless this cap is
# set below the worker's run floor -- an operator choice, not something enforced here.
MAX_ACCEPTED_EXECUTIONS_PER_ORGANIZATION = env.int(
    "SANDBOX_MAX_ACCEPTED_EXECUTIONS_PER_ORGANIZATION", 50
)
if (
    MAX_ACCEPTED_EXECUTIONS_PER_ORGANIZATION is None
    or not 1 <= MAX_ACCEPTED_EXECUTIONS_PER_ORGANIZATION <= MAX_ACCEPTED_EXECUTIONS
):
    raise ValueError(
        "SANDBOX_MAX_ACCEPTED_EXECUTIONS_PER_ORGANIZATION must be at least 1 and at most "
        "SANDBOX_MAX_ACCEPTED_EXECUTIONS."
    )

DB_USER = env.str("SANDBOX_DB_USER")
DB_PASSWORD = env.str("SANDBOX_DB_PASSWORD")
DB_HOST = env.str("DB_HOST")
DB_PORT = env.int("DB_PORT")
DB_NAME = env.str("DB_NAME")
# Postgres schema the sandbox role owns; all sandbox tables + Piccolo migrations live here.
DB_SCHEMA = env.str("SANDBOX_DB_SCHEMA", "sandbox")

# The base of every producer's own result channel (see `code_result_channel`).
JOB_RESULT_CHANNEL = env.str("CODE_RESULT_CHANNEL")
STORAGE_MUTATION_CHANNEL = env.str("STORAGE_MUTATION_CHANNEL")

REDIS_HOST = env.str("REDIS_HOST")
REDIS_PORT = env.int("REDIS_PORT")
REDIS_USER = env.str("REDIS_USER", "")
REDIS_PASSWORD = env.str("REDIS_PASSWORD", "")

# The service's own storage credential, used only for CUSTOM_LIBRARY_BUCKET. An execution
# never gets it: the worker builds the child environment from scratch rather than
# inheriting os.environ, and the credentials it does use arrive per job from the caller.
STORAGE_USER = env.str("STORAGE_USER")
STORAGE_PASSWORD = env.str("STORAGE_PASSWORD")

# Uploaded custom-library sources and the wheels built from them. Kept apart from
# STORAGE_BUCKET, which holds organizations' files.
CUSTOM_LIBRARY_BUCKET = env.str("SANDBOX_CUSTOM_LIBRARY_BUCKET")

# Opens the secret values django_app seals for transport. Its length is not checked here:
# django_app, which seals with the same key, refuses to start on a short one.
SECRETS_TRANSPORT_KEY = env.secret("SECRETS_TRANSPORT_KEY")
# Decrypt-only keys kept after SECRETS_TRANSPORT_KEY was replaced; `none` or empty means none.
SECRETS_TRANSPORT_PREVIOUS_KEYS = [
    key for key in env.list("SECRETS_TRANSPORT_PREVIOUS_KEYS") or [] if key
]
# HKDF info the transport key is derived with: a wire contract with django_app, the producer.
# Read from the environment, which compose shares with every service.
SECRETS_TRANSPORT_HKDF_INFO = env.str("SECRETS_TRANSPORT_HKDF_INFO")

# Whether the manager checks venvs for newer library versions at all, for the whole
# installation. Off: no check runs and no new updates are found.
VENV_UPDATE_CHECK_ENABLED = env.bool("SANDBOX_VENV_UPDATE_CHECK_ENABLED")

# The check for newer venv library versions runs every this many days, at this time of
# day in UTC, and once when the manager starts (see VenvUpdateChecker).
VENV_UPDATE_CHECK_EVERY_DAYS = env.int("SANDBOX_VENV_UPDATE_CHECK_EVERY_DAYS")
if VENV_UPDATE_CHECK_EVERY_DAYS is None or VENV_UPDATE_CHECK_EVERY_DAYS < 1:
    raise ValueError("SANDBOX_VENV_UPDATE_CHECK_EVERY_DAYS must be at least 1.")

_update_check_time = env.str("SANDBOX_VENV_UPDATE_CHECK_TIME")
_time_of_day = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])", _update_check_time or "")
if _time_of_day is None:
    raise ValueError(
        f"SANDBOX_VENV_UPDATE_CHECK_TIME must be a time of day as HH:MM, not {_update_check_time!r}."
    )
VENV_UPDATE_CHECK_TIME = time(int(_time_of_day[1]), int(_time_of_day[2]))
