import sys
from pathlib import Path

from src.shared import humanize
from src.shared.envtools import Env

BASE_DIR = Path(__file__).resolve().parent.parent

_is_debug = "--debug" in sys.argv

env = Env()
if not env.bool("RUN_IN_DOCKER", False):
    env.read_env(BASE_DIR / "../.env")

HOST = env.str("REALTIME_HOST")
REALTIME_PORT = env.int("REALTIME_PORT")
REALTIME_WORKERS = env.int("REALTIME_SGI_WORKERS")
# First port that answers /metrics and /health: each worker process takes one, from this
# port up. Never published, and nginx does not proxy it.
REALTIME_MONITORING_PORT = env.int("REALTIME_MONITORING_PORT")

REALTIME_DEBUG_MODE: bool = _is_debug
REALTIME_RELOAD: bool = _is_debug
LOG_LEVEL = env.log_level("REALTIME_LOG_LEVEL")

REDIS_HOST = env.str("REDIS_HOST")
REDIS_PORT = env.int("REDIS_PORT")
REDIS_PASSWORD = env.str("REDIS_PASSWORD")

REALTIME_AGENTS_SCHEMA_CHANNEL = env.str("REALTIME_AGENTS_SCHEMA_CHANNEL")
REALTIME_CHANNELS_INVALIDATE_CHANNEL = env.str("REALTIME_CHANNELS_INVALIDATE_CHANNEL")
CODE_RESULT_CHANNEL = env.str("CODE_RESULT_CHANNEL")

CONNECTION_KEY_TTL_SECONDS = humanize.to_time("5m")
PENDING_CONNECTION_SWEEP_INTERVAL_SECONDS = humanize.to_time("1m")
STREAM_TOKEN_TTL_SECONDS = humanize.to_time("2m")
MAX_CALL_DURATION_SECONDS = humanize.to_time("30m")

# The largest recording file django_app accepts. Read from the variable django_app reads, so the
# two services cannot disagree: django_app refuses a larger file, and the recording is lost whole.
MAX_VOICE_RECORDING_SIZE = env.byte_size("MAX_VOICE_RECORDING_SIZE")
# The canonical header `_build_ulaw_wav` writes before the audio. Not imported from there:
# core must not depend on the application layer.
_WAV_HEADER_BYTES = 44
# Raw audio one call direction may buffer, so that its WAV file is at most MAX_VOICE_RECORDING_SIZE.
MAX_RECORDING_AUDIO_BYTES = MAX_VOICE_RECORDING_SIZE - _WAV_HEADER_BYTES

# Off by default: `realtime_session_item` has no retention and is readable with the org's
# voice permission, and turning this on writes one row per audio frame.
PERSIST_RAW_AUDIO = env.bool("REALTIME_PERSIST_RAW_AUDIO", False)

SECRETS_TRANSPORT_KEY = env.secret("SECRETS_TRANSPORT_KEY")
# `none` reads as None; an empty value or a stray comma yields empty items.
SECRETS_TRANSPORT_PREVIOUS_KEYS = [
    key for key in env.list("SECRETS_TRANSPORT_PREVIOUS_KEYS") or [] if key
]
# HKDF info the transport key is derived with: a wire contract with django_app, the producer.
# Read from the environment, which compose shares with every service.
SECRETS_TRANSPORT_HKDF_INFO = env.str("SECRETS_TRANSPORT_HKDF_INFO")

DJANGO_HOST = env.str("DJANGO_HOST")
DJANGO_PORT = env.int("DJANGO_PORT")
DJANGO_AUTH_URL = env.str("DJANGO_AUTH_URL")
DJANGO_API_KEY = env.str("DJANGO_API_KEY")
DJANGO_AUTH_TIMEOUT = env.time("DJANGO_AUTH_TIMEOUT")
DJANGO_CORS_ALLOWED_ORIGINS = env.list("DJANGO_CORS_ALLOWED_ORIGINS")

DB_HOST_NAME = env.str("DB_HOST")
DB_PORT = env.int("DB_PORT")
DB_NAME = env.str("DB_NAME")
DB_USER = env.str("REALTIME_DB_USER")
DB_PASSWORD = env.str("REALTIME_DB_PASSWORD")

DJANGO_API_BASE_URL = f"http://{DJANGO_HOST}:{DJANGO_PORT}/api"

INIT_API_URL = f"{DJANGO_API_BASE_URL}/init-realtime/"

DATABASE_URL = f"postgresql+asyncpg://{DB_USER}:{DB_PASSWORD}@{DB_HOST_NAME}:{DB_PORT}/{DB_NAME}"

KNOWLEDGE_HOST = env.str("KNOWLEDGE_HOST")
KNOWLEDGE_PORT = env.int("KNOWLEDGE_PORT")
KNOWLEDGE_BASE_URL = f"http://{KNOWLEDGE_HOST}:{KNOWLEDGE_PORT}"

SANDBOX_HOST = env.str("SANDBOX_HOST")
SANDBOX_PORT = env.int("SANDBOX_PORT")
SANDBOX_TIMEOUT = env.time("REALTIME_SANDBOX_TIMEOUT")
# Total time a submit keeps retrying a sandbox that is full or unreachable.
SANDBOX_QUEUE_TIMEOUT = env.time("SANDBOX_QUEUE_TIMEOUT")
# Backstop for the wait on a python tool result; a lost execution is caught sooner
# by the status checks. None means "wait while the sandbox has it".
REALTIME_CODE_RESULT_TIMEOUT = env.time("REALTIME_CODE_RESULT_TIMEOUT")
SANDBOX_BASE_URL = f"http://{SANDBOX_HOST}:{SANDBOX_PORT}"
