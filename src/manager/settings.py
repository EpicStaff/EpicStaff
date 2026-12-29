from pathlib import Path

from src.shared.envtools import Env
from src.shared.retention import load_retention_policy

BASE_DIR = Path(__file__).resolve().parent

env = Env()
if not env.bool("RUN_IN_DOCKER", False):
    env.read_env(BASE_DIR / "../.env")

LOG_LEVEL = env.log_level("MANAGER_LOG_LEVEL")

# Answers /metrics and /health; never published, and nginx does not proxy it.
MONITORING_PORT = env.int("MANAGER_MONITORING_PORT")

REDIS_HOST = env.str("REDIS_HOST")
REDIS_PORT = env.int("REDIS_PORT")
REDIS_USER = env.str("REDIS_USER")
REDIS_PASSWORD = env.str("REDIS_PASSWORD")

SESSION_TIMEOUT_CHANNEL = env.str("SESSION_TIMEOUT_CHANNEL")

DB_USER = env.str("MANAGER_DB_USER")
DB_PASSWORD = env.str("MANAGER_DB_PASSWORD")
DB_PORT = env.str("DB_PORT")
DB_HOST = env.str("DB_HOST")
DB_NAME = env.str("DB_NAME")

SCHEDULE_CHANNEL = env.str("SCHEDULE_CHANNEL")
TIMEZONE = env.str("DJANGO_TIMEZONE", "UTC")
SYNC_RETRY_DELAY = 5
SCHEDULE_LISTENER_RECONNECT_DELAY_SECONDS = 1
SCHEDULE_SIGNAL_REPUBLISH_INTERVAL_SECONDS = 5
SESSION_TIMEOUT_SWEEP_INTERVAL_SECONDS = 15

# A session still `pending` this long after its approval request was decided lost its resume.
SESSION_RESUME_RETRY_AFTER_SECONDS = env.int("SESSION_RESUME_RETRY_AFTER_SECONDS")
APPROVAL_SWEEP_INTERVAL_SECONDS = 15

AUDITOR_REDIS_DB = env.int("AUDITOR_REDIS_DB")
AUDITOR_EXPORT_DATA_DIR = env.str("AUDITOR_EXPORT_DATA_DIR")
AUDITOR_EXPORT_SWEEP_INTERVAL_SECONDS = env.int("AUDITOR_EXPORT_SWEEP_INTERVAL_SECONDS")

RETENTION_POLICY = load_retention_policy(env)

# The retention job asks the chat service to purge conversations, calling it directly:
# nginx hides /chat/internal/ from outside the compose network.
CHAT_ENABLED = env.bool("CHAT_ENABLED")
CHAT_UPSTREAM_URL = env.str("CHAT_UPSTREAM_URL")
CHAT_INTERNAL_API_KEY = env.secret("CHAT_INTERNAL_API_KEY")
