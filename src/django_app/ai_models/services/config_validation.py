"""Check a config's `parameters` and `connection` against the model catalog."""

import functools
import re
from collections import defaultdict
from datetime import UTC, datetime

from jsonschema import Draft202012Validator
from tables.exceptions import ConfigValidationError
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from tables.services.secrets.secret_use_service import SecretActor

from ai_models.domain.schemas import ConfigSchemaFactory
from ai_models.domain.specs import ModelKind
from ai_models.domain.value_types import ValueTypeRegistry
from ai_models.repository import CatalogRepository
from ai_models.services.missing_secrets import MissingSecretLookup

_UNKNOWN_KEY = "Not supported for this provider and model."
_REQUIRED = "This field is required."
_NOT_AN_OBJECT = "Must be an object."
# Stands in for the validator's own message on a secret field, which quotes the value.
_SECRET_FIELD = "Must be an epicstaff_secret(<name>) marker naming a secret."
_MARKER_OUTSIDE_SECRET_FIELD = "Secret markers are only allowed in secret fields."
BASE_URL_FIELD = "base_url"
_NOT_HTTP = "Must start with http:// or https://."
_HTTP_URL_START = re.compile(r"https?://", re.IGNORECASE | re.ASCII)


def parameters_to_send(parameters: object) -> object:
    """Return the stored settings a run sends: one stored as null is "not set" and never sent.

    Anything but a dict is returned as is, for the caller to report.
    """
    if not isinstance(parameters, dict):
        return parameters
    return {name: value for name, value in parameters.items() if value is not None}


@functools.cache
def schema_factory(repository: CatalogRepository) -> ConfigSchemaFactory:
    """Return the one schema factory of `repository`, so its schema memo is shared process-wide."""
    return ConfigSchemaFactory(repository, ValueTypeRegistry())


