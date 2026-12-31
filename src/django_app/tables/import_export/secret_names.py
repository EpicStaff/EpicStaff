"""The secret names an import file gives, read straight from the file.

A file names secrets in three ways:

- declared by code: each code object (`python_code`, and a classification decision table
  node's `pre_python_code` and `post_python_code`) may carry `secret_names`, the names of
  the secrets it may read. The import binds the saved code to them;
- linked by foreign key: a model config's API key, an MCP tool's or webhook trigger's auth
  and a Telegram trigger node's bot key travel as the name of their secret
  (`LinkedSecretsStrategy`). The import links the secret to the entity it creates;
- in an `epicstaff_secret(<name>)` marker, in the text of a model config's headers or
  connection, or of the settings a surface gives a python tool. The import stores that text
  as it is and binds nothing, but the secret has to exist.

The secrets:USE gate, the import review and the import itself all read the names here, so
they agree on what a file names. The names are read from the entries as the file has them:
a name counts even if the import later drops the field or the connection holding it. Which
of them an import decides is `names_given_to_created`'s and `marked_secret_names`' answer.

The file is untrusted: a value of the wrong shape names nothing, never raises.
"""

from collections.abc import Iterable, Iterator

from agents.import_export.constants import OWNED_SURFACE_ENTRIES_KEY
from import_export.constants import SECRET_NAMES_KEY
from import_export.enums import EntityType
from import_export.preparation import (
    leave_out_entries_not_imported,
    leave_out_skipped_entities,
)
from import_export.registry import entity_registry

from tables.import_export.linked_secrets import LinkedSecretsStrategy
from tables.services.secrets.declaration_binder import SecretBindingOwner
from tables.services.secrets.secret_resolver import extract_secret_marker_names

PYTHON_CODE_FIELDS = ("python_code", "pre_python_code", "post_python_code")

# The fields of a model config whose values may hold markers.
_CONFIG_MARKER_FIELDS = {
    EntityType.LLM_CONFIG: ("extra_headers", "connection"),
    EntityType.EMBEDDING_CONFIG: ("extra_headers", "connection"),
    EntityType.DECISION_CONFIG: ("connection",),
}
_INLINE_SURFACE_NODE_TYPES = (EntityType.AGENT_NODE, EntityType.TASK_NODE)


def declared_secret_names(entry: dict) -> list[str]:
    """Return the sorted names every code object of one file entry declares, joined.

    The import services run this only after the shape check has refused a malformed code
    object or name list, so there it misses nothing.
    """
    names: set[str] = set()
    for field in PYTHON_CODE_FIELDS:
        names.update(code_secret_names(entry.get(field)))
    return sorted(names)


def code_secret_names(python_code) -> list[str]:
    """Return the sorted, distinct names one code object of the file declares.

    Anything but a code object holding a list of strings declares nothing.
    """
    if not isinstance(python_code, dict):
        return []
    secret_names = python_code.get(SECRET_NAMES_KEY)
    if isinstance(secret_names, list) and all(isinstance(name, str) for name in secret_names):
        return sorted(set(secret_names))
    return []


def names_given_to_created(entity_type: str | None, entry: dict) -> list[str]:
    """Return the sorted names an import decides only when it creates the entry.

    Those its code declares and those of the secrets it links. A reused entity keeps its own.
    """
    strategy = _linking_strategy(entity_type)
    linked_names = strategy.used_secret_names(entry).values() if strategy is not None else ()
    return sorted({*declared_secret_names(entry), *linked_names})


def names_used_when_created(entity_type: str | None, entry: dict) -> list[str]:
    """Return the sorted names of the secrets the entity an import creates from `entry` uses.

    What the review shows of the entry: `names_given_to_created` and those in its markers.
    """
    return sorted({*names_given_to_created(entity_type, entry), *_marked_names(entity_type, entry)})


def entry_secret_names(entity_type: str | None, entry: dict) -> list[str]:
    """Return the sorted names one file entry gives in any way, used by the import or not."""
    strategy = _linking_strategy(entity_type)
    linked_names = strategy.named_secrets(entry).values() if strategy is not None else ()
    return sorted(
        {*declared_secret_names(entry), *linked_names, *_marked_names(entity_type, entry)}
    )


def _marked_names(entity_type: str | None, entry: dict) -> set[str]:
    return {name for _, names in marked_secret_names([(entity_type, entry)]) for name in names}


