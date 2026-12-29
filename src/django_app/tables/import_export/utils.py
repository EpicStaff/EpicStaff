import re
from collections import Counter
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING

from django.conf import settings
from django.db.models import Case, IntegerField, Q, QuerySet, Value, When
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import Organization
from rest_framework.exceptions import ValidationError
from utils.exception_handler import UNLABELLED_ERROR_KEYS

from tables.import_export.constants import OWNED_SURFACE_ENTRIES_KEY, SECRET_NAMES_KEY
from tables.import_export.enums import EntityType, NodeType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.serializers.python_tools import PythonCodeImportSerializer
from tables.models.label_models import Label

if TYPE_CHECKING:
    from tables.models import PythonCode
    from tables.services.secrets.declaration_binder import SecretBindingOwner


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


def clean_base_name(base_name: str) -> str:
    """Strips a trailing "#N" (or "# N") suffix from base_name, if present.

    Whitespace around the name is dropped, and so is whitespace before the "#"
    when the suffix is removed; a name that is only a suffix ("#2") is returned
    as is. Split at the last "#" rather than matched with a regex: a lazy base
    group followed by optional whitespace backtracks quadratically over a long
    run of inner spaces, and Python's `re` holds the GIL meanwhile, freezing
    every thread of the web worker.
    """
    name = base_name.strip()
    head, _hash_sign, number = name.rpartition("#")
    base = head.rstrip()
    # A base that spans lines ("A\nB #2") keeps its suffix, as names were always
    # parsed; newlines next to the "#" are still stripped. Without a "#", base is
    # "" and the name is kept.
    if base and "\n" not in base and number.lstrip().isdecimal():
        return base
    return name


def slug_base(name: str) -> str:
    """The name family of a slug: `name` without a trailing "-N" ("orders-2" → "orders").

    A restore locks this family, so "orders" (renamed to "orders-2") and a
    trigger already named "orders-2" can't both claim "orders-2" at once.
    """
    return re.sub(r"-\d+$", "", name.strip())


def ensure_unique_slug(
    base_name: str, existing_names: list[str], max_length: int | None = None
) -> str:
    """`base_name`, or the first free `base_name-N` (N from 2) when it's taken.

    For names that can't hold "#" (webhook paths, secret names), where
    ensure_unique_identifier's " #N" isn't allowed. The base is
    kept whole: "orders-2024" becomes "orders-2024-2", never "orders-2". With
    `max_length`, the base is shortened so the suffix still fits.
    """
    if base_name not in existing_names:
        return base_name
    taken = set(existing_names)
    number = 2
    while True:
        suffix = f"-{number}"
        base = base_name[: max_length - len(suffix)] if max_length else base_name
        if f"{base}{suffix}" not in taken:
            return f"{base}{suffix}"
        number += 1


def ensure_unique_identifier(base_name: str, existing_names: list[str]) -> str:
    """
    Creates new unique name from base_name using a trailing "#N" suffix.

    If base_name is already unique it is returned unchanged. Otherwise any
    existing "#N" (or "# N") suffix is stripped to get the base, and the lowest
    free number (starting at 2) is appended, e.g. "My Node" -> "My Node #2",
    "MyAgent #5" -> "MyAgent #2". A freed base name is never reused once a
    collision has occurred -- the result always carries a number, even if the
    plain base name itself is free.
    """
    if base_name not in existing_names:
        return base_name

    clean_base = clean_base_name(base_name)

    existing_numbers = set()
    pattern = re.compile(rf"^{re.escape(clean_base)}\s*#\s*(\d+)$")

    for name in existing_names:
        if name == clean_base:
            existing_numbers.add(1)
        else:
            match = pattern.match(name)
            if match:
                existing_numbers.add(int(match.group(1)))

    i = 2
    while i in existing_numbers:
        i += 1

    return f"{clean_base} #{i}"


def filter_by_name_or_renamed_copy(queryset: QuerySet, name: str | None) -> QuerySet:
    """Narrow `queryset` to rows named `name` or renamed from it by an earlier import.

    `create_entity` renames on a name collision via `ensure_unique_identifier`
    ("surf" -> "surf #2"), so a reuse lookup by the exact exported name never
    finds that copy again and every re-import mints the next number. Rows with
    the exact name sort first, then renamed copies newest first: the copy an
    earlier import of the same file created stays inside the bounded candidate
    window however many older copies exist. The order is deterministic --
    `ImportService` and `import_entity` each call `find_existing` and must agree.
    """
    if name is None:
        return queryset.none()

    renamed_copy_pattern = rf"^{re.escape(clean_base_name(name))}\s*#\s*\d+$"
    return (
        queryset.filter(Q(name=name) | Q(name__regex=renamed_copy_pattern))
        .annotate(
            is_renamed_copy=Case(
                When(name=name, then=Value(0)), default=Value(1), output_field=IntegerField()
            )
        )
        .order_by("is_renamed_copy", "-id")
    )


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


