"""Keeps tenant-supplied model settings from being read as litellm environment references.

litellm reads two kinds of string value from the calling process instead of using them
as they are (`litellm.secret_managers.main.get_secret`):

- `os.environ/<NAME>`: `litellm.Router` replaces every deployment value written so by
  that environment variable (`Router.set_model_list`).
- `oidc/<provider>/<audience>`: the token parameters (`azure_ad_token`,
  `aws_web_identity_token`, ...) are resolved from an environment variable
  (`oidc/env/<NAME>`), a file named by one (`oidc/env_path/<NAME>`), a credential file
  (`oidc/file/...`) or the host's identity endpoint (`oidc/google/...`, `oidc/azure/...`).

Either way the result is sent on: an API key written as `os.environ/<NAME>` sends that
variable of the service, whatever secret it holds, to the configured endpoint. litellm has
no switch to turn this off, and EpicStaff never configures a model through the
environment, so every value is checked before it reaches litellm. No legitimate value
starts with either prefix: API keys, URLs, regions, project ids, JSON credentials and PEM
keys never do, and litellm has no provider named `os.environ` or `oidc`.
"""

from collections.abc import Mapping

ENVIRONMENT_REFERENCE_PREFIXES = ("os.environ/", "oidc/")


def describe_environment_reference(prefix: str) -> str:
    """Return the user-facing end of a sentence about a value starting with `prefix`.

    The caller puts the subject in front (`The value `, `Setting "api_key" of model "gpt-4o" `),
    so django_app and the agent service word this one cause the same way. Never pass the value.
    The wording states the rule only: users are not told what the check protects against.
    """
    return f'cannot start with "{prefix}". Enter the value itself.'


class EnvironmentReferenceError(ValueError):
    """Raised when a model setting would be read by litellm as an environment reference.

    Names the setting and the prefix, never the value.
    """

    def __init__(self, argument_name: str, prefix: str) -> None:
        super().__init__(
            f'Model setting "{argument_name}" starts with "{prefix}", which litellm would '
            "resolve from the environment of the service. Enter the value itself."
        )
        self.argument_name = argument_name
        self.prefix = prefix


def reject_environment_references(arguments: Mapping[str, object]) -> None:
    """Refuse litellm arguments holding a string that starts with an environment-reference prefix.

    The prefixes are `ENVIRONMENT_REFERENCE_PREFIXES` (`os.environ/`, `oidc/`). Nested
    mappings and lists are searched too: litellm resolves some nested values (Azure
    `dataSources` parameters). The check ignores case and leading whitespace, stricter
    than litellm's own, so no spelling of a prefix gets through.

    Raises:
        EnvironmentReferenceError: An argument, or a value nested in it, holds such a string.
    """
    for argument_name, value in arguments.items():
        prefix = _environment_reference_prefix(value)
        if prefix is not None:
            raise EnvironmentReferenceError(str(argument_name), prefix)


def _environment_reference_prefix(value: object) -> str | None:
    """Return the prefix `value`, or a value nested in it, starts with; None when there is none."""
    if isinstance(value, str):
        normalized = value.lstrip().lower()
        return next(
            (prefix for prefix in ENVIRONMENT_REFERENCE_PREFIXES if normalized.startswith(prefix)),
            None,
        )
    if isinstance(value, Mapping):
        nested_values = value.values()
    elif isinstance(value, list | tuple):
        nested_values = value
    else:
        return None
    for nested in nested_values:
        prefix = _environment_reference_prefix(nested)
        if prefix is not None:
            return prefix
    return None
