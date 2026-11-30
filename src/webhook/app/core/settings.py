import sys

from src.shared.envtools import Env

env = Env()

IS_DEBUG = "--debug" in sys.argv

if IS_DEBUG:
    env_file_path = "../.debug.env"
    print(f"--- DEBUG MODE: Loading settings from {env_file_path} ---")
    try:
        env.read_env(env_file_path)
    except (ValueError, TypeError) as e:
        print(f"\nFATAL CONFIGURATION ERROR:\n{e}", file=sys.stderr)
        sys.exit(1)
else:
    print("--- STANDARD MODE: Loading settings from system environment ---")


class Settings:
    # --- Server ---
    WEBHOOK_PORT: int = env.int("WEBHOOK_PORT")
    LOG_LEVEL: str = env.log_level("WEBHOOK_LOG_LEVEL")

    # --- Redis ---
    REDIS_HOST: str = env.str("REDIS_HOST")
    REDIS_PORT: int = env.int("REDIS_PORT")
    REDIS_USER: str = env.str("REDIS_USER")
    REDIS_PASSWORD: str = env.str("REDIS_PASSWORD")

    # --- Channels ---
    REDIS_TUNNEL_CONFIG_CHANNEL: str = env.str(
        "REDIS_TUNNEL_CONFIG_CHANNEL", "REDIS_TUNNEL_CONFIG_CHANNEL"
    )
    REQUEST_WEBHOOK_UPDATE_CHANNEL: str = env.str(
        "REQUEST_WEBHOOK_UPDATE_CHANNEL", "REQUEST_WEBHOOK_UPDATE_CHANNEL"
    )
    WEBHOOK_MESSAGE_CHANNEL: str = env.str("WEBHOOK_MESSAGE_CHANNEL", "webhooks")

    # --- Tunnel behaviour ---
    TUNNEL_URLS_HASH_KEY: str = env.str("TUNNEL_URLS_HASH_KEY", "tunnel_urls")

    # --- Upstream targets ---
    REALTIME_URL: str = env.str("REALTIME_URL", "http://realtime:8050")
    # nginx's webhook tunnel listener, which serves only /webhooks/ and /voice/. Never port 80:
    # an ngrok tunnel publishes its target, and 80 is all of EpicStaff (src/nginx/templates/
    # default.conf.template; src/nginx/tests/check_templates.sh checks the two ports agree).
    # webhook-proxy is nginx's name on webhook-network alone (src/docker-compose.yaml): the
    # listener is there only, and believes the X-Forwarded-For of that network only.
    NGROK_TARGET_HOST: str = env.str("NGROK_TARGET_HOST", "webhook-proxy")
    NGROK_TARGET_PORT: int = env.int("NGROK_TARGET_PORT", 8083)
    # The host name of the only proxy whose X-Real-IP names a webhook's sender (nginx).
    # Resolved at use time: a container's address changes when it restarts. `none` trusts
    # no proxy, so every `list` trigger refuses every request.
    WEBHOOK_TRUSTED_PROXY_HOST: str | None = env.str("WEBHOOK_TRUSTED_PROXY_HOST")

    # --- CORS (env key is DJANGO_CORS_ALLOWED_ORIGINS, matching the BaseSettings alias) ---
    CORS_ALLOWED_ORIGINS: str = env.str("DJANGO_CORS_ALLOWED_ORIGINS")

    # --- Soft config list (optional — default empty string preserves original behaviour) ---
    WEBHOOK_EMPTY_JSON_PATHS: str | None = env.str("WEBHOOK_EMPTY_JSON_PATHS")

    # --- Secrets transport ---
    # Opens the secret values Django seals for transport. Its length is not checked here:
    # Django, which seals with the same key, refuses to start on a short one.
    SECRETS_TRANSPORT_KEY: str = env.secret("SECRETS_TRANSPORT_KEY")
    # Decrypt-only keys kept after SECRETS_TRANSPORT_KEY was replaced; `none` or empty means none.
    SECRETS_TRANSPORT_PREVIOUS_KEYS: list[str] = [
        key for key in env.list("SECRETS_TRANSPORT_PREVIOUS_KEYS") or [] if key
    ]
    # HKDF info the transport key is derived with: a wire contract with django_app, the producer.
    # Read from the environment, which compose shares with every service.
    SECRETS_TRANSPORT_HKDF_INFO: str = env.str("SECRETS_TRANSPORT_HKDF_INFO")

    @property
    def cors_allowed_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ALLOWED_ORIGINS.split(",") if origin.strip()]

    @property
    def webhook_empty_json_paths_set(self) -> set[str]:
        """Trigger paths answered with `{}`, on both the id-prefixed and the legacy URL."""
        paths = (
            path.strip().strip("/") for path in (self.WEBHOOK_EMPTY_JSON_PATHS or "").split(",")
        )
        return {path for path in paths if path}


try:
    settings = Settings()
except Exception as e:
    print(f"\nFATAL CONFIGURATION ERROR:\n{e}", file=sys.stderr)
    sys.exit(1)
