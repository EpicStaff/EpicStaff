"""What each kind of export job exports, who may start it, and what its archive holds.

Every export runs as a background job that produces a `.zip` (`TransferJobRunner`).
One `ExportJobDefinition` per `TransferJob.MainEntity` says how the job is checked,
scoped, named and written. The app that owns the entity registers its definition
from its `AppConfig.ready()`. Adding an exportable entity:

1. Add its value to `TransferJob.MainEntity` (and a migration for the choices).
2. Write an `ExportJobDefinition` in the owner app (an `EnvelopeExportDefinition` when
   the archive is the plain `export.json` envelope) and register it with
   `register_export_definition` from the owner's `ready()`.
3. Give its viewset `ExportJobActionMixin` with `export_job_main_entity` and, when
   the `export-jobs` body holds more than `ids`, `export_job_request_serializer_class`
   (whose validated data `build_request` reads). Map `export_jobs` to the
   definition's `permission` in its `rbac_action_map`, gated on the resource type
   `resource_type_for` names.
4. The job also needs `permission` on each item it exports (`_assert_may_export`). An
   `EnvelopeExportDefinition` of a model with own rules finds its kind by itself; any
   other definition sets `_entity_permission_kind`, and `_entity_permission_path` when
   its rows follow another item (a session its flow).

This module is serializer-free: request bodies are validated by the viewset, and
a definition only reads their validated data.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.registry import kind_for, kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission, ResourceType

from import_export.enums import EntityType
from import_export.export_exclusions import ExcludedEntity
from import_export.export_format_strategies import ArchiveExportFormatStrategy
from import_export.models import TransferJob
from import_export.permissions import ExportAccessPolicy
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService


class TransferJobError(Exception):
    """A failure the job's creator may be told about, as `{code, message}`."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class TransferLane(StrEnum):
    """Which consumer runs a job: heavy jobs never hold up light ones."""

    HEAVY = "heavy"
    LIGHT = "light"


@dataclass(frozen=True)
class ExportArtifact:
    """An export written to a temporary zip that the caller owns and deletes."""

    path: str
    # The name the download is called by, before its prefix and date.
    base_name: str
    excluded: list[ExcludedEntity] = field(default_factory=list)


class ExportJobDefinition(ABC):
    """How one main entity is exported as a job.

    A job's request names the items `selected_items` must find, all of them, both when
    the job is started and again when it runs. They are its `ids`, unless the definition
    overrides `selected_items`, `build_request` and `item_count`.
    """

    main_entity: TransferJob.MainEntity
    # Start of the archive's file name, e.g. `flow` in `flow_support_2026-01-01.zip`.
    file_prefix: str
    # The resource type of a definition whose right does not depend on the job's
    # request; read only through `resource_type_for`.
    resource_type: ResourceType
    # The right a caller needs, on `resource_type_for`, to start the job and to download it.
    permission: Permission = Permission.EXPORT
    lane: TransferLane = TransferLane.LIGHT
    # How the job list names a job of several items: "3 <plural_label>".
    plural_label: str

    # The kind of item (`EntityPermissionKind.code`) whose `permission` the job needs on
    # each item it exports, and the path from a selected row to that item ("pk" for the
    # row itself). No kind: the resource type alone decides.
    _entity_permission_kind: str | None = None
    _entity_permission_path: str = "pk"

    def resource_type_for(self, request: dict) -> ResourceType:
        """The resource type on which starting, running and downloading the job need `permission`.

        Args:
            request: The job's stored request (`build_request`).
        """
        return self.resource_type

    @abstractmethod
    def scoped_queryset(self, *, user: AbstractBaseUser, org_id: int) -> QuerySet:
        """Every item of this entity `user` may export from `org_id`."""

    def selected_items(self, *, user: AbstractBaseUser, org_id: int, request: dict) -> QuerySet:
        """The items of the job's `request` that `user` may export from `org_id`.

        The job is started, and run, only when this finds `item_count` items.
        """
        return self.scoped_queryset(user=user, org_id=org_id).filter(pk__in=request["ids"])

    def _assert_may_export(
        self,
        selected: QuerySet,
        *,
        request: dict,
        entity_permissions: EntityPermissionResolver,
        not_found: Exception,
    ) -> None:
        """Require `permission` on every item the selected rows export, by the caller's own rules.

        A query for the items' ids and one for the check: none per item. An item the
        caller cannot view answers like a missing one, before anything else. A shared
        built-in item takes no rule: the resource-type gate the job passed decides for it.

        Args:
            request: The job's request `selected` was read for.
            entity_permissions: The caller's, in the job's organization.

        Raises:
            not_found: An item is one the caller cannot view.
            EntityPermissionDeniedError: Every item is viewable and some lack `permission`.
        """
        if self._entity_permission_kind is None:
            return
        path = self._entity_permission_path
        owner = "org" if path == "pk" else f"{path}__org"
        item_ids = (
            selected.filter(**{f"{owner}__isnull": False})
            .order_by()
            .values_list(path, flat=True)
            .distinct()
        )
        entity_permissions.assert_can(
            kind_for(self._entity_permission_kind),
            list(item_ids),
            self.permission,
            not_found=not_found,
        )

    def item_count(self, request: dict) -> int:
        """How many distinct items the job's `request` names."""
        return len(set(request["ids"]))

    def build_request(self, validated_data: dict) -> dict:
        """The job's stored request, from the validated body of its `export-jobs` action."""
        return {"ids": list(validated_data["ids"])}

    def display_name(self, selected: QuerySet, request: dict) -> str:
        """The name the job list shows: the item's own name, or how many items there are.

        Args:
            selected: The requested items, already checked to all be found.
        """
        count = self.item_count(request)
        if count == 1:
            return self.item_name(selected.get())
        return f"{count} {self.plural_label}"

    @abstractmethod
    def item_name(self, instance) -> str:
        """The name of one exported item."""

    @abstractmethod
    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        """Write the job's archive into a temporary zip.

        Args:
            selected: The requested items, already checked to all be found.
            policy: What the job's creator may bundle, read once for the job's checks.

        Raises:
            TransferJobError: Something requested can no longer be exported.
        """

    def base_name(self, selected: QuerySet, request: dict) -> str:
        count = self.item_count(request)
        return self.item_name(selected.get()) if count == 1 else f"bulk_{count}"