class ConfigValidationService:
    """The one rule every write path follows for a config's settings and connection.

    `validate` is strict, for writes. `review_reasons` and `drop_unsupported` are lenient,
    for stored configs a catalog update made stale: those show "needs review", and a run
    refuses one only for its settings (`parameter_problems`). An import is fitted like a
    stale config (`drop_unsupported`, `drop_undeclared_connection_fields`), except that every
    setting of a model the catalog does not know is kept for a user to review, and is strict
    only on what no config may store (`validate_import`). `allowed_parameters` fits
    values a create path chose itself (quickstart) to the model.
    """

    def __init__(self, repository: CatalogRepository | None = None) -> None:
        self._repository = repository or CatalogRepository.default()
        self._schemas = schema_factory(self._repository)

    def validate(
        self,
        kind: ModelKind,
        provider: str,
        model_name: str,
        parameters: dict,
        connection: dict,
        org_id: int,
        *,
        stored_connection: dict | None = None,
        actor: SecretActor | None,
    ) -> None:
        """Reject unknown keys, values the catalog does not allow and unknown secret markers.

        An `epicstaff_secret(<name>)` marker is allowed only in a secret connection field
        and must name a secret of `org_id`; another organization's secret fails exactly
        like a missing one. So does a secret `actor` may not view, unless
        `stored_connection` already names it: a marker that is kept is no new reference.

        Args:
            actor: Who writes the config. Required, so no caller leaves it out by
                mistake: None looks the names up among all the organization's secrets,
                whoever asks, and is for a write that has no connection to check.
            stored_connection: The connection an update keeping the provider replaces;
                None for a create or a provider change. A required connection field it
                lacks and `connection` still lacks is not asked for, and a field the
                provider does not declare that `connection` resends unchanged is not
                refused: such a config, often one the data migration could not fill or
                left a field on, shows "needs review" instead. A `DECISION` config is
                always asked for its required fields.

        Raises:
            ConfigValidationError: Its detail is `{"parameters": {name: [message]},
                "connection": {name: [message]}}`, holding only the parts that have
                errors; its `errors` list each message under the dotted field path. The
                value of a secret connection field, or of one the provider does not
                declare, is left out of `errors`.
        """
        parameter_errors = _errors(
            self._schemas.parameters_schema(kind, provider, model_name), parameters
        )
        connection_errors = self._connection_errors(kind, provider, connection)
        if isinstance(connection_errors, dict):
            secret_values = self.secret_connection_values(kind, provider, connection)
            missing_secrets = MissingSecretLookup().messages(
                secret_values,
                org_id,
                actor=actor,
                kept_names=extract_secret_marker_names(stored_connection),
            )
            for field, messages in missing_secrets.items():
                connection_errors.setdefault(field, []).extend(messages)
        if stored_connection is not None and isinstance(connection_errors, dict):
            declared = self._schemas.connection_schema(kind, provider)["properties"]
            connection_errors = {
                name: messages
                for name, messages in connection_errors.items()
                # A field absent from both can only carry the "required" error.
                if (kind == ModelKind.DECISION or name in connection or name in stored_connection)
                # An undeclared field resent unchanged is one no form shows (a catalog
                # update or the data migration left it): the config shows "needs review".
                and not (
                    name not in declared
                    and name in stored_connection
                    and connection.get(name) == stored_connection[name]
                )
            }
        _raise_errors(parameter_errors, connection_errors)

    def validate_import(
        self,
        kind: ModelKind,
        provider: str,
        parameters: object,
        connection: object,
    ) -> None:
        """Refuse what no imported config may store, whatever export version it came from.

        Both parts must be objects, and each connection field present follows the rules of
        `validate`, except that a secret marker may name a secret the organization does not
        have. Required connection fields are not asked for, since export files older than
        these fields cannot hold them, and settings are not checked: an import keeps what
        `drop_unsupported` leaves as it is. A config with a missing secret, or with settings
        its model does not take, shows "needs review". Run it after `drop_unsupported` and
        `drop_undeclared_connection_fields`, or an undeclared field is refused. A marker
        naming a secret the importer may not view is refused by the import's Secret Use
        check (`SecretUseCheckedStrategy`), worded like one naming no secret.

        Raises:
            ConfigValidationError: Shaped as in `validate`.
        """
        parameter_errors = {} if isinstance(parameters, dict) else [_NOT_AN_OBJECT]
        connection_errors = self._connection_errors(kind, provider, connection)
        if isinstance(connection_errors, dict):
            connection_errors = {
                name: messages for name, messages in connection_errors.items() if name in connection
            }
        _raise_errors(parameter_errors, connection_errors)

    def defaults(self, kind: ModelKind, provider: str, model_name: str) -> dict:
        """Return every setting that has a default, fitted to the model.

        The schema already fits them: a numeric default above the model's limit is the
        limit, and a choice default the model does not offer is null, so it is left out
        ("not set") like any null default.
        """
        properties = self._schemas.parameters_schema(kind, provider, model_name)["properties"]
        return {
            name: fragment["default"]
            for name, fragment in properties.items()
            if fragment["default"] is not None
        }

    def review_reasons(
        self,
        kind: ModelKind,
        provider: str,
        model_name: str,
        parameters: dict,
        connection: dict,
        *,
        custom_model: bool = False,
    ) -> list[str]:
        """Return why a stored config needs review; empty when it matches the catalog. Never raises.

        Connection fields are checked as `validate` checks them, so what an update may keep
        is named too: a required field `connection` lacks, a field the provider does not
        declare, and a secret marker outside a secret field (the run does not send it).

        Args:
            custom_model: The config's model is an organization's own model. One the
                catalog does not know was never in it, so it did not leave it; it needs
                review only when the catalog does not know its provider either.
        """
        model_reason = self.model_reason(kind, provider, model_name, custom_model=custom_model)
        reasons = [model_reason] if model_reason else []
        # Checked as the run checks them: a null left for a setting the catalog dropped
        # is never sent, so it never blocks a run and needs no review.
        reasons.extend(
            self.parameter_problems(kind, provider, model_name, parameters_to_send(parameters))
        )
        reasons.extend(self.connection_problems(kind, provider, connection))
        return reasons

    def model_reason(
        self, kind: ModelKind, provider: str, model_name: str, *, custom_model: bool = False
    ) -> str | None:
        """Return why the catalog makes a stored model need review, or None when it does not.

        `custom_model` is as in `review_reasons`.
        """
        model = self._repository.model(kind, provider, model_name)
        if model is None:
            if not custom_model:
                return "Model left the catalog."
            if self._repository.provider(provider) is None:
                return "The provider of this custom model is not in the catalog."
            return None
        # Same rule as CatalogRepository.models: deprecated once past the date.
        if model.deprecation_date is not None and model.deprecation_date < datetime.now(UTC).date():
            return "Deprecated model."
        return None

    def connection_problems(self, kind: ModelKind, provider: str, connection: object) -> list[str]:
        """Return one `name: reason` line per problem of a stored `connection`; empty when it fits.

        Checks what `validate` checks, except that a marker in a secret field names a secret
        (`config_review.missing_secret_reasons`).
        """
        connection_schema = self._schemas.connection_schema(kind, provider)
        problems = _reason_lines(_connection_field_errors(kind, connection_schema, connection))
        if isinstance(connection, dict):
            # The run drops such a value instead of resolving it (`connection_arguments`).
            problems.extend(
                _reason_lines(
                    _misplaced_marker_errors(connection, _secret_fields(connection_schema))
                )
            )
        return problems

    def secret_connection_values(self, kind: ModelKind, provider: str, connection: object) -> dict:
        """Return the part of `connection` in the provider's secret fields; empty when it is no object."""
        if not isinstance(connection, dict):
            return {}
        secret_fields = _secret_fields(self._schemas.connection_schema(kind, provider))
        return {name: value for name, value in connection.items() if name in secret_fields}

    def parameter_problems(
        self, kind: ModelKind, provider: str, model_name: str, parameters: object
    ) -> list[str]:
        """Return one `name: reason` line per setting the model does not accept; empty when all fit.

        Names a value outside the model's range, a choice the model does not offer and a
        setting the model does not take.
        """
        return _reason_lines(
            _errors(self._schemas.parameters_schema(kind, provider, model_name), parameters)
        )

    def allowed_parameters(
        self, kind: ModelKind, provider: str, model_name: str, parameters: dict
    ) -> dict:
        """Return `parameters` fitted to what the catalog allows for the model.

        For values a create path chose itself, not a user's (quickstart's overrides): leaves
        out "not set" settings, settings the model does not take and a choice the model
        does not offer; a number outside the model's range becomes the nearest limit. A run
        never fits a stored config; it refuses one `parameter_problems` names.
        """
        properties = self._schemas.parameters_schema(kind, provider, model_name)["properties"]
        allowed = {}
        for name, value in parameters.items():
            fragment = properties.get(name)
            if fragment is None or value is None:
                continue
            if "enum" in fragment:
                if value in fragment["enum"]:
                    allowed[name] = value
                continue
            # bool is an int in Python, but a toggle has no range to fit.
            if isinstance(value, int | float) and not isinstance(value, bool):
                if "maximum" in fragment:
                    value = min(value, fragment["maximum"])
                if "minimum" in fragment:
                    value = max(value, fragment["minimum"])
            allowed[name] = value
        return allowed

    def drop_unsupported(
        self, kind: ModelKind, provider: str, model_name: str, parameters: dict
    ) -> dict:
        """Return `parameters` without the settings the model does not take; values are kept as they are.

        A model the catalog does not know keeps every setting: which ones it takes is
        unknown, so a user decides (`parameter_problems` names the unsupported ones).
        """
        if self._repository.model(kind, provider, model_name) is None:
            return parameters
        names = self._repository.parameter_names(kind, provider, model_name)
        return {name: value for name, value in parameters.items() if name in names}

    def drop_undeclared_connection_fields(
        self, kind: ModelKind, provider: str, connection: dict
    ) -> dict:
        """Return `connection` without the fields the provider does not declare; values are kept as they are."""
        declared = self._schemas.connection_schema(kind, provider)["properties"]
        return {name: value for name, value in connection.items() if name in declared}

    def _connection_errors(
        self, kind: ModelKind, provider: str, connection: object
    ) -> dict[str, list[str]] | list[str]:
        schema = self._schemas.connection_schema(kind, provider)
        errors = _connection_field_errors(kind, schema, connection)
        if isinstance(errors, dict):
            for field, messages in _misplaced_marker_errors(
                connection, _secret_fields(schema)
            ).items():
                errors.setdefault(field, []).extend(messages)
        return errors


