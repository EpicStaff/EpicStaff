from django.core.exceptions import ImproperlyConfigured
from rbac.identity.first_setup_mode import FirstSetupMode
from src.shared import humanize
from src.shared.envtools import Env
from src.shared.retention import load_retention_policy

from django_app.settings import BASE_DIR, env

DEBUG = env.bool("DJANGO_DEBUG")

SECRET_KEY = env.secret("DJANGO_SECRET_KEY")

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rbac",
    # Before "tables": the apps after it register their strategies and export jobs
    # with the import/export framework from their `ready()`.
    "import_export",
    "tables",
    # After "tables": an organization delete purges the organization's storage (tables)
    # before it deletes the knowledge collections, as it did before knowledge had an app.
    "knowledge",
    "tools",
    "dashboard",
    "ai_models",
    "agents",
    # Before "plugins": PluginsConfig.ready() reads the recycle-bin registry into cached
    # ownable_models() and owned_purge_order(), so the voice channel and venv bins must be
    # registered.
    "realtime",
    "proxies",
    "plugins",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "django_filters",
    "corsheaders",
    "django_redis",
    "channels",
    "channels_redis",
    "storage_credentials",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "plugins.gateway.origin_policy_middleware.PluginOriginPolicyMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "monitoring.middleware.RequestMetricsMiddleware",
    "django_app.admission.RequestAdmissionMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "plugins.ownership.request_scope.PluginRequestScopeMiddleware",
    "user_audit.middleware.UserActionMiddleware",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "rbac.identity.passwords.validators.PrintableAsciiPasswordValidator"},
]

FRONTEND_BASE_URL = env.str("DJANGO_FRONTEND_BASE_URL").rstrip("/")
FRONTEND_PASSWORD_RESET_PATH = env.str("DJANGO_FRONTEND_PASSWORD_RESET_PATH")

ROOT_URLCONF = "django_app.urls"
ASGI_APPLICATION = "django_app.asgi.application"

LANGUAGE_CODE = "en-us"
TIME_ZONE = env.str("DJANGO_TIMEZONE")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

FIRST_SETUP_MODE = FirstSetupMode.validate(
    env.str("DJANGO_FIRST_SETUP_MODE", "").strip().lower() or FirstSetupMode.CLI_ONLY
)

DEFAULT_ORGANIZATION_NAME = "Organization"

TELEGRAM_TRIGGER_FIELDS_PATH = BASE_DIR / "tables/utils/data/telegram_fields.json"

GRAPH_WS_TICKET_TTL = 30


# Hosts a system-key caller may name in run-session `callback_url`. Anything else is
# refused, which keeps the sender from being pointed at internal services.
def parse_callback_hosts(values):
    # `env.list` returns None for the project's `none` sentinel.
    return [host.strip().lower() for host in (values or []) if host.strip()]


SESSION_CALLBACK_ALLOWED_HOSTS = parse_callback_hosts(
    env.list("DJANGO_SESSION_CALLBACK_ALLOWED_HOSTS")
)
# Shows the `chats` resource in the permission catalog; the chat service itself is a
# separate container behind the same flag. When on, deleting an organization also asks the
# chat (directly at CHAT_UPSTREAM_URL, with CHAT_INTERNAL_API_KEY) to delete its data there.
CHAT_ENABLED = env.bool("CHAT_ENABLED")
CHAT_UPSTREAM_URL = env.str("CHAT_UPSTREAM_URL")
CHAT_INTERNAL_API_KEY = env.secret("CHAT_INTERNAL_API_KEY")
# Exposes voice: the realtime app's URLs and the `voice` resource in the permission catalog. The
# realtime app stays installed while it is off, so its tables and data are kept; the realtime
# service itself is a separate container under the realtime compose profile.
REALTIME_ENABLED = env.bool("REALTIME_ENABLED")

# Off: litellm's model map is the one bundled with the pinned litellm release, and the web
# server makes no request to GitHub (ai_models/utils/litellm_model_info.py).
LITELLM_MODEL_COST_REFRESH_ENABLED = env.bool("LITELLM_MODEL_COST_REFRESH_ENABLED")

