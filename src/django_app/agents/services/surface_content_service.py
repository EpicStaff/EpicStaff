from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES, copied_field_values
from tables.services.machine_file_access.rows import _rows_of_items
from tables.services.secrets.secret_use_checks import check_new_connection_settings

from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import (
    AgentInlineSurfaceGraphBasicSearchConfig,
    AgentInlineSurfaceGraphDriftSearchConfig,
    AgentInlineSurfaceGraphGlobalSearchConfig,
    AgentInlineSurfaceGraphLocalSearchConfig,
    AgentInlineSurfaceKnowledge,
    AgentInlineSurfaceMcpTool,
    AgentInlineSurfaceNaiveSearchConfig,
    AgentInlineSurfacePythonTool,
    AgentInlineSurfaceStorageItem,
    InlineSurfaceGraphBasicSearchConfig,
    InlineSurfaceGraphDriftSearchConfig,
    InlineSurfaceGraphGlobalSearchConfig,
    InlineSurfaceGraphLocalSearchConfig,
    InlineSurfaceKnowledge,
    InlineSurfaceMcpTool,
    InlineSurfaceNaiveSearchConfig,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    StorageAccess,
    SurfaceGraphBasicSearchConfig,
    SurfaceGraphDriftSearchConfig,
    SurfaceGraphGlobalSearchConfig,
    SurfaceGraphLocalSearchConfig,
    SurfaceKnowledge,
    SurfaceMcpTool,
    SurfaceNaiveSearchConfig,
    SurfacePythonTool,
    SurfaceStorageItem,
)


@dataclass(frozen=True)
class SurfaceContentModels:
    """Bundles the content model set for one surface family (catalog or inline).

    `parent_field` is the FK/O2O name each content model uses to point back at
    its owning surface (e.g. "surface" or "inline_surface").
    """

    parent_field: str
    python_tool: type[models.Model]
    mcp_tool: type[models.Model]
    storage_item: type[models.Model]
    knowledge: type[models.Model]
    naive_config: type[models.Model]
    graph_basic_config: type[models.Model]
    graph_local_config: type[models.Model]
    graph_global_config: type[models.Model]
    graph_drift_config: type[models.Model]


CATALOG_SURFACE_CONTENT = SurfaceContentModels(
    parent_field="surface",
    python_tool=SurfacePythonTool,
    mcp_tool=SurfaceMcpTool,
    storage_item=SurfaceStorageItem,
    knowledge=SurfaceKnowledge,
    naive_config=SurfaceNaiveSearchConfig,
    graph_basic_config=SurfaceGraphBasicSearchConfig,
    graph_local_config=SurfaceGraphLocalSearchConfig,
    graph_global_config=SurfaceGraphGlobalSearchConfig,
    graph_drift_config=SurfaceGraphDriftSearchConfig,
)

INLINE_SURFACE_CONTENT = SurfaceContentModels(
    parent_field="inline_surface",
    python_tool=InlineSurfacePythonTool,
    mcp_tool=InlineSurfaceMcpTool,
    storage_item=InlineSurfaceStorageItem,
    knowledge=InlineSurfaceKnowledge,
    naive_config=InlineSurfaceNaiveSearchConfig,
    graph_basic_config=InlineSurfaceGraphBasicSearchConfig,
    graph_local_config=InlineSurfaceGraphLocalSearchConfig,
    graph_global_config=InlineSurfaceGraphGlobalSearchConfig,
    graph_drift_config=InlineSurfaceGraphDriftSearchConfig,
)

AGENT_INLINE_SURFACE_CONTENT = SurfaceContentModels(
    parent_field="agent_inline_surface",
    python_tool=AgentInlineSurfacePythonTool,
    mcp_tool=AgentInlineSurfaceMcpTool,
    storage_item=AgentInlineSurfaceStorageItem,
    knowledge=AgentInlineSurfaceKnowledge,
    naive_config=AgentInlineSurfaceNaiveSearchConfig,
    graph_basic_config=AgentInlineSurfaceGraphBasicSearchConfig,
    graph_local_config=AgentInlineSurfaceGraphLocalSearchConfig,
    graph_global_config=AgentInlineSurfaceGraphGlobalSearchConfig,
    graph_drift_config=AgentInlineSurfaceGraphDriftSearchConfig,
)


