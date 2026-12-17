from botocore.config import Config
from loguru import logger

from django_app.settings import env

STORAGE_HOST = env.str("STORAGE_HOST")
STORAGE_PORT = env.int("STORAGE_PORT")
STORAGE_SSL = env.bool("STORAGE_SSL")
http = "https" if STORAGE_SSL else "http"
STORAGE_ENDPOINT = f"{http}://{STORAGE_HOST}:{STORAGE_PORT}"
STORAGE_ACCESS_KEY = env.str("STORAGE_USER")
STORAGE_SECRET_KEY = env.str("STORAGE_PASSWORD")
STORAGE_BUCKET_NAME = env.str("STORAGE_BUCKET")
# Holds the content of knowledge documents, under `documents/`; the knowledge service
# keeps its GraphRAG artifacts in the same bucket.
KNOWLEDGE_STORAGE_BUCKET = env.str("KNOWLEDGE_STORAGE_BUCKET")
AVATAR_URL_SIGNING_SECRET = env.secret("AVATAR_URL_SIGNING_SECRET")

# Lifetime of a per-run storage account (hours). The backend expires the account itself,
# which is what ends a key whose revoke failed, so every account minted from now on gets
# an expiration. Accounts minted earlier while the value was <= 0 have none.
_FALLBACK_TEMP_CREDENTIALS_TTL_HOURS = 24
STORAGE_TEMP_CREDENTIALS_TTL_HOURS = env.int(
    "STORAGE_TEMP_CREDENTIALS_TTL_HOURS", default=_FALLBACK_TEMP_CREDENTIALS_TTL_HOURS
)
if STORAGE_TEMP_CREDENTIALS_TTL_HOURS <= 0:
    logger.warning(
        "STORAGE_TEMP_CREDENTIALS_TTL_HOURS={} is not supported: a storage key whose revoke "
        "failed would never expire. Using {} hours instead.",
        STORAGE_TEMP_CREDENTIALS_TTL_HOURS,
        _FALLBACK_TEMP_CREDENTIALS_TTL_HOURS,
    )
    STORAGE_TEMP_CREDENTIALS_TTL_HOURS = _FALLBACK_TEMP_CREDENTIALS_TTL_HOURS

# The storage backend (RustFS) rejects a service-account policy larger than 4096 bytes of
# compact JSON, so django refuses to mint one that big instead of letting the backend fail.
STORAGE_TEMPORARY_POLICY_MAX_BYTES = 4096

# `default` keeps serving FileFields that still live on local disk (realtime
# recordings). Avatars live in the bucket under `system/`, outside every `org_<id>/`
# prefix, so no organization's scoped credentials can read or overwrite them.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "avatars": {
        "BACKEND": "rbac.profile.avatar_storage.AvatarStorage",
        "OPTIONS": {
            "bucket_name": STORAGE_BUCKET_NAME,
            "endpoint_url": STORAGE_ENDPOINT,
            "access_key": STORAGE_ACCESS_KEY,
            "secret_key": STORAGE_SECRET_KEY,
            "location": "system",
            "default_acl": None,
            "file_overwrite": True,
            # Every upload gets a new random key, so a cached avatar never goes stale.
            "object_parameters": {"CacheControl": "public, max-age=31536000, immutable"},
            # SigV4 signs with a region; us-east-1 matches what storage-init configures.
            "region_name": "us-east-1",
            # A given client_config replaces django-storages' own, so signing and
            # addressing are set here. An avatar call runs inside a request: fail fast
            # instead of holding the worker for botocore's 60 s defaults.
            "client_config": Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"mode": "standard", "total_max_attempts": 2},
            ),
        },
    },
}
