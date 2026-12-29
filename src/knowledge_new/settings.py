from pathlib import Path

from src.shared.envtools import Env

BASE_DIR: Path = Path(__file__).resolve().parent

env = Env()

if not env.bool("RUN_IN_DOCKER", False):
    env.read_env(BASE_DIR / "../.env")

DEBUG = env.bool("KNOWLEDGE_DEBUG")

LOG_LEVEL = env.log_level("KNOWLEDGE_LOG_LEVEL")

# Answers /metrics and /health; never published, and nginx does not proxy it.
MONITORING_PORT = env.int("KNOWLEDGE_MONITORING_PORT")

MAX_PROCESS_WORKERS = env.int("KNOWLEDGE_MAX_PROCESS_WORKERS")

# Wall-clock bound per call offloaded to the process pool; None means unbounded.
PROCESS_TIMEOUT = env.time("KNOWLEDGE_PROCESS_TIMEOUT")

DATABASE_DNS = env.dns(
    "postgresql+psycopg",
    "DB_HOST",
    "DB_PORT",
    "KNOWLEDGE_DB_USER",
    "KNOWLEDGE_DB_PASSWORD",
    "DB_NAME",
)

# The spend ledger: provider calls are checked against, and charged to, the organisation.
REDIS_HOST = env.str("REDIS_HOST")
REDIS_PORT = env.int("REDIS_PORT")
REDIS_PASSWORD = env.str("REDIS_PASSWORD")

STORAGE_ENDPOINT = (
    f"{'https' if env.bool('STORAGE_SSL') else 'http'}://"
    f"{env.str('STORAGE_HOST')}:{env.int('STORAGE_PORT')}"
)
STORAGE_ACCESS_KEY = env.str("STORAGE_USER")
STORAGE_SECRET_KEY = env.str("STORAGE_PASSWORD")
KNOWLEDGE_BUCKET = env.str("KNOWLEDGE_STORAGE_BUCKET")

GRAPHRAG_ENCODING = "utf-8"

# Opens the secret values django_app seals for transport to this service.
SECRETS_TRANSPORT_KEY = env.secret("SECRETS_TRANSPORT_KEY")
# Decrypt-only keys kept after a rotation. `none` reads as None; an empty value or a
# stray comma yields empty items.
SECRETS_TRANSPORT_PREVIOUS_KEYS = [
    key for key in env.list("SECRETS_TRANSPORT_PREVIOUS_KEYS") or [] if key
]
# HKDF info the transport key is derived with: a wire contract with django_app, the producer.
# Read from the environment, which compose shares with every service.
SECRETS_TRANSPORT_HKDF_INFO = env.str("SECRETS_TRANSPORT_HKDF_INFO")

# Deployment-wide overrides for the embedding endpoint. Unset in every standard
# install; set only where embeddings are routed through an API gateway.
CUSTOM_EMBED_BASE_URL = env.str("KNOWLEDGE_CUSTOM_EMBED_BASE_URL", None)