# SurfaceKnowledge's optional one-to-one search configs use the same
# related_name on every surface family; `content_attr` picks the matching model
# class off the SurfaceContentModels bundle.
_SEARCH_CONFIG_RELATED_NAMES = (
    ("naive_search_config", "naive_config"),
    ("graph_basic_search_config", "graph_basic_config"),
    ("graph_local_search_config", "graph_local_config"),
    ("graph_global_search_config", "graph_global_config"),
    ("graph_drift_search_config", "graph_drift_config"),
)
_SEARCH_CONFIG_NAMES = tuple(related_name for related_name, _ in _SEARCH_CONFIG_RELATED_NAMES)


class SurfaceContentService:
    """Sync or copy a surface's content rows (tools, storage items, knowledge).

    Parameterized by `SurfaceContentModels` so the same logic serves both the
    catalog `Surface` and the per-node `InlineSurface` families.
    """

    @staticmethod
    def copy_content(
        source_parent, new_parent, content: SurfaceContentModels, *, org_id, actor, file_access
    ) -> None:
        """Copy every live content row of `source_parent` onto `new_parent`.

        Tool and collection links are re-linked to the same rows, not cloned. Storage
        items pointing at a file outside `org_id` are skipped, so a copy never grants
        access to another organization's file, and each keeps only the flags the
        copier may hand out (`file_access`, the copy's `_FileAccessCopy`); with no
        `file_access` (a node's own surface copied into a flow, whose Flow files cap what
        it gives) each is copied as it is. A python tool
        connection is copied with its name, description and settings; the copy
        references the secrets its settings name, so `actor` is checked as for a new
        connection.

        Raises:
            SecretUseDeniedError: A copied connection's settings need secrets:USE that
                `actor` lacks. Raised before any python tool row is written; the caller
                runs the copy in one transaction, so earlier rows roll back.
        """
        source_owner = {content.parent_field: source_parent}
        new_owner = {content.parent_field: new_parent}

        python_tools = list(
            content.python_tool.objects.filter(**source_owner).select_related("python_tool")
        )
        check_new_connection_settings(
            actor,
            [{"python_tool": tool.python_tool, "settings": tool.settings} for tool in python_tools],
            ("python_tools",),
        )
        # Re-linked rows are passed by id, so no row is fetched just to copy its key.
        for tool in python_tools:
            content.python_tool.objects.create(
                python_tool_id=tool.python_tool_id,
                mode=tool.mode,
                name=tool.name,
                description=tool.description,
                settings=tool.settings,
                **new_owner,
            )

        for tool in content.mcp_tool.objects.filter(**source_owner):
            content.mcp_tool.objects.create(
                mcp_tool_id=tool.mcp_tool_id, mode=tool.mode, **new_owner
            )

        storage_items = list(
            content.storage_item.objects.filter(
                **source_owner, storage_file__org_id=org_id
            ).select_related("storage_file")
        )
        copied_rows = (
            list(
                zip(
                    (item.storage_file_id for item in storage_items),
                    _rows_of_items(storage_items),
                    strict=True,
                )
            )
            if file_access is None
            else file_access.rows_of(storage_items)
        )
        for storage_file_id, (_, _, can_list, can_view, can_edit, can_delete) in copied_rows:
            content.storage_item.objects.create(
                storage_file_id=storage_file_id,
                can_list=can_list,
                can_view=can_view,
                can_edit=can_edit,
                can_delete=can_delete,
                **new_owner,
            )

        search_config_names = [related_name for related_name, _ in _SEARCH_CONFIG_RELATED_NAMES]
        for knowledge in content.knowledge.objects.filter(**source_owner).select_related(
            *search_config_names
        ):
            new_knowledge = content.knowledge.objects.create(
                collection_id=knowledge.collection_id, **new_owner
            )
            SurfaceContentService._copy_knowledge_search_configs(knowledge, new_knowledge, content)

    @staticmethod
    def _entity_references(parents, content: SurfaceContentModels) -> dict[str, set[int]]:
        """Return the items with own rules the content of `parents` references, by kind code.

        What `copy_content` re-links for a copy of those surfaces; one query per kind.
        """
        owners = {f"{content.parent_field}__in": parents}
        return {
            kind_code: set(model.objects.filter(**owners).values_list(field, flat=True))
            for kind_code, model, field in (
                ("python_tool", content.python_tool, "python_tool_id"),
                ("mcp_tool", content.mcp_tool, "mcp_tool_id"),
                ("knowledge_source", content.knowledge, "collection_id"),
                ("file", content.storage_item, "storage_file_id"),
            )
        }

    @staticmethod
    def _copy_knowledge_search_configs(
        source_knowledge, new_knowledge, content: SurfaceContentModels
    ) -> None:
        for related_name, content_attr in _SEARCH_CONFIG_RELATED_NAMES:
            try:
                config = getattr(source_knowledge, related_name)
            except ObjectDoesNotExist:
                continue

            config_model = getattr(content, content_attr)
            values = copied_field_values(config, exclude={"surface_knowledge"})
            config_model.objects.create(surface_knowledge=new_knowledge, **values)

    @staticmethod
    def sync_python_tools(parent, items, content: SurfaceContentModels) -> None:
        """Make `parent`'s python tool connections match `items`.

        An item with an `id` updates that connection in place, an item without one
        creates a connection, and a connection whose id is not in `items` is deleted.
        The same tool may appear in several items.

        Raises:
            SurfaceValidationError: An `id` repeats or is not a connection of `parent`.
        """
        model = content.python_tool
        owner = {content.parent_field: parent}
        existing = {row.pk: row for row in model.objects.filter(**owner)}

        ids = [item["id"] for item in items if item.get("id") is not None]
        repeated_ids = sorted(
            {connection_id for connection_id in ids if ids.count(connection_id) > 1}
        )
        unknown_ids = sorted(set(ids) - existing.keys())
        errors = []
        if repeated_ids:
            errors.append(f"Repeated connection ids: {repeated_ids}")
        if unknown_ids:
            errors.append(f"Connection ids not on this surface: {unknown_ids}")
        if errors:
            raise SurfaceValidationError(detail={"python_tools": errors})

        kept_ids = set(ids)
        pairs = [
            (
                existing.get(item.get("id")),
                model(
                    **owner,
                    python_tool=item["python_tool"],
                    mode=item["mode"],
                    name=item.get("name", ""),
                    description=item.get("description", ""),
                    settings=item.get("settings", {}),
                ),
            )
            for item in items
        ]
        SurfaceContentService._save_rows(
            model, [row for pk, row in existing.items() if pk not in kept_ids], pairs
        )

    @staticmethod
    def sync_mcp_tools(parent, items, content: SurfaceContentModels) -> None:
        """Make `parent`'s MCP tool rows match `items`, one row per tool (see `_sync_rows`)."""
        SurfaceContentService._sync_rows(
            content.mcp_tool,
            {content.parent_field: parent},
            [{"mcp_tool": item["mcp_tool"], "mode": item["mode"]} for item in items],
            "mcp_tool",
        )

    @staticmethod
    def sync_storage_items(parent, items, content: SurfaceContentModels) -> None:
        """Make `parent`'s storage rows match `items`, one row per file (see `_sync_rows`).

        A permission missing from an item is `unset`, not the row's previous value.
        """
        SurfaceContentService._sync_rows(
            content.storage_item,
            {content.parent_field: parent},
            [
                {
                    "storage_file": item["storage_file"],
                    "can_list": item.get("can_list", StorageAccess.UNSET),
                    "can_view": item.get("can_view", StorageAccess.UNSET),
                    "can_edit": item.get("can_edit", StorageAccess.UNSET),
                    "can_delete": item.get("can_delete", StorageAccess.UNSET),
                }
                for item in items
            ],
            "storage_file",
        )

    @staticmethod
    def sync_knowledge(parent, items, content: SurfaceContentModels) -> None:
        """Make `parent`'s knowledge rows and their search configs match `items`.

        One row per collection (see `_sync_rows`). Each search config is synced the
        same way: a config missing from the item is deleted, a changed one is updated
        in place and a config field missing from its data gets the model default.
        """
        rows_by_collection = SurfaceContentService._sync_rows(
            content.knowledge,
            {content.parent_field: parent},
            [{"collection": item["collection"]} for item in items],
            "collection",
            select_related=_SEARCH_CONFIG_NAMES,
        )
        for item in items:
            knowledge = rows_by_collection[item["collection"].pk]
            for related_name, content_attr in _SEARCH_CONFIG_RELATED_NAMES:
                SurfaceContentService._sync_search_config(
                    knowledge,
                    related_name,
                    getattr(content, content_attr),
                    item.get(related_name),
                )

    @staticmethod
    def _sync_rows(
        model: type[models.Model],
        owner: dict,
        items: list[dict],
        key_field: str,
        *,
        select_related: tuple[str, ...] = (),
    ) -> dict:
        """Make `owner`'s rows of `model` match `items`, keyed by `key_field`.

        A row whose key is not in `items` is deleted, a row whose values differ is
        updated in place, an equal row is not written, and a new key gets a new row.
        A row therefore keeps its id across saves. Returns the rows by key pk.
        """
        key_attname = model._meta.get_field(key_field).attname
        existing = {
            getattr(row, key_attname): row
            for row in model.objects.filter(**owner).select_related(*select_related)
        }
        wanted = {}
        for item in items:
            candidate = model(**owner, **item)
            wanted[getattr(candidate, key_attname)] = candidate

        saved_rows = SurfaceContentService._save_rows(
            model,
            [row for key, row in existing.items() if key not in wanted],
            [(existing.get(key), candidate) for key, candidate in wanted.items()],
        )
        return dict(zip(wanted, saved_rows, strict=True))

    @staticmethod
    def _save_rows(model: type[models.Model], stale_rows: list, pairs: list[tuple]) -> list:
        """Delete `stale_rows`, then write each `(row, candidate)` pair.

        A pair with a `row` copies the candidate's values onto it and updates it only
        when they differ; a pair without one inserts the candidate. Returns the saved
        rows in pair order.
        """
        if stale_rows:
            model.objects.filter(pk__in=[row.pk for row in stale_rows]).delete()

        saved_rows = []
        changed = []
        created = []
        for row, candidate in pairs:
            if row is None:
                created.append(candidate)
                saved_rows.append(candidate)
                continue
            if _assign_changed_values(row, candidate):
                changed.append(row)
            saved_rows.append(row)

        if changed:
            model.objects.bulk_update(changed, fields=_content_field_names(model))
        if created:
            model.objects.bulk_create(created)
        return saved_rows

    @staticmethod
    def _sync_search_config(knowledge, related_name: str, config_model, data: dict | None) -> None:
        try:
            config = getattr(knowledge, related_name)
        except ObjectDoesNotExist:
            config = None

        if data is None:
            if config is not None:
                config.delete()
            return

        candidate = config_model(surface_knowledge=knowledge, **data)
        if config is None:
            candidate.save()
        elif _assign_changed_values(config, candidate):
            config.save()


def _content_field_names(model: type[models.Model]) -> list[str]:
    """Concrete non-pk field names of a content model, without the soft-delete state."""
    return [
        field.name
        for field in model._meta.concrete_fields
        if not field.primary_key and field.name not in SOFT_DELETE_FIELD_NAMES
    ]


def _assign_changed_values(row: models.Model, candidate: models.Model) -> bool:
    """Copy `candidate`'s content values onto `row`; return whether any differed.

    Compares by attname, so a foreign key is compared by id without loading the row.
    Both sides go through `to_python` first: a model default such as a float on a
    DecimalField must equal the Decimal the database returned.
    """
    changed = False
    for name in _content_field_names(type(row)):
        field = row._meta.get_field(name)
        value = getattr(candidate, field.attname)
        if field.to_python(getattr(row, field.attname)) != field.to_python(value):
            setattr(row, field.attname, value)
            changed = True
    return changed
