import hashlib
import json
import time
from abc import abstractmethod
from collections.abc import Mapping
from enum import Enum
from typing import TYPE_CHECKING, ClassVar, Self
from uuid import UUID, uuid4

from django.apps import apps
from django.contrib.postgres.functions import RandomUUID
from django.db import connection, models, router, transaction
from django.db.models import Func, Value
from django.db.models.deletion import Collector
from django.utils import timezone
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from rbac.models.author import AuthorModel
from rbac.models.last_edit import LastEditTrackedModel

if TYPE_CHECKING:
    # see NodeIdentityMixin.active_node_uuids()
    from tables.models.graph_models import Graph


class AbstractDefaultFillableModel(models.Model):
    """
    Abstract class that provides a method to fill missing fields with defaults
    from the default configuration model.
    """

    class Meta:
        abstract = True

    @abstractmethod
    def get_default_model(self) -> models.Model:
        """
        Subclasses should return the model that holds the default values.
        """

    def get_default_fields(self) -> list[str]:
        default_model = self.get_default_model()
        return {field.name for field in default_model._meta.get_fields()}

    def fill_with_defaults(self):
        """
        Fills the fields of the current model with values from the default model
        where fields are None.
        """
        # Get the default model instance
        default_model = self.get_default_model()

        # Get the field names of both the current model and the default model
        default_field_names = self.get_default_fields()
        self_field_names = {field.name for field in self._meta.get_fields()}

        # Iterate through the fields in the default model
        for field_name in default_field_names:
            # If the current field is already populated, skip it
            current_value = getattr(self, field_name)
            if current_value is not None:
                continue

            if field_name not in self_field_names:
                raise AttributeError(
                    f"field with name '{field_name}' not found in {self.__class__.__name__}"
                )

            # Fill the current field with the default value
            default_value = getattr(default_model, field_name)
            setattr(self, field_name, default_value)

        return self


class Process(models.TextChoices):
    """
    Process TextChoices for Crew model
    """

    SEQUENTIAL = "sequential"
    HIERARCHICAL = "hierarchical"


class DefaultBaseModel(models.Model):
    """Singleton base model for models intended to be platform-wide defaults."""

    _load_cache: dict = {}
    _CACHE_TTL_SECONDS = 60
    # A SET_NULL FK into this singleton (e.g. an org's LLMConfig being hard-
    # deleted) updates the DB with a raw UPDATE that save()'s cache-pop never
    # sees. Other processes bound their staleness to this TTL instead of
    # serving a dangling FK forever -- the same 60s tolerance this codebase
    # already accepts for the voice service's channel-lookup cache.

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        # Invalidate cache on save
        DefaultBaseModel._load_cache.pop(self.__class__, None)
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        cached = DefaultBaseModel._load_cache.get(cls)
        if cached is not None:
            obj, cached_at = cached
            if time.monotonic() - cached_at < cls._CACHE_TTL_SECONDS:
                return obj
        obj, _ = cls.objects.get_or_create(pk=1)
        DefaultBaseModel._load_cache[cls] = (obj, time.monotonic())
        return obj


class MessageType(Enum):
    AGENT = "agent"
    TASK = "task"
    USER = "user"


class EmbedderTask(models.TextChoices):
    """
    Task type for EmbeddingConfig model
    """

    RETRIEVAL_DOC = "retrieval_document"