SSE_TICKET_TTL = 30

PASSWORD_RESET_TOKEN_TTL = env.time("DJANGO_PASSWORD_RESET_TOKEN_TTL")
PASSWORD_CHANGE_TICKET_TTL = env.time("DJANGO_PASSWORD_CHANGE_TICKET_TTL")

AVATAR_MAX_SIZE = env.byte_size("DJANGO_AVATAR_MAX_SIZE")
AVATAR_ALLOWED_FORMATS = env.list("DJANGO_AVATAR_ALLOWED_FORMATS")
MAX_TOTAL_FILE_SIZE = humanize.to_byte_size("10mb")

MAX_UPLOAD_FILE_SIZE = env.byte_size("DJANGO_MAX_UPLOAD_FILE_SIZE")
MAX_UPLOAD_TOTAL_SIZE = env.byte_size("DJANGO_MAX_UPLOAD_TOTAL_SIZE")

MAX_ARCHIVE_ENTRIES = env.int("DJANGO_MAX_ARCHIVE_ENTRIES")
MAX_ARCHIVE_UNCOMPRESSED_SIZE = env.byte_size("DJANGO_MAX_ARCHIVE_UNCOMPRESSED_SIZE")

ORG_STORAGE_QUOTA = env.byte_size("DJANGO_ORG_STORAGE_QUOTA")
MAX_STREAM_UPLOAD_FILE_SIZE = env.byte_size("DJANGO_MAX_STREAM_UPLOAD_FILE_SIZE")
MAX_ARCHIVE_FILE_SIZE = env.byte_size("DJANGO_MAX_ARCHIVE_FILE_SIZE")
MAX_VOICE_RECORDING_SIZE = env.byte_size("MAX_VOICE_RECORDING_SIZE")
# Largest pause body crew may send for a session reaching a Human approval node.
SESSION_CHECKPOINT_MAX_BYTES = env.byte_size("DJANGO_SESSION_CHECKPOINT_MAX_SIZE")
if SESSION_CHECKPOINT_MAX_BYTES is None:
    raise ImproperlyConfigured("DJANGO_SESSION_CHECKPOINT_MAX_SIZE cannot be none.")
# The manager's resume retry sweep reads it too: both must agree when a retry is due.
SESSION_RESUME_RETRY_AFTER_SECONDS = env.int("SESSION_RESUME_RETRY_AFTER_SECONDS")
MAX_KNOWLEDGE_ARCHIVE_SIZE = env.byte_size("DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE")
MAX_KNOWLEDGE_ARCHIVE_ENTRIES = env.int("DJANGO_MAX_KNOWLEDGE_ARCHIVE_ENTRIES")
MAX_KNOWLEDGE_ARCHIVE_UNCOMPRESSED_SIZE = env.byte_size(
    "DJANGO_MAX_KNOWLEDGE_ARCHIVE_UNCOMPRESSED_SIZE"
)
MAX_EXPORT_ENVELOPE_SIZE = env.byte_size("DJANGO_MAX_EXPORT_ENVELOPE_SIZE")
# Seconds a transfer job and its archive are kept before the sweep deletes them.
TRANSFER_ARCHIVE_TTL = env.time("DJANGO_TRANSFER_ARCHIVE_TTL")
UPLOAD_PART_SIZE = env.byte_size("DJANGO_UPLOAD_PART_SIZE")
UPLOAD_MAX_CONCURRENCY = env.int("DJANGO_UPLOAD_MAX_CONCURRENCY")
UPLOAD_MAX_CONCURRENCY_PER_ORG = env.int("DJANGO_UPLOAD_MAX_CONCURRENCY_PER_ORG")
UPLOAD_SLOT_TIMEOUT = env.time("DJANGO_UPLOAD_SLOT_TIMEOUT")
UPLOAD_IDLE_TIMEOUT = env.time("DJANGO_UPLOAD_IDLE_TIMEOUT")
UPLOAD_MAX_DURATION = env.time("DJANGO_UPLOAD_MAX_DURATION")
ARCHIVE_UPLOAD_CONCURRENCY = env.int("DJANGO_ARCHIVE_UPLOAD_CONCURRENCY")