def _raise_errors(
    parameter_errors: dict[str, list[str]] | list[str],
    connection_errors: dict[str, list[str]] | list[str],
) -> None:
    detail = {
        key: errors
        for key, errors in (("parameters", parameter_errors), ("connection", connection_errors))
        if errors
    }
    if detail:
        raise ConfigValidationError(detail)


def _errors(schema: dict, value: object) -> dict[str, list[str]] | list[str]:
    """Return the messages for each key of `value` the schema rejects; a list when it is no object."""
    if not isinstance(value, dict):
        return [_NOT_AN_OBJECT]
    errors = defaultdict(list)
    # Errors on the object itself (unknown and missing keys) name no key, so those two
    # are listed from the schema instead.
    for error in Draft202012Validator(schema).iter_errors(value):
        if error.absolute_path:
            name = str(error.absolute_path[0])
            secret = schema["properties"].get(name, {}).get("x-widget") == "secret"
            errors[name].append(_SECRET_FIELD if secret else error.message)
    for name in sorted(value.keys() - schema["properties"].keys()):
        errors[name].append(_UNKNOWN_KEY)
    for name in schema.get("required", ()):
        if name not in value:
            errors[name].append(_REQUIRED)
    return dict(errors)


def _connection_field_errors(
    kind: ModelKind, schema: dict, connection: object
) -> dict[str, list[str]] | list[str]:
    """Return `_errors` of `connection`, with the base URL rule of a `DECISION` config.

    Security control: LiteLLM also takes an AWS ARN as Strands Decider's base URL and then
    signs the request with this server's own AWS credentials, so only an http(s) address
    may be stored or run.
    """
    errors = _errors(schema, connection)
    if kind != ModelKind.DECISION or not isinstance(errors, dict):
        return errors
    base_url = connection.get(BASE_URL_FIELD)
    if base_url in (None, "") and BASE_URL_FIELD in schema.get("required", ()):
        errors[BASE_URL_FIELD] = [_REQUIRED]
    elif isinstance(base_url, str) and base_url and not _HTTP_URL_START.match(base_url):
        errors[BASE_URL_FIELD] = [_NOT_HTTP]
    return errors


def _reason_lines(errors: dict[str, list[str]] | list[str]) -> list[str]:
    if isinstance(errors, list):
        return errors
    return [f"{name}: {message}" for name, messages in errors.items() for message in messages]


def _secret_fields(connection_schema: dict) -> set[str]:
    return {
        name
        for name, fragment in connection_schema["properties"].items()
        if fragment.get("x-widget") == "secret"
    }


def _misplaced_marker_errors(connection: dict, secret_fields: set[str]) -> dict[str, list[str]]:
    """Return an error for each field of `connection` holding a marker outside a secret field.

    The run resolves a marker wherever it sits in `connection`, so such a marker would put
    the secret's value into an endpoint or a plain argument.
    """
    return {
        field: [_MARKER_OUTSIDE_SECRET_FIELD]
        for field, value in connection.items()
        if field not in secret_fields and extract_secret_marker_names({field: value})
    }
