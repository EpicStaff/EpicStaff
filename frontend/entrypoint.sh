#!/bin/sh
set -e

# The image runs as a non-root user with a read-only root filesystem, so the generated config
# goes to the /tmp tmpfs. nginx.conf serves /config.json from MOUNTED_CONFIG_PATH when an
# operator mounts one, else from here.
MOUNTED_CONFIG_PATH="/usr/share/nginx/html/config.json"
CONFIG_DIR="/tmp/frontend-config"
CONFIG_PATH="$CONFIG_DIR/config.json"

# >>> env_bool
# Strict boolean environment flag, accepting exactly the values Env.bool accepts
# (src/shared/envtools.py). Copied verbatim into every script that needs it;
# .github/scripts/check_env_conventions.py fails CI if the copies or the values drift.
# Usage: if env_bool NAME [DEFAULT]; then ...; fi
# Returns 0 for true and 1 for false. DEFAULT applies only when NAME is unset.
# An unset NAME without DEFAULT, or any other value, exits the script with 64.
env_bool() {
  eval "env_bool_is_set=\${$1+set}"
  if [ -n "$env_bool_is_set" ]; then
    eval "env_bool_value=\${$1}"
  elif [ $# -ge 2 ]; then
    env_bool_value=$2
  else
    echo "ERROR: environment variable $1 is not set." >&2
    exit 64
  fi
  case "$(printf '%s' "$env_bool_value" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' | tr '[:upper:]' '[:lower:]')" in
    1|on|t|true|y|yes) return 0 ;;
    0|f|false|n|no|off) return 1 ;;
  esac
  echo "ERROR: environment variable $1='$env_bool_value' is not a boolean. Use one of 1, on, t, true, y, yes for true or 0, f, false, n, no, off for false (case-insensitive)." >&2
  exit 64
}
# <<< env_bool

if [ -e "$MOUNTED_CONFIG_PATH" ]; then
  # nginx serves any file at this path, so an empty one would reach the browser as an empty
  # config and the app would silently run on its build-time defaults.
  if [ ! -s "$MOUNTED_CONFIG_PATH" ]; then
    echo "ERROR: the mounted $MOUNTED_CONFIG_PATH is empty. Mount a complete config.json or remove the mount." >&2
    exit 64
  fi
  echo "Mounted config.json found; serving it instead of generating one."
else
  echo "Generating config.json..."
  mkdir -p "$CONFIG_DIR"
  # Read by the same rule as nginx (src/nginx/docker-entrypoint.d/15-normalize-chat-enabled.envsh),
  # so the UI offers the chat pages exactly when nginx routes /chat/.
  if env_bool CHAT_ENABLED false; then
    chat_enabled=true
  else
    chat_enabled=false
  fi
  # Parsed by the same rule as the auditor's own entrypoint (src/auditor/entrypoint.sh),
  # so the UI never offers the audit page while the auditor exits. Written as a JSON
  # literal: the shared .env uses Python-style True/False, which would make config.json
  # invalid and silently drop the frontend back to its build-time defaults.
  if env_bool SESSION_AUDIT_TRAIL_ENABLED false; then
    session_audit_enabled=true
  else
    session_audit_enabled=false
  fi
  if env_bool USER_AUDIT_TRAIL_ENABLED false; then
    user_audit_enabled=true
  else
    user_audit_enabled=false
  fi
  # Read by the same rule as nginx (src/nginx/docker-entrypoint.d/16-normalize-plugins-enabled.envsh),
  # so the UI offers plugins exactly when nginx serves the plugin hosts and the upload route.
  if env_bool PLUGINS_ENABLED false; then
    plugins_enabled=true
  else
    plugins_enabled=false
  fi
  # Read by the same rule as nginx (src/nginx/docker-entrypoint.d/15-normalize-realtime-enabled.envsh),
  # so the UI offers the voice pages exactly when nginx routes /realtime/ and /voice/.
  if env_bool REALTIME_ENABLED false; then
    realtime_enabled=true
  else
    realtime_enabled=false
  fi
  if env_bool DASHBOARD_ENABLED true; then
    dashboard_enabled=true
  else
    dashboard_enabled=false
  fi
  cat <<EOF > "$CONFIG_PATH"
{
  "apiUrl": "${API_URL}",
  "realtimeApiUrl": "${REALTIME_API_URL}",
  "auditorUrl": "${AUDITOR_API_URL}",
  "isChatEnabled": ${chat_enabled},
  "chatApiUrl": "${CHAT_API_URL:-/chat/}",
  "isRealtimeEnabled": ${realtime_enabled},
  "isSessionAuditEnabled": ${session_audit_enabled},
  "isUserAuditEnabled": ${user_audit_enabled},
  "isPluginsEnabled": ${plugins_enabled},
  "isDashboardEnabled": ${dashboard_enabled}
}
EOF
  echo "Config generated:"
  cat "$CONFIG_PATH"
fi

exec "$@"
