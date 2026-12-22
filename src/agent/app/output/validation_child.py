"""Validate model output against an output_schema; run as a script in a child process.

The schema is written by an org member: its ``pattern`` and ``patternProperties``
run on model output through ``re``, which has no timeout and holds the GIL, so a
catastrophic-backtracking pattern can run for hours. Only a separate process that
the agent can kill bounds that; ``app.output.validation_worker`` starts this file
as one per validation.

NOTE: this file is run by path, so it must not import anything from ``app``:
importing ``app`` runs ``app/__init__.py``, which loads litellm and the whole
runtime. The child imports only jsonschema and referencing, so it starts cheaply.

Protocol: once its imports are done the child writes ``ready`` and a newline to
stdout, so the parent's timeout covers validation and not interpreter start-up.
stdin is then the JSON ``[obj, schema]``; the rest of stdout is the JSON
``["outcome", ok, parsed, error, repaired]`` or ``["unusable_schema", message]``.
"""

from __future__ import annotations

import json
import sys

from jsonschema.exceptions import SchemaError, best_match
from jsonschema.validators import validator_for
from referencing import Registry
from referencing.exceptions import Unresolvable

READY = "ready"
OUTCOME = "outcome"
UNUSABLE_SCHEMA = "unusable_schema"

# The stack limit is reached either by a schema whose $ref loops or by very deep
# output; telling the two apart is not worth the fragility, so both end the run.
NESTED_TOO_DEEPLY = "output_schema or output is nested too deeply (e.g. a $ref that loops)"


class UnusableSchemaError(Exception):
    """The schema cannot be used to validate the output; the message says why."""


def validate_against_schema(obj, schema: dict) -> tuple[bool, object, str | None, bool]:
    """Validate ``obj``; return ``(ok, parsed, error, repaired)``.

    Same steps as ``jsonschema.validate``. When ``obj`` fails, a copy with
    JSON-encoded objects and arrays decoded is tried once (``repaired``).
    ``$ref`` resolves only inside the schema: the empty registry never
    retrieves a remote document.

    Raises:
        UnusableSchemaError: The schema is meta-invalid or has a ``$ref`` that
            is not local, or the schema or output is nested too deeply to
            check (including a ``$ref`` that loops).
    """
    validator_class = validator_for(schema)
    try:
        validator_class.check_schema(schema)
    except SchemaError as error:
        raise UnusableSchemaError(
            f"output_schema is not a valid JSON Schema: {error.message}"
        ) from error
    except RecursionError:
        raise UnusableSchemaError(NESTED_TOO_DEEPLY) from None

    validator = validator_class(schema, registry=Registry())
    try:
        error = best_match(validator.iter_errors(obj))
        if error is None:
            return True, obj, None, False

        repaired = _decode_stringified_containers(obj, schema)
        if repaired != obj and validator.is_valid(repaired):
            return True, repaired, None, True
    except Unresolvable as unresolvable:
        raise UnusableSchemaError(
            f"output_schema $ref {unresolvable.ref!r} cannot be resolved; "
            "only local references (#/...) are supported"
        ) from unresolvable
    except RecursionError:
        raise UnusableSchemaError(NESTED_TOO_DEEPLY) from None

    return False, None, error.message, False


def _decode_stringified_containers(value, schema):
    """Return a copy of ``value`` with JSON-encoded objects and arrays decoded.

    Some models occasionally send a nested object or array as a JSON string
    (``{"metadata": '{"a": 1}'}``). A string is decoded only where the schema
    expects an object or array and does not accept a string, and only when it
    decodes to the expected container. Walks ``properties`` and ``items``;
    ``$ref``, ``anyOf``/``oneOf`` and ``additionalProperties`` are left untouched.
    """
    if not isinstance(schema, dict):
        return value

    declared = schema.get("type")
    types = {declared} if isinstance(declared, str) else set(declared or ())

    if isinstance(value, str) and "string" not in types and types & {"object", "array"}:
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return value

        decoded_expected_container = (isinstance(decoded, dict) and "object" in types) or (
            isinstance(decoded, list) and "array" in types
        )
        if not decoded_expected_container:
            return value

        value = decoded

    if isinstance(value, dict) and "object" in types:
        properties = schema.get("properties", {})
        return {
            key: _decode_stringified_containers(item, properties.get(key))
            for key, item in value.items()
        }

    if isinstance(value, list) and "array" in types:
        return [_decode_stringified_containers(item, schema.get("items")) for item in value]

    return value


def main() -> None:
    print(READY, flush=True)
    obj, schema = json.load(sys.stdin)
    try:
        result = [OUTCOME, *validate_against_schema(obj, schema)]
    except UnusableSchemaError as error:
        result = [UNUSABLE_SCHEMA, str(error)]
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