class EnvelopeExportDefinition(ExportJobDefinition):
    """An export whose archive holds the `export.json` envelope (and any collection files).

    The archive imports again as it is: through an import job for flows, agents
    and collections, through the synchronous `import/` of the others. The right it needs
    is `permission` on the resource type of the entity's strategy (`resource_type`).
    """

    def __init__(
        self,
        *,
        entity_type: EntityType,
        model: type[Model],
        file_prefix: str,
        plural_label: str,
        scope: Callable[[AbstractBaseUser, int], Q],
        lane: TransferLane = TransferLane.LIGHT,
        permission: Permission = Permission.EXPORT,
        carries_knowledge_flag: bool = False,
    ):
        self.entity_type = entity_type
        self._model = model
        self.main_entity = TransferJob.MainEntity(entity_type.value)
        self.file_prefix = file_prefix
        self.plural_label = plural_label
        self._scope = scope
        self.lane = lane
        self.permission = permission
        self._carries_knowledge_flag = carries_knowledge_flag

    @property
    def _entity_permission_kind(self) -> str | None:
        # Looked up on use: the definitions are built at import, before the app registry
        # may answer for a model.
        kind = kind_for_model(self._model)
        return kind.code if kind is not None else None

    def resource_type_for(self, request: dict) -> ResourceType:
        return entity_registry.get_strategy(self.entity_type).resource_type

    def scoped_queryset(self, *, user: AbstractBaseUser, org_id: int) -> QuerySet:
        return self._model.objects.filter(self._scope(user, org_id))

    def build_request(self, validated_data: dict) -> dict:
        request = super().build_request(validated_data)
        if self._carries_knowledge_flag:
            request["include_knowledge"] = validated_data["include_knowledge"]
        return request

    def item_name(self, instance) -> str:
        strategy = entity_registry.get_strategy(self.entity_type)
        name = strategy.get_preview_data(instance)["name"]
        # A custom library no build has named yet has no name; the job list then
        # names the job by what it exports.
        return "" if name is None else str(name)

    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        result = ExportService(entity_registry).export_entities(
            self.entity_type,
            list(job.request["ids"]),
            org_id=org_id,
            policy=policy,
            include_knowledge=job.request.get("include_knowledge", False),
        )
        return ExportArtifact(
            path=ArchiveExportFormatStrategy().render_to_file(result),
            base_name=self.base_name(selected, job.request),
            excluded=result.excluded,
        )


def in_org(user: AbstractBaseUser, org_id: int) -> Q:
    """The scope of an entity whose rows each belong to one organization."""
    return Q(org_id=org_id)


_EXPORT_JOB_DEFINITIONS: dict[str, ExportJobDefinition] = {}


def register_export_definition(main_entity: str, definition: ExportJobDefinition) -> None:
    """Make `definition` the way exports of `main_entity` (a `TransferJob.MainEntity` value) run.

    Called from the owner app's `ready()`; definitions are read only per request or job.

    Raises:
        ValueError: `main_entity` already has a definition.
    """
    if main_entity in _EXPORT_JOB_DEFINITIONS:
        raise ValueError(f"An export definition for {main_entity} is already registered.")
    _EXPORT_JOB_DEFINITIONS[main_entity] = definition


def export_definition(main_entity: str) -> ExportJobDefinition:
    """The definition of exports of `main_entity` (a `TransferJob.MainEntity` value)."""
    return _EXPORT_JOB_DEFINITIONS[main_entity]