class BaseSessionMessage(models.Model):
    session = models.ForeignKey("Session", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    node_name = models.CharField(default="")
    execution_order = models.IntegerField(default=0)

    class Meta:
        abstract = True
        indexes = [
            models.Index(fields=["session", "created_at"]),
        ]


class CrewSessionMessage(BaseSessionMessage):
    crew = models.ForeignKey("Crew", on_delete=models.SET_NULL, null=True, default=None)

    class Meta:
        abstract = True


def without_internal_rows(queryset):
    """`queryset` minus the model's `internal_rows`, the rows no user-facing code may reach."""
    internal_rows = queryset.model.internal_rows
    return queryset if internal_rows is None else queryset.exclude(internal_rows)


class _NewItemRulesQuerySet(models.QuerySet):
    """Queryset of `_SoftDeleteManager`: gives rows made by `bulk_create` their rules.

    `bulk_create` sends no `post_save`, so the roles that do not apply their Default
    Actions to new items would see the rows it creates. The rows of a model whose kind
    has that setting are handed to `NewEntityPermissionWriter` here; a first `save()`
    reaches it through the signal `rbac.apps` connects.
    """

    def bulk_create(
        self,
        objs,
        batch_size=None,
        ignore_conflicts=False,
        update_conflicts=False,
        update_fields=None,
        unique_fields=None,
    ):
        """Create the rows as `QuerySet.bulk_create` does, with the rules of new items.

        Raises:
            ValueError: `ignore_conflicts` or `update_conflicts` on a model whose kind has
                the new-items setting. Neither says which rows were created: the rules
                of the new ones could not be written, or an upsert would hide a stored
                item from the roles that have the setting off. Nothing is inserted.
        """
        # NOTE: imported here because rbac.access reads the models this module defines.
        from rbac.access.entity_permissions.new_entity_writer import NewEntityPermissionWriter
        from rbac.access.entity_permissions.registry import kind_for_model

        options = {
            "batch_size": batch_size,
            "ignore_conflicts": ignore_conflicts,
            "update_conflicts": update_conflicts,
            "update_fields": update_fields,
            "unique_fields": unique_fields,
        }
        kind = kind_for_model(self.model)
        if kind is None or not kind.supports_auto_grant:
            return super().bulk_create(objs, **options)
        if ignore_conflicts or update_conflicts:
            raise ValueError(
                f"{self.model.__name__} rows cannot be created with ignore_conflicts or "
                "update_conflicts: the rows created could not be told from the rows "
                "already stored, so the rules of new items could not be written."
            )
        # As QuerySet.bulk_create does, so that `self.db` is the database written to.
        self._for_write = True
        # One transaction: the rows never exist without the rules that hide them.
        with transaction.atomic(using=self.db, savepoint=False):
            created = super().bulk_create(objs, **options)
            NewEntityPermissionWriter().write_for(kind, created)
        return created


class _SoftDeleteManager(models.Manager.from_queryset(_NewItemRulesQuerySet)):
    """The manager `ActiveManager` and `DeletedManager` are built on, and the `all_objects`
    a model inherits from `SoftDeleteFields`.

    A model that declares a manager of its own does not get the `bulk_create` hook
    there: `GraphVersion` and `RealtimeChannel` keep a plain `all_objects`. A model whose
    kind has the new-items setting must not, or `bulk_create` through that manager
    would create rows without their rules.
    """


class ActiveManager(_SoftDeleteManager):
    """
    `objects` on every SoftDeleteFields model: the rows not in the
    recycle bin, minus the model's `internal_rows`.
    """

    def get_queryset(self):
        return without_internal_rows(super().get_queryset().filter(active=True))


class DeletedManager(_SoftDeleteManager):
    """`deleted_objects` on every SoftDeleteFields model: the rows in the recycle bin, minus `internal_rows`."""

    def get_queryset(self):
        return without_internal_rows(super().get_queryset().filter(active=False))


class EnabledToggleManager(models.Manager):
    """
    Manager for EnabledToggleFields models: the rows switched on, and not in
    the recycle bin when the model has one.
    """

    def get_queryset(self):
        queryset = super().get_queryset().filter(is_enabled=True)
        if issubclass(self.model, SoftDeleteFields):
            queryset = queryset.filter(active=True)
        return queryset


class EnabledToggleFields(models.Model):
    """
    Mixin for models with a reversible, operator-facing `is_enabled`
    toggle -- e.g. a voice channel, which an operator can switch off
    and back on at will.

    Deliberately separate from SoftDeleteFields: a soft-deleted row is
    in the recycle bin and disappears from normal CRUD by default
    (SoftDeleteFields' `objects` is the filtered manager, `all_objects`
    the escape hatch). An `is_enabled=False` row here is the opposite --
    it MUST stay visible/manageable through ordinary CRUD
    (list/retrieve/update) so an operator can find and re-enable it.
    Only inbound lookup/routing paths that must treat "disabled" exactly
    like "doesn't exist" should use `enabled_objects`.

    `objects` therefore stays the plain, unfiltered default manager
    here (opposite of SoftDeleteFields' convention) -- do not swap the
    two without re-checking every CRUD viewset built on this mixin.
    """

    is_enabled = models.BooleanField(default=True)

    objects = models.Manager()
    enabled_objects = EnabledToggleManager()

    class Meta:
        abstract = True
        default_manager_name = "objects"


def soft_delete_consistency_constraint(
    name: str = "%(app_label)s_%(class)s_soft_delete_consistency",
) -> models.CheckConstraint:
    """
    Reject any row where active/soft_deleted_at disagree.

    Django does not merge Meta options (constraints included) from more
    than one abstract base class onto a concrete model that has its own
    Meta — confirmed empirically. Every concrete SoftDeleteFields
    model must therefore call this in its own Meta.constraints; it
    cannot be relied on from SoftDeleteFields.Meta alone.

    Args:
        name: Only for a model that moved to another app: the default name
            embeds the app label, so a moved model passes the name its
            database constraint already has instead of renaming it.
    """
    return models.CheckConstraint(
        check=(
            models.Q(active=True, soft_deleted_at__isnull=True)
            | models.Q(active=False, soft_deleted_at__isnull=False)
        ),
        name=name,
    )


NODE_UUID_CONSTRAINT_SUFFIX = "_graph_uuid_unique"


def node_uuid_unique_constraint() -> models.UniqueConstraint:
    """
    Reject two active nodes with the same uuid in one graph.

    Call it in each concrete node model's own Meta.constraints (see
    soft_delete_consistency_constraint). The columns are expressions, not
    `fields=`: DRF would derive a UniqueTogetherValidator from `fields=` that
    fails on partial updates (it reads the soft-delete state from the request). So no
    serializer guards this rule; code that accepts a client uuid must check it
    against every node table of the graph.
    """
    return models.UniqueConstraint(
        models.F("graph"),
        models.F("uuid"),
        condition=models.Q(active=True),
        name=f"%(app_label)s_%(class)s{NODE_UUID_CONSTRAINT_SUFFIX}",
    )


class NodeIdentityMixin(models.Model):
    """
    Stable identity of a flow node; unlike the primary key it survives a
    restore or import. Not part of content_hash.

    `default` sets the uuid for every ORM insert, `db_default` for inserts that
    skip the column (raw SQL, an old release running during a deploy).
    """

    uuid = models.UUIDField(default=uuid4, db_default=RandomUUID(), editable=False)

    class Meta:
        abstract = True

    @staticmethod
    def get_node_models() -> tuple[type[models.Model], ...]:
        """Return the concrete node models; their uuids share one namespace per graph."""
        return tuple(model for model in apps.get_models() if issubclass(model, NodeIdentityMixin))

    @staticmethod
    def active_node_uuids(
        graph: "Graph",
        *,
        among: set[UUID] | None = None,
        excluded_ids_by_model: dict[type[models.Model], list[int]] | None = None,
    ) -> set[UUID]:
        """Return the uuids of the graph's active nodes, in one query over all node tables.

        Soft-deleted rows are left out, like in the partial unique index.

        Args:
            among: Only look for these uuids.
            excluded_ids_by_model: Node ids to leave out, per model.
        """
        excluded_ids_by_model = excluded_ids_by_model or {}
        querysets = []
        for model in NodeIdentityMixin.get_node_models():
            queryset = model.objects.filter(graph=graph)
            if among is not None:
                queryset = queryset.filter(uuid__in=among)
            excluded_ids = excluded_ids_by_model.get(model)
            if excluded_ids:
                queryset = queryset.exclude(id__in=excluded_ids)
            querysets.append(queryset.values_list("uuid", flat=True))
        first_queryset, *other_querysets = querysets
        return set(first_queryset.union(*other_querysets, all=True))


# The soft-delete state. Only DeleteService (and restore) write it: API
# serializers, import files and copies must leave it out.
SOFT_DELETE_FIELD_NAMES = ("active", "soft_deleted_at", "soft_delete_batch")


def copied_field_values(instance: models.Model, exclude: set[str]) -> dict:
    """Return {field_name: value} of `instance`'s concrete, non-pk fields not in `exclude`.

    For building a copy of the row. The soft-delete state is never included: a
    copy starts live.
    """
    return {
        field.name: getattr(instance, field.name)
        for field in instance._meta.concrete_fields
        if not field.primary_key
        and field.name not in exclude
        and field.name not in SOFT_DELETE_FIELD_NAMES
    }


class SoftDeleteFields(models.Model):
    """
    Only the fields required for soft deletion. No delete() override —
    a direct .delete() on a model that only has this mixin (no SoftDeleteMixin)
    performs a normal, unconditional Django hard delete.

    Managers: `objects` (the default) returns the rows not in the recycle
    bin, `deleted_objects` the binned ones (both without `internal_rows`), and
    `all_objects` every row.
    `all_objects` is also the base manager, so Django's Collector and
    forward FK access still reach binned rows.
    """

    active = models.BooleanField(default=True, db_default=True)
    soft_deleted_at = models.DateTimeField(null=True, blank=True)
    # One id per DeleteService.delete() call, shared by every row that call binned,
    # so a restore brings back exactly that delete. Null on live rows and on rows
    # binned before the column existed.
    soft_delete_batch = models.UUIDField(null=True, blank=True, db_index=True)
    # FK names on this model that only point at another row (a surface's link
    # to a tool) instead of at the row that owns this one. A delete arriving
    # through one of them removes this row for good, so restoring the target
    # never re-links it. Plain link models may set it too. See
    # _DeleteContext._is_reference_relation.
    soft_delete_reference_fields: tuple[str, ...] = ()
    # Rows only infrastructure code may reach (through `all_objects`): `objects`,
    # `deleted_objects` and KeptLinkPrimaryKeyRelatedField leave them out. Secret's
    # system rows are the case.
    internal_rows: ClassVar[models.Q | None] = None

    objects = ActiveManager()
    deleted_objects = DeletedManager()
    all_objects = _SoftDeleteManager()

    class Meta:
        abstract = True
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class SoftDeleteMixin(SoftDeleteFields):
    """
    A recycle-bin root: every model in `bin_resources()`
    (tables/services/recycle_bin/registry.py).

    `delete()` always moves the row and its soft-delete subtree to the recycle
    bin through DeleteService and returns the batch id (None if the row was
    already binned). `purge()` removes it for good.
    """

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        return self.soft_delete(using)

    def soft_delete(self, using=None):
        from tables.services.soft_delete import DeleteService

        return DeleteService.delete(self, using=using)

    def purge(self, using=None, keep_parents=False):
        """Delete the row and its whole subtree for good, binned rows included.

        Django's Collector walks reverse relations through each model's base
        manager (`all_objects`), so it reaches rows already in the bin.

        Raises:
            NotInRecycleBinError: The row is live, e.g. a restore committed
                after the caller loaded it. The row is locked first, so a purge
                racing a restore never deletes the restored row.
            CrossOrgCascadeError: The purge would delete or update a row of
                another organization; nothing is deleted.
        """
        from tables.exceptions import NotInRecycleBinError
        from tables.services.cascade_org_guard import CascadeOrgGuard

        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            is_binned = (
                type(self)
                .all_objects.using(using)
                .select_for_update()
                .filter(pk=self.pk, active=False)
                .exists()
            )
            if not is_binned:
                raise NotInRecycleBinError()
            # What Model.delete() does, with the collected rows checked in between:
            # rows that keep their link to a binned row (soft_delete_keeps_references)
            # are only changed now, so the soft delete's own check never saw them.
            # NOTE: this runs Model.delete()'s collector itself, deliberately, so a
            # delete() override placed after SoftDeleteMixin in a model's MRO is
            # skipped by a purge. Put purge-time cleanup in a signal, not in delete().
            collector = Collector(using=using, origin=self)
            collector.collect([self], keep_parents=keep_parents)
            CascadeOrgGuard.for_root(self, using).check_collected(collector)
            return collector.delete()


class TimestampMixin(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class MetadataMixin(models.Model):
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True


class TestPayloadMixin(models.Model):
    """Designer-authored request body for editor test runs. Stays in Django; never sent to crew."""

    # The `Test*` name would make pytest try to collect it wherever a test module imports it.
    __test__ = False

    test_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True


def _storage_access_list_fields(model: type[models.Model]) -> list[str]:
    """The model's fields holding a file access list (`NodeStorageAccessList`)."""
    return [
        field.name
        for field in model._meta.fields
        if field.related_model is not None
        and field.related_model._meta.label == "tables.NodeStorageAccessList"
    ]


def _storage_access_list_prefetches(model: type[models.Model]) -> list[str]:
    """The prefetches that load every row of the model's file access lists with its file."""
    return [
        f"{field_name}__storage_items__storage_file"
        for field_name in _storage_access_list_fields(model)
    ]


def _storage_access_rows_for_hash(instance: models.Model) -> dict[str, list]:
    """The rows of each file access list `instance` owns, by field, as its content hash reads them.

    A list is hashed by its rows (path and flags), not by its id: replacing a list with
    an equal one keeps the hash, editing a row changes it. A prefetch of
    `_storage_access_list_prefetches` answers it; otherwise each list costs one query,
    never one per row.
    """
    item_model = apps.get_model("tables", "NodeStorageAccessItem")
    rows_by_field = {}
    for field_name in _storage_access_list_fields(type(instance)):
        list_id = getattr(instance, f"{field_name}_id")
        field = instance._meta.get_field(field_name)
        access_list = getattr(instance, field_name) if field.is_cached(instance) else None
        if list_id is None:
            items = []
        elif "storage_items" in getattr(access_list, "_prefetched_objects_cache", {}):
            items = access_list.storage_items.all()
        else:
            items = item_model._default_manager.filter(access_list_id=list_id).select_related(
                "storage_file"
            )
        rows_by_field[field_name] = sorted(
            [
                item.storage_file.path,
                *(getattr(item, flag.field_name) for flag in FILE_ACCESS_FLAGS),
            ]
            for item in items
        )
    return rows_by_field


class ContentHashMixin(models.Model):
    class Meta:
        abstract = True

    @property
    def content_hash(self):
        if self._state.adding:
            return None
        return self.generate_hash()

    @content_hash.setter
    def content_hash(self, value):
        """
        Treat assignment as setting the expected hash for optimistic locking.
        Serializer update() loops call setattr(instance, 'content_hash', client_value),
        which flows into instance.save() → ContentHashConflictError on mismatch.
        Works for both top-level nodes and nested objects (e.g. python_code).
        """
        self._expected_hash = value

    def generate_hash(self):
        """
        Generates a SHA-256 hash.
        """

        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "metadata",
            "created_by",
            "node_number",
        ]

        data = {
            f.name: str(getattr(self, f.name))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data.update(_storage_access_rows_for_hash(self))

        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            expected_hash = getattr(self, "_expected_hash", None)
            if expected_hash is not None:
                # The stored hash reads the rows of the node's file access lists: loaded
                # together, not one query per row.
                current = self.__class__.objects.prefetch_related(
                    *_storage_access_list_prefetches(self.__class__)
                ).get(pk=self.pk)
                if current.content_hash != expected_hash:
                    from tables.exceptions import ContentHashConflictError

                    raise ContentHashConflictError()
        super().save(*args, **kwargs)


# Keys of a node's or edge's canvas `metadata` whose change is an edit of the graph.
# The frontend writes `position` for every node, plus `size` and `backgroundColor` for a
# note, `explanations` for a classification decision table and `waypoints` for an edge.
# A node's colour, icon and (except a note's) size come from frontend constants; older
# rows may still hold them, and nothing reads them. Everything but `position` is
# presentation and is no edit at all.
GRAPH_EDIT_METADATA_KEYS = ("position",)


class BaseGraphEntity(TimestampMixin, MetadataMixin, ContentHashMixin):
    # Every edit of a node or edge is also an edit of its graph, and canvas metadata is
    # never an edit of the node or edge itself; see LastEditTracker. A subclass without a
    # `graph` foreign key sets None (enforced by the rbac.E002 system check).
    last_edit_owner_field: ClassVar[str | None] = "graph"
    last_edit_canvas_fields: ClassVar[Mapping[str, tuple[str, ...]]] = {
        "metadata": GRAPH_EDIT_METADATA_KEYS
    }

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._touch_graph_updated_at(getattr(self, "graph_id", None))

    def delete(self, *args, **kwargs):
        graph_id = getattr(self, "graph_id", None)
        super().delete(*args, **kwargs)
        self._touch_graph_updated_at(graph_id)

    def _touch_graph_updated_at(self, graph_id):
        if graph_id:
            from tables.models import Graph

            Graph.objects.filter(pk=graph_id).update(updated_at=timezone.now())


class GraphAuthorModel(AuthorModel, LastEditTrackedModel):
    """Abstract author and last-edit record for graph nodes; their organization is `graph.org`."""

    author_org_lookup = "graph__org_id"

    class Meta:
        abstract = True


class NextVal(Func):
    """
    Helper to tell Django to use the SQL function 'nextval'.
    Required for Django 5.0+ to automate the migration generation.
    """

    function = "nextval"
    template = "%(function)s(%(expressions)s)"


class NumberedNode(models.Model):
    """A node that shows a graph-scoped "#N" badge.

    The number is part of the node's runtime name ("Name #N #id", see
    `utils.graph_utils.runtime_node_name`), which is the LangGraph node key, the
    edge and decision-table route key, `Session.entrypoint` and the key the
    last-input lookup searches session messages by. It must not change after the
    node is created.
    """

    node_number = models.IntegerField(null=True, blank=True, db_index=True, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        # Only inserts touch the counter; an update never changes a node's number.
        if self._state.adding:
            # Local import: the service imports the models.
            from tables.services.node_number_service import NodeNumberService

            if self.node_number is None:
                self.node_number = NodeNumberService().reserve(self.graph_id)[0]
            else:
                NodeNumberService().raise_to(self.graph_id, self.node_number)
        super().save(*args, **kwargs)


class BaseGlobalNode(models.Model):
    """
    Abstract base class for all nodes.
    Manages global ID sequence and provides cross-table lookup logic.
    """

    id = models.BigIntegerField(
        primary_key=True,
        db_default=NextVal(Value("tables_global_node_seq")),
        editable=False,
    )

    # node_name = models.CharField(max_length=255, blank=True)

    class Meta:
        abstract = True

    @classmethod
    def get_all_node_models(cls):
        """
        Safely finds all non-abstract Django models inheriting from BaseGlobalNode.
        """
        node_models = []
        for model in apps.get_models():
            if issubclass(model, cls) and not model._meta.abstract:
                node_models.append(model)
        return node_models

    @classmethod
    def find_globally(cls, node_id) -> Self | None:
        """
        Executes a single SQL UNION query to find which table contains the given ID
        and returns the actual model instance.
        """
        node_models = cls.get_all_node_models()
        if not node_models:
            return None

        # Map table names to model classes for quick reverse lookup
        table_to_model = {m._meta.db_table: m for m in node_models}
        tables = list(table_to_model.keys())

        # Build UNION ALL query: SELECT 'table_name' as tbl FROM table_name WHERE id = %s
        union_parts = [f"SELECT '{t}' as tbl FROM {t} WHERE id = %s" for t in tables]
        query = " UNION ALL ".join(union_parts)
        params = [node_id] * len(tables)

        with connection.cursor() as cursor:
            cursor.execute(query, params)
            row = cursor.fetchone()

        if row:
            table_name = row[0]
            target_model = table_to_model[table_name]
            return target_model.objects.filter(id=node_id).first()

        return None