def read_request_admission(environment: Env) -> tuple[int, float | None]:
    """Read the request cap and the wait for a slot that RequestAdmissionMiddleware applies.

    DJANGO_SGI_MAX_CONCURRENT_REQUESTS must be at least 1 and DJANGO_SGI_ADMISSION_TIMEOUT
    `none` (wait without limit) or not negative. The cap is not compared with the pool here:
    every manage.py process loads these settings, and the Redis workers run with a smaller
    pool and serve no HTTP. The middleware checks it when a request handler builds it.

    Returns:
        The cap, and the timeout in seconds (None: no limit).
    """
    max_concurrent_requests = environment.int("DJANGO_SGI_MAX_CONCURRENT_REQUESTS")
    if max_concurrent_requests is None or max_concurrent_requests < 1:
        raise ImproperlyConfigured(
            f"DJANGO_SGI_MAX_CONCURRENT_REQUESTS must be at least 1; got {max_concurrent_requests}."
        )
    timeout = environment.time("DJANGO_SGI_ADMISSION_TIMEOUT")
    if timeout is not None and timeout < 0:
        raise ImproperlyConfigured(
            f"DJANGO_SGI_ADMISSION_TIMEOUT must not be negative; got {timeout}s. "
            "Use none to wait without limit."
        )
    return max_concurrent_requests, timeout


MAX_CONCURRENT_REQUESTS, REQUEST_ADMISSION_TIMEOUT = read_request_admission(env)

MALLOC_TRIM_INTERVAL = env.time("DJANGO_MALLOC_TRIM_INTERVAL")

# Where django_jobs answers /metrics and /health (the serve_monitoring command). The web
# servers answer both on their own ports and do not use it.
DJANGO_JOBS_MONITORING_PORT = env.int("DJANGO_JOBS_MONITORING_PORT")


def read_recycle_bin_retention_days(environment: Env) -> int:
    """Read DJANGO_RECYCLE_BIN_RETENTION_DAYS, the days an item stays in the recycle bin.

    Only a whole number of at least 1 is accepted: 0 would make the nightly purge empty
    every recycle bin on its next run, and `none` would leave the purge without a cutoff.
    """
    message = "DJANGO_RECYCLE_BIN_RETENTION_DAYS must be a whole number, at least 1."
    try:
        days = environment.int("DJANGO_RECYCLE_BIN_RETENTION_DAYS")
    except ValueError as error:
        raise ImproperlyConfigured(message) from error
    if days is None or days < 1:
        raise ImproperlyConfigured(message)
    return days


# Days a deleted item stays in the recycle bin before the purge job removes it for good.
RECYCLE_BIN_RETENTION_DAYS = read_recycle_bin_retention_days(env)

try:
    RETENTION_POLICY = load_retention_policy(env)
except ValueError as error:
    raise ImproperlyConfigured(str(error)) from error

DASHBOARD_ENABLED = env.bool("DASHBOARD_ENABLED")
DASHBOARD_REFRESH_MINUTES = env.int("DASHBOARD_REFRESH_MINUTES")
DASHBOARD_REFRESH_MINUTES_MIN = env.int("DASHBOARD_REFRESH_MINUTES_MIN")
DASHBOARD_REFRESH_MINUTES_MAX = env.int("DASHBOARD_REFRESH_MINUTES_MAX")
if not (
    1 <= DASHBOARD_REFRESH_MINUTES_MIN <= DASHBOARD_REFRESH_MINUTES <= DASHBOARD_REFRESH_MINUTES_MAX
):
    raise ImproperlyConfigured(
        "Need 1 <= DASHBOARD_REFRESH_MINUTES_MIN <= DASHBOARD_REFRESH_MINUTES"
        " <= DASHBOARD_REFRESH_MINUTES_MAX."
    )

REFRESH_COOKIE_SECURE = env.bool("DJANGO_REFRESH_COOKIE_SECURE")

DJANGO_API_KEY = env.str("DJANGO_API_KEY")
