from pathlib import Path

from src.shared.envtools import Env
from src.shared.redis_streams.graph_message_stream import DEFAULT_GRAPH_MESSAGE_STREAM_MAXLEN

BASE_DIR = Path(__file__).resolve().parent

env = Env()
if not env.bool("RUN_IN_DOCKER", False):
    env.read_env(env_file=BASE_DIR / "../.env")

LOG_LEVEL = env.log_level("CREW_LOG_LEVEL", allowed=env.LOG_LEVELS_WITH_BENCH)

# Answers /metrics and /health; never published, and nginx does not proxy it.
MONITORING_PORT = env.int("CREW_MONITORING_PORT")

REDIS_HOST = env.str("REDIS_HOST")
REDIS_PORT = env.int("REDIS_PORT")
REDIS_USER = env.str("REDIS_USER")
REDIS_PASSWORD = env.str("REDIS_PASSWORD")

# Opens the secret values django_app seals for transport; crew needs them where it calls
# an LLM itself (Classification Decision Table prompts).
SECRETS_TRANSPORT_KEY = env.secret("SECRETS_TRANSPORT_KEY")
# Decrypt-only keys kept after SECRETS_TRANSPORT_KEY was replaced; `none` or empty means none.
SECRETS_TRANSPORT_PREVIOUS_KEYS = [
    key for key in env.list("SECRETS_TRANSPORT_PREVIOUS_KEYS") or [] if key
]
# HKDF info the transport key is derived with: a wire contract with django_app, the producer.
# Read from the environment, which compose shares with every service.
SECRETS_TRANSPORT_HKDF_INFO = env.str("SECRETS_TRANSPORT_HKDF_INFO")

REMEMBERED_OUTPUTS_TTL = env.time("CREW_REMEMBERED_OUTPUTS_TTL")

KNOWLEDGE_SEARCH_REQUEST_CHANNEL = env.str("KNOWLEDGE_SEARCH_REQUEST_CHANNEL")
KNOWLEDGE_SEARCH_RESPONSE_CHANNEL = env.str("KNOWLEDGE_SEARCH_RESPONSE_CHANNEL")
SESSION_SCHEMA_CHANNEL = env.str("SESSION_SCHEMA_CHANNEL")
SESSION_TIMEOUT_CHANNEL = env.str("SESSION_TIMEOUT_CHANNEL")
MAX_CONCURRENT_SESSIONS = env.int("CREW_MAX_CONCURRENT_SESSIONS")
CODE_RESULT_CHUNNEL = env.str("CODE_RESULT_CHANNEL")

CREWAI_OUTPUT_CHANNEL = env.str("CREWAI_OUTPUT_CHANNEL")
STOP_SESSION_CHANNEL = env.str("STOP_SESSION_CHANNEL")

AGENT_REQUEST_STREAM = env.str("AGENT_REQUEST_STREAM")
# Prefix, not a stream: each run reads "<prefix>:<correlation_id>".
AGENT_RESULT_STREAM = env.str("AGENT_RESULT_STREAM")
AGENT_RESULT_TIMEOUT = env.time("AGENT_RESULT_TIMEOUT")

# Approximate cap on the graph message stream (src/shared/redis_streams/graph_message_stream.py).
# django_app deletes each entry once stored, so the stream only holds its backlog; the cap
# only bites when django_app falls this far behind or is down. Trimming drops unread
# messages silently, and each entry can be ~300 KB, so the worst case is about
# 2000 x 300 KB = 600 MB of Redis memory. django_app warns when its backlog grows past
# half of the default.
GRAPH_MESSAGE_STREAM_MAXLEN = env.int(
    "CREW_GRAPH_MESSAGE_STREAM_MAXLEN", DEFAULT_GRAPH_MESSAGE_STREAM_MAXLEN
)

DEFAULT_RAG_SEARCH_TIMEOUT = env.time("DEFAULT_RAG_SEARCH_TIMEOUT")
NAIVE_RAG_SEARCH_TIMEOUT = env.time("NAIVE_RAG_SEARCH_TIMEOUT")
GRAPH_RAG_SEARCH_TIMEOUT = env.time("GRAPH_RAG_SEARCH_TIMEOUT")
KNOWLEDGE_HOST = env.str("KNOWLEDGE_HOST")
KNOWLEDGE_PORT = env.int("KNOWLEDGE_PORT")

SESSION_AUDIT_TRAIL_ENABLED = env.bool("SESSION_AUDIT_TRAIL_ENABLED")
AUDITOR_URL = env.str("AUDITOR_URL")
AUDITOR_INGEST_API_KEY = env.str("AUDITOR_INGEST_API_KEY")

# Run-level token hard stop for sessions whose SessionData.token_budget is None.
# CREW_TOKEN_BUDGET=0 means no limit.
DEFAULT_TOKEN_BUDGET = env.int("CREW_TOKEN_BUDGET") or None

DJANGO_HOST = env.str("DJANGO_HOST")
DJANGO_PORT = env.int("DJANGO_PORT")
DJANGO_API_KEY = env.str("DJANGO_API_KEY")
KEY_VALUE_TIMEOUT = env.time("CREW_KEY_VALUE_TIMEOUT")
SUBFLOW_DISPATCH_TIMEOUT = env.time("CREW_SUBFLOW_DISPATCH_TIMEOUT")
SESSION_PAUSE_TIMEOUT = env.time("CREW_SESSION_PAUSE_TIMEOUT")

SANDBOX_HOST = env.str("SANDBOX_HOST")
SANDBOX_PORT = env.int("SANDBOX_PORT")
SANDBOX_TIMEOUT = env.time("CREW_SANDBOX_TIMEOUT")
# Total time a submit keeps retrying a sandbox that is full or unreachable.
SANDBOX_QUEUE_TIMEOUT = env.time("SANDBOX_QUEUE_TIMEOUT")
# Backstop for the wait on a sandbox code-execution result; a lost execution is
# caught sooner by the status checks. None means "wait while the sandbox has it".
CODE_RESULT_TIMEOUT = env.time("CREW_CODE_RESULT_TIMEOUT")
