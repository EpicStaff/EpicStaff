import re

# Byte-identical to django_app's utils/secret_marker.py SECRET_MARKER_PATTERN: the
# services share no code. Group 1 is the secret's name.
_SECRET_MARKER_RE = re.compile(
    r"epicstaff_secret\(\s*((?!epicstaff_secret\()[^)\s](?:(?:(?!epicstaff_secret\()[^)])*[^)\s])?)\s*\)"
)


def resolve_setting(config_globals, name, default=None):
    """Return config_globals[name] with its secrets filled in, or `default` when it's blank.

    Pass the calling tool's own `globals()` -- the sandbox seeds a tool's
    args_schema.json config fields as module-level globals, so this is
    always `globals()` at the call site. `False`/`0` are real values and are
    returned as-is; only `None` (how an unfilled, non-required config field
    actually arrives -- PythonCodeToolConfigValidator writes an explicit
    `None`, not a missing key) and `""` fall back to `default`.

    A string setting may hold `epicstaff_secret(<name>)` markers, whole or inside
    a longer value such as a connection string: each one is replaced by that
    secret's value. The surface connection that set the marker declared the
    secret for the run, so `get_secret` has it.

    Raises:
        SecretNotAvailableError: A marker names a secret this run was not given.
    """
    value = config_globals.get(name)
    empty_values = (None, "")
    if value in empty_values:
        return default
    if isinstance(value, str) and _SECRET_MARKER_RE.search(value):
        # Imported only here: a tool without secret settings needs no secrets package.
        from epicstaff_secrets import get_secret

        return _SECRET_MARKER_RE.sub(lambda match: get_secret(match.group(1)), value)
    return value


def require_setting(config_globals, name):
    """Return config_globals[name], or raise RuntimeError if it's blank."""
    value = resolve_setting(config_globals, name)
    if not value:
        raise RuntimeError(f"{name} is required but not configured")
    return value


def safe_error_message(error):
    """A message safe to hand back to the agent.

    The literal text for a RuntimeError the tool raised itself (hand-written,
    never carries a secret) -- or just the exception's class name for
    anything else, since str()'ing a third-party exception (SQLAlchemy driver,
    OpenAI SDK, litellm) can echo a query, a connection string, or a key.
    """
    if isinstance(error, RuntimeError):
        return str(error)
    return type(error).__name__
