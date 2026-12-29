from collections.abc import Iterable, Iterator

from django.conf import settings
from rbac.models import Organization
from rest_framework.exceptions import ValidationError
from utils.exception_handler import UNLABELLED_ERROR_KEYS

from import_export.constants import NODE_ENTITY_TYPES_IN_ORDER
from import_export.enums import EntityType


def raised_error_code(detail) -> str | None:
    """The code a `ValidationError(message, code=...)` was raised with.

    None for any other detail: field errors, several messages, or DRF's own `invalid`.
    """
    if isinstance(detail, list) and len(detail) == 1:
        code = getattr(detail[0], "code", None)
        if code and code != ValidationError.default_code:
            return code
    return None


def flatten_error_detail(detail) -> str:
    """Render DRF's nested error detail as one line of text, for a transfer job's message.

    A job reports one `{code, message}`, not the error items an HTTP answer lists, so
    each message is prefixed with the field it is about.
    """
    if isinstance(detail, dict):
        return "; ".join(
            flatten_error_detail(value)
            if key in UNLABELLED_ERROR_KEYS
            else f"{key}: {flatten_error_detail(value)}"
            for key, value in detail.items()
        )

    if isinstance(detail, (list, tuple)):
        return "; ".join(flatten_error_detail(item) for item in detail)

    return str(detail)


def create_filters(data: dict, field_names: Iterable[str]) -> tuple[dict, dict]:
    """Return a reuse lookup's equality and isnull filters for the `field_names` in `data`.

    Only `field_names` become filter keywords; the import file's other keys are
    ignored. `data` comes from an untrusted file, and any key of it that reached the
    ORM would be a lookup path of the file's choosing -- one that crosses relations
    (`llm_configs__connection__base_url__startswith`) into another organization's
    rows, answered by whether the entry was reused or created. So the caller names
    the model fields it compares, never the file. Names absent from `data` are left out.
    """
    filters, null_filters = {}, {}

    for field_name in field_names:
        if field_name not in data:
            continue
        value = data[field_name]
        if value is None:
            null_filters[f"{field_name}__isnull"] = True
        else:
            filters[field_name] = value

    return filters, null_filters


def exported_nodes(data: dict) -> Iterator[tuple[str | None, dict]]:
    """Yield `(node_type, node)` for every node entry of an export file, for in-place edits.

    A full export nests its nodes in each `Flow` entry, each tagged with `node_type`. A
    partial export (nodes copied out of a flow) has no `Flow`: it lists the nodes at the
    top level under their node type, untagged. Conversions that rewrite nodes read both,
    so a partial file is converted like a full one.
    """
    for graph in data.get(EntityType.GRAPH, []):
        for node in graph.get("nodes", []):
            yield node.get("node_type"), node
    for node_type in NODE_ENTITY_TYPES_IN_ORDER:
        for node in data.get(node_type, []):
            yield node_type, node


def resolve_import_organization(org_id: int | None) -> Organization | None:
    """
    Resolves the organization an imported entity should be stamped with.

    Prefers the active `org_id` passed into the import. Falls back to the
    default organization when no `org_id` is given (or it does not match an
    existing organization), anchoring on `is_default=True` first since that
    flag survives a rename, then on `name__iexact` against
    `settings.DEFAULT_ORGANIZATION_NAME` for orgs never flagged as default.
    Mirrors `SuperadminBootstrapService._get_or_create_default_org`. Never
    raises `Organization.DoesNotExist`.
    """
    if org_id is not None:
        organization = Organization.objects.filter(id=org_id).first()
        if organization is not None:
            return organization

    organization = Organization.objects.filter(is_default=True).first()
    if organization is not None:
        return organization

    return Organization.objects.filter(name__iexact=settings.DEFAULT_ORGANIZATION_NAME).first()


def import_values(serializer_class, data: dict, field_names) -> dict:
    """Return `data`'s values for `field_names` as the import serializer stores them.

    Each present value runs through its serializer field's run_validation
    (trimming text, coercing numbers), so a reuse lookup compares what
    create_entity would write. Only field-level validation runs, not the
    serializer's validate_<field> or validate(). Absent keys are left out.

    Raises:
        ValidationError: Keyed by field, for every value the field rejects.
    """
    serializer_fields = serializer_class().fields
    values = {}
    errors = {}
    for field_name in field_names:
        if field_name not in data:
            continue
        try:
            values[field_name] = serializer_fields[field_name].run_validation(data[field_name])
        except ValidationError as error:
            errors[field_name] = error.detail
    if errors:
        raise ValidationError(errors)
    return values


def compared_values(model, serializer_class, data: dict, field_names) -> dict:
    """Return the values a reuse lookup compares for `field_names`.

    The file's value as `import_values` stores it; for a key an older file
    lacks, the model default -- also what create_entity stores. Fields without a
    default are left out, since create's value for them is unknown.
    """
    values = import_values(serializer_class, data, field_names)
    for field_name in field_names:
        if field_name in values:
            continue
        field = model._meta.get_field(field_name)
        if field.has_default():
            values[field_name] = field.get_default()
    return values