def marked_secret_names(
    entries: Iterable[tuple[str | None, dict]],
) -> Iterator[tuple[SecretBindingOwner, list[str]]]:
    """Yield every field of `entries` whose text holds secret markers, with the sorted names.

    The owner is the config, surface or node holding the marker, under its name in the
    file. The tool connections of one surface are one field, `settings`. An agent's owned
    surfaces are read under the agent, where the import's preparation puts them
    (`nest_owned_surface_entries`); a file as uploaded lists them as Surface entries.

    Args:
        entries: `(entity_type, entry)` pairs, as `export_entries` yields them.
    """
    for entity_type, entry in entries:
        for owner, values in _marker_fields(entity_type, entry):
            names = {name for value in values for name in extract_secret_marker_names(value)}
            if names:
                yield owner, sorted(names)


def export_entries(export_data: dict) -> Iterator[tuple[str | None, dict]]:
    """Yield `(entity_type, entry)` for every entry of a shape-checked export file.

    A flow is followed by its nodes, each under its own `node_type`.
    """
    for entity_type in EntityType:
        for entry in export_data.get(entity_type, []):
            yield entity_type, entry
            if entity_type == EntityType.GRAPH:
                for node in entry.get("nodes", []):
                    yield node.get("node_type"), node


def names_a_secret(export_data: dict) -> bool:
    """Return whether any entry of a shape-checked export file names a secret."""
    return any(
        entry_secret_names(entity_type, entry) for entity_type, entry in export_entries(export_data)
    )


def importable_secret_names(export_data: dict) -> list[str]:
    """Return the sorted, distinct names an import of a shape-checked file may decide anywhere.

    Read from the file alone, so it tells nothing about an organization: it leaves out only
    what no import takes (`leave_out_skipped_entities`), and a reused entity's names count.
    """
    imported_data, _ = leave_out_skipped_entities(export_data, entity_registry)
    return sorted(
        {
            name
            for entity_type, entry in export_entries(imported_data)
            for name in names_used_when_created(entity_type, entry)
        }
    )


def imported_data_naming_secrets(export_data: dict, *, organization_id: int | None) -> dict:
    """Return what an import would take from an uploaded file, or `{}` when it names no secret.

    For the checks outside the import itself, on a shape-checked file nobody prepared: the
    check before an import job and the import review. Leaves out what an import into
    `organization_id` leaves out (`leave_out_entries_not_imported`), so a name only such an
    entry gives does not count.

    Returns:
        The file without those entries, which may name no secret any more. `{}` when the file
        names none at all, which queries nothing.
    """
    if not names_a_secret(export_data):
        return {}
    imported_data, _ = leave_out_entries_not_imported(
        export_data, entity_registry, organization_id=organization_id
    )
    return imported_data


def _linking_strategy(entity_type: str | None) -> LinkedSecretsStrategy | None:
    """Return the strategy of `entity_type` when its entities link secrets by foreign key."""
    # A flow's node gives its type itself, so it may be anything, unhashable values too.
    if not isinstance(entity_type, str) or not entity_registry.has_strategy(entity_type):
        return None
    strategy = entity_registry.get_strategy(entity_type)
    return strategy if isinstance(strategy, LinkedSecretsStrategy) else None


def _marker_fields(
    entity_type: str | None, entry: dict
) -> Iterator[tuple[SecretBindingOwner, list]]:
    """Yield every field of `entry` that may hold markers, with the values that may hold them."""
    # A flow's node gives its type itself, so it may be anything, unhashable values too.
    if not isinstance(entity_type, str):
        return
    if entity_type in _CONFIG_MARKER_FIELDS:
        for field in _CONFIG_MARKER_FIELDS[entity_type]:
            yield _owner(entity_type, entry.get("custom_name"), field), [entry.get(field)]
    elif entity_type == EntityType.SURFACE:
        yield _owner(entity_type, entry.get("name"), "settings"), _connection_settings(entry)
    elif entity_type in _INLINE_SURFACE_NODE_TYPES:
        yield (
            _owner(entity_type, entry.get("node_name"), "settings"),
            _connection_settings(entry.get("inline_surface")),
        )
    elif entity_type == EntityType.AGENT_DEFINITION:
        for surface_entry in _objects(entry.get(OWNED_SURFACE_ENTRIES_KEY)):
            yield from _marker_fields(EntityType.SURFACE, surface_entry)


def _owner(entity_type: str, name, field: str) -> SecretBindingOwner:
    return SecretBindingOwner(
        entity_type=str(entity_type), name=None if name is None else str(name), field=field
    )


def _connection_settings(surface) -> list:
    """Return the settings of every python tool connection of a surface, inline or not."""
    tools = surface.get("tools") if isinstance(surface, dict) else None
    connections = tools.get(EntityType.PYTHON_CODE_TOOL) if isinstance(tools, dict) else None
    return [connection.get("settings") for connection in _objects(connections)]


def _objects(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