def nest_owned_surface_entries(export_data: dict) -> dict:
    """Return a copy of `export_data` with owned surfaces moved under their agent.

    Each AgentDefinition entry gets `OWNED_SURFACE_ENTRIES_KEY`: the Surface
    entries its `owned_surfaces` ids point at, which are removed from the
    top-level Surface list. Owned surfaces are then matched and created
    together with their agent, so an owned surface is never reused as a shared
    one or as another agent's. Ids without a Surface entry are dropped, and a
    surface listed by several agents goes to the first. Surfaces no agent owns
    stay top-level. The input is not modified; any value of the key in the file
    is overwritten.

    Raises:
        ValidationError: Two AgentDefinition entries share an id. An export never
            writes one twice, and which entry's owned surfaces win would be
            arbitrary.
    """
    agent_entries = export_data.get(EntityType.AGENT_DEFINITION, [])
    if not agent_entries:
        return export_data

    id_counts = Counter(agent_entry.get("id") for agent_entry in agent_entries)
    duplicate_ids = sorted(
        (agent_id for agent_id, count in id_counts.items() if count > 1), key=str
    )
    if duplicate_ids:
        raise ValidationError(
            {"detail": f"Import file lists AgentDefinition ids more than once: {duplicate_ids}."}
        )

    surface_entries_by_id = {
        entry["id"]: entry for entry in export_data.get(EntityType.SURFACE, [])
    }

    nested_agent_entries = []
    for agent_entry in agent_entries:
        owned_entries = [
            surface_entries_by_id.pop(surface_id)
            for surface_id in agent_entry.get("owned_surfaces", [])
            if surface_id in surface_entries_by_id
        ]
        nested_agent_entries.append({**agent_entry, OWNED_SURFACE_ENTRIES_KEY: owned_entries})

    nested_data = {**export_data, EntityType.AGENT_DEFINITION: nested_agent_entries}
    if EntityType.SURFACE in export_data:
        nested_data[EntityType.SURFACE] = list(surface_entries_by_id.values())
    return nested_data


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
    for node_type in NodeType:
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


def attach_labels(instance, id_mapper: IDMapper, label_ids: list, scope: str) -> None:
    """Attach previously-exported labels of `scope` to a freshly-imported instance.

    The ids map to labels the LabelStrategy matched or created in the importing org.
    An id with no Label entry in the file, or a label of another scope, is left off:
    both only come from a crafted file.
    """
    new_label_ids = [
        new_id
        for old_id in label_ids
        if (new_id := id_mapper.get_or_none(EntityType.LABEL, old_id)) is not None
    ]
    if new_label_ids:
        instance.labels.add(*Label.objects.filter(id__in=new_label_ids, scope=scope))


def python_code_venv_ids(*python_codes, org_id: int | None = None) -> set[int]:
    """The environments `python_codes` run in; empty for code on the default one.

    `None` entries are skipped, so a node whose pre/post code is unset can be passed
    straight in. With an `org_id` a binding is dropped unless it is that org's: rows
    reachable from an org's own entity can point at another tenant's environment (a
    built-in tool is one row shared by every organization), and the export must not
    carry its name or library list.
    """
    venv_ids = {
        python_code.venv_id
        for python_code in python_codes
        if python_code is not None and python_code.venv_id
    }
    if not venv_ids or org_id is None:
        return venv_ids
    return set(
        SandboxVenvBinding.objects.filter(pk__in=venv_ids, org_id=org_id).values_list(
            "pk", flat=True
        )
    )


def remap_python_code_venv(python_code_data: dict | None, id_mapper: IDMapper) -> dict | None:
    """Point exported python code at this system's venv binding, not the source's.

    The file carries the exporting system's binding pk, which means nothing here and
    could name another organization's environment -- the column is a real foreign key,
    so the database would accept it. Only an id the file also declares under `Venv`
    resolves, which leaves nothing else the code can be pointed at.

    Raises:
        ValueError: The code names a venv the file does not carry.
    """
    if not python_code_data or not python_code_data.get("venv"):
        return python_code_data
    return {
        **python_code_data,
        "venv": id_mapper.get(EntityType.VENV, python_code_data["venv"]),
    }


def create_imported_python_code(
    python_code_data: dict, id_mapper: IDMapper, *, owner: "SecretBindingOwner"
) -> "PythonCode":
    """Save one code object of the file and bind it to the secrets it names.

    The one way every import strategy stores a PythonCode, so every code site binds
    alike. The venv is remapped to this system's binding first (see
    `remap_python_code_venv`). The secrets are bound by `id_mapper.secret_binder`: an
    import's `SecretDeclarationBinder`, or `NoSecretBinding` where the caller re-links
    the code's secrets itself (a version restore).

    Raises:
        ValidationError: The code object is invalid.
        ValueError: The code names a venv the file does not carry.
        RuntimeError: `id_mapper` has no `secret_binder`: the caller forgot to choose
            one, and saving unbound code would silently drop the file's bindings.
    """
    secret_binder = id_mapper.secret_binder
    if secret_binder is None:
        raise RuntimeError(
            "IDMapper.secret_binder is not set: give the import a SecretDeclarationBinder, "
            "or NoSecretBinding when the caller re-links the code's secrets itself."
        )
    serializer = PythonCodeImportSerializer(
        data=remap_python_code_venv(python_code_data, id_mapper)
    )
    serializer.is_valid(raise_exception=True)
    python_code = serializer.save()
    secret_binder.bind(
        python_code, serializer.validated_data.get(SECRET_NAMES_KEY, []), owner=owner
    )
    return python_code
