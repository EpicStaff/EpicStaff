from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.resolver import PermissionResolver
from rbac.authorship import resolve_author
from rbac.models import ApiKey
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.settings import api_settings
from src.shared.models import UserAction
from tables.exceptions import TransferJobRequiresUserError
from tables.models.base_models import SoftDeleteMixin
from tables.models.user import User
from tables.serializers.serializers import (
    BulkDeleteQuerySerializer,
    BulkDeleteRequestSerializer,
    BulkDeleteResultSerializer,
    BulkIdsSerializer,
    InspectImportRequestSerializer,
    ToolUsageDetailSerializer,
    ToolUsageSerializer,
    _FileAccessWarningSerializer,
)
from tables.serializers.transfer_job_serializers import (
    ExportJobCreatedSerializer,
    ExportJobCreateSerializer,
)
from tables.services.checked_save_locks import (
    lock_flow_for_node_save,
    lock_org_checked_saves,
)
from tables.services.delete_services import BaseDeleteService
from tables.services.delete_services.base_delete_service import _ItemDeleteRule
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.tools_usage_service import ToolNotFoundError, get_tools_usage
from tables.services.transfer_jobs.export_definitions import ExportJobDefinition
from tables.services.transfer_jobs.job_service import TransferJobService
from tables.services.trigger_nodes import trigger_node_access
from tables.throttles import TransferJobCreateThrottle
from user_audit.context import mark_request_handled
from user_audit.read_only import reads_only
from user_audit.recorder import record_copy, record_user_action
from utils.logger import logger

# Starting a job is throttled on top of the project defaults, in one bucket with imports.
EXPORT_JOB_THROTTLE_CLASSES = [*api_settings.DEFAULT_THROTTLE_CLASSES, TransferJobCreateThrottle]


class CopyActionMixin:
    """Mixin that adds a ``copy`` action to a ViewSet.

    Requires two class attributes:
        copy_service_class: Copy service to instantiate.
        copy_serializer_class: Serializer for the response.

    Records the new copy as `copied`, the source's name as its previous name, like a
    storage or document copy. The response is the copy, plus `warnings`: what the copy
    left out (file actions the copier does not hold), empty when nothing was.

    Copying needs View on the source (its lookup: a source the caller cannot view is
    answered like a missing one) and the action map's Create on the type; Export is
    not asked, a copy stays inside the organization. The copy is a new item, so the
    source's own rules are not copied; the rules every new item gets are written with it.
    """

    copy_service_class = None
    copy_serializer_class = None

    @action(detail=True, methods=["post"], url_path="copy")
    def copy(self, request, pk: int):
        instance = self.get_object()
        self.check_copy_allowed(request, instance)
        name = request.data.get("name") if isinstance(request.data, dict) else None
        # Org-scoped viewsets stamp the copy with the active org so the new row
        # satisfies the NOT NULL org constraint. This covers tool copies too:
        # PythonCodeToolViewSet (OrgScopedHybridViewSetMixin) and McpToolViewSet
        # (OrgScopedViewSetMixin) both expose get_active_org_id, so their copies
        # also receive an org id.
        extra = {}
        if hasattr(self, "get_active_org_id"):
            extra["org_id"] = self.get_active_org_id()
        try:
            with transaction.atomic():
                # A copy attaching an existing surface is checked against its rows.
                lock_org_checked_saves(extra.get("org_id"))
                result = self.copy_service_class().copy(
                    instance, name=name, user=request.user, **extra
                )
                record_copy(instance, result.instance)
        except IntegrityError:
            logger.warning(
                "Copy of %s#%s raced on a unique constraint; client should retry.",
                self.copy_service_class.__name__,
                pk,
            )
            return Response(
                {"message": "A copy with that name was just created; please retry."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {
                **self.copy_serializer_class(
                    result.instance, context=self.get_serializer_context()
                ).data,
                "warnings": _FileAccessWarningSerializer(
                    result.dropped_file_access, many=True
                ).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def check_copy_allowed(self, request, instance) -> None:
        """Raise to refuse copying `instance`; runs after the org-scoped fetch, before writing.

        Allows by default. A viewset whose copies need more than the action's own
        permission overrides it.
        """


class FlowNodeSaveLockViewSetMixin:
    """Run a flow node's update in one transaction that first locks its flow and re-reads it.

    Every check of the update, the secret Use check included, then judges the node as
    the last save of its flow left it (`lock_flow_for_node_save`), and the serializer
    does not lock again. Place it first in the bases, before
    `SecretUseCheckedViewSetMixin`, whose check must run under the lock.
    """

    def perform_update(self, serializer):
        with transaction.atomic():
            lock_flow_for_node_save(serializer.instance, serializer.context)
            super().perform_update(serializer)


class TriggerNodeUsePermissionMixin:
    """Require Run (USE) on the node's flow, besides Edit on it, to create or edit a trigger node.

    For the webhook, Telegram and schedule trigger node viewsets: a trigger node
    starts flow runs by itself. Place it before the flow content mixin, whose check of
    a flow named in the body it extends. Reads and deletes keep their usual gate.

    The detail actions are checked right after the lookup, so another org's node, a
    node of a hidden flow or a missing id is a 404 before any Run 403, and the 403
    still comes before the body is validated or anything is written or sent. A flow
    named in the body (`create`, or a node moved to another flow) is checked after
    validation, right after its Edit check: a hidden flow fails at the field like a
    missing one.
    """

    use_gated_detail_actions = frozenset({"update", "partial_update", "register_webhook"})

    def get_object(self):
        instance = super().get_object()
        if self.action in self.use_gated_detail_actions:
            trigger_node_access.assert_may_write(self.request.user, instance.graph)
        return instance

    def _assert_entity_action_through_parent(self, serializer, parent_field: str) -> None:
        super()._assert_entity_action_through_parent(serializer, parent_field)
        trigger_node_access.assert_may_write(
            self.request.user, serializer.validated_data[parent_field]
        )


class BulkDeleteActionMixin:
    """Adds a ``bulk-delete`` action and a usage-guarded ``perform_destroy``.

    Requires `delete_service_class` (a BaseDeleteService subclass) and
    `"bulk_delete"` in the ViewSet's `rbac_action_map`: `Permission.DELETE`, or
    `Permission.UPDATE` for rows that are a flow's content (versions).
    Place after the org-scoping mixin, which supplies `get_active_org_id`. The
    OpenAPI schema is attached on each concrete ViewSet with
    `@extend_schema_view`, not here.

    Must come **before** `RecycleBinActionsMixin` in a viewset's bases:
    `RecycleBinActionsMixin.perform_destroy` does not call `super()`, so the
    other order silently drops the `in_use_restricted` guard on single DELETE.

    Single `DELETE` runs the same usage rule as bulk, so a caller cannot bypass a
    block by deleting one id at a time.
    """

    delete_service_class = None

    def perform_destroy(self, instance) -> None:
        service = self.get_delete_service()
        # One transaction for check and delete, as on the bulk path:
        # assert_deletable locks the row, so the usage it checked is still the
        # usage when the delete runs.
        with transaction.atomic():
            service.assert_deletable(instance)
            if not isinstance(instance, SoftDeleteMixin):
                # Recorded while the row still exists, as on the bulk path: once it is gone
                # the request's fallback record could not name it. A soft delete records itself.
                record_user_action(
                    action=UserAction.DELETED, org_id=service.org_id, target=instance
                )
            super().perform_destroy(instance)

    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        query = BulkDeleteQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        body = BulkDeleteRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)

        dry_run = query.validated_data["dry_run"]
        ids = body.validated_data["ids"]
        # Each deleted row records itself; a dry run or a delete of nothing records nothing.
        mark_request_handled()
        service = self.get_delete_service()
        result = service.preview(ids) if dry_run else service.delete(ids)
        logger.info(
            "Bulk delete {}: org={} user={} dry_run={} deleted={} skipped={} not_found={}",
            self.delete_service_class.model.__name__,
            service.org_id,
            # A system API key's principal has no pk; its str() names it.
            getattr(request.user, "pk", request.user),
            result.dry_run,
            result.deleted_count,
            len(result.skipped),
            len(result.not_found_ids),
        )
        return Response(
            BulkDeleteResultSerializer(result).data,
            status=(
                status.HTTP_207_MULTI_STATUS
                if not dry_run and result.is_partial
                else status.HTTP_200_OK
            ),
        )

    def get_delete_service(self) -> BaseDeleteService:
        self._check_delete_service_class()
        return self.delete_service_class(
            org_id=self.get_active_org_id(),
            effective=self.get_effective_permissions(),
            user=self.request.user,
        )

    def get_effective_permissions(self) -> EffectivePermissions:
        """The caller's permissions in the active org, resolved fresh per call."""
        return PermissionResolver().resolve(user=self.request.user, org_id=self.get_active_org_id())

    def _check_delete_service_class(self) -> None:
        if not self.delete_service_class:
            raise NotImplementedError(f"{self.__class__.__name__} must set delete_service_class.")


class _ItemBulkDeleteToRecycleBinMixin:
    """Moves the requested items of the view's kind to the recycle bin, under the per-item delete rule.

    For a viewset of `EntityPermissionQuerysetMixin` and an org scoping mixin whose items
    go to the recycle bin; its `bulk_delete` action answers with this. Only the
    organization's own items are deleted: a shared built-in item, a missing or foreign id
    and an item the caller cannot View are all left out alike, uncounted and unreported.
    Every item found needs Delete, all or nothing (`_ItemDeleteRule`).
    """

    def _bulk_delete_to_recycle_bin(self, request) -> Response:
        body = BulkIdsSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": body.error_message}, status=status.HTTP_400_BAD_REQUEST)
        ids = body.validated_data["ids"]
        # Each binned item records itself; a request that binned none records nothing.
        mark_request_handled()
        kind = kind_for(self.entity_permission_kind)
        delete_rule = _ItemDeleteRule(self.get_entity_permission_resolver(), kind)

        with transaction.atomic():
            # Deletability is ownership: a shared built-in row belongs to no organization.
            owned = kind.model.objects.filter(id__in=ids, org_id=self.get_active_org_id())
            items = list(delete_rule.viewable(owned))
            delete_rule.assert_may_delete(items)
            for item in items:
                move_to_recycle_bin(item, request.user)

        return Response({"deleted": len(items), "ids": ids}, status=status.HTTP_200_OK)


class ToolUsageActionsMixin:
    """The `usage` and `usage_detail` answers of a tool viewset of `EntityPermissionQuerysetMixin`.

    Only tools the caller may View are answered: a hidden tool is absent from `usage`
    and a 404 in `usage_detail`, exactly like a missing one.
    """

    MAX_USAGE_IDS = api_settings.PAGE_SIZE

    def _usage_response(self, request, tool_model):
        ids = request.data.get("ids")
        if ids is not None:
            # bool is an int subclass in Python, so isinstance(True, int) is
            # True — without excluding bool explicitly, {"ids": [true]} would
            # silently pass validation and get treated as tool id 1.
            if not isinstance(ids, list) or not all(
                isinstance(i, int) and not isinstance(i, bool) for i in ids
            ):
                return Response(
                    {"detail": "ids must be a list of integers."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(ids) > self.MAX_USAGE_IDS:
                return Response(
                    {"detail": (f"maximum {self.MAX_USAGE_IDS} allowed, got {len(ids)}")},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            ids = set(ids)

        rows = get_tools_usage(
            self.get_active_org_id(),
            tool_model,
            ids=ids,
            entity_permissions=self.get_entity_permission_resolver(),
        )

        if not ids and len(rows) > self.MAX_USAGE_IDS:
            return Response(
                {
                    "detail": (
                        f"more than {self.MAX_USAGE_IDS} tools visible to this "
                        "org; pass explicit `ids` (<= the max) to scope the "
                        "request instead of omitting it."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = ToolUsageSerializer(rows, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def _usage_detail_response(self, pk, service_fn, not_found_name):
        org_id = self.get_active_org_id()
        try:
            tool_id = int(pk)
        except (TypeError, ValueError) as e:
            raise NotFound(f"{not_found_name} {pk} not found.") from e
        try:
            detail = service_fn(tool_id, org_id, self.get_entity_permission_resolver())
        except ToolNotFoundError as e:
            raise NotFound(f"{not_found_name} {pk} not found.") from e
        serializer = ToolUsageDetailSerializer(detail)
        return Response(serializer.data, status=status.HTTP_200_OK)


class InspectActionMixin:
    """Adds a ``inspect_import`` action to an import-capable ViewSet."""

    @action(detail=False, methods=["post"], url_path="import/inspect")
    @reads_only
    def inspect_import(self, request):
        serializer = InspectImportRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.import_export_service.inspect_entity(
            serializer.validated_data["file"], org_id=self.get_active_org_id()
        )
        return Response(result, status=status.HTTP_200_OK)


class ExportJobActionMixin:
    """Adds an ``export_jobs`` action that queues a background export of the viewset's items.

    Set `export_job_definition` (an entry of `EXPORT_JOB_DEFINITIONS`) and, when the
    body holds more than `ids`, `export_job_request_serializer_class` to validate it.
    Map `export_jobs` to the definition's `permission` in `rbac_action_map`, and give
    the action its request schema with `@extend_schema_view`. A viewset whose body
    needs resolving first (e.g. filters into ids) overrides `export_job_data`. The job
    belongs to the requesting user, so a caller with no user row is refused before
    anything else runs. Starting a job changes nothing a user-action record would
    name, so it records none, like the export it queues.
    """

    export_job_definition: ExportJobDefinition
    export_job_request_serializer_class: type[serializers.Serializer] = ExportJobCreateSerializer

    @extend_schema(responses={202: ExportJobCreatedSerializer})
    @action(
        detail=False,
        methods=["post"],
        url_path="export-jobs",
        throttle_classes=EXPORT_JOB_THROTTLE_CLASSES,
    )
    @reads_only
    def export_jobs(self, request):
        author = self.export_job_author()
        serializer = self.export_job_request_serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.start_export_job(
            author, self.export_job_definition, self.export_job_data(serializer.validated_data)
        )

    def export_job_data(self, validated_data: dict) -> dict:
        """The data the job is built from; the validated body unless a viewset resolves it."""
        return validated_data

    def export_job_author(self) -> User:
        """The user an export job will belong to.

        Raises:
            TransferJobRequiresUserError: The caller has no user row (a system API key
                or a plugin account), so no job could be owned by it.
        """
        author = resolve_author(self.request.user)
        if author is None:
            raise TransferJobRequiresUserError()
        return author

    def start_export_job(
        self, author: User, definition: ExportJobDefinition, validated_data: dict
    ) -> Response:
        """Queue an export of `definition` for `author` and answer 202 `{job_id}`."""
        auth = self.request.auth
        job = TransferJobService().start_export(
            user=author,
            org_id=self.get_active_org_id(),
            definition=definition,
            validated_data=validated_data,
            api_key=auth if isinstance(auth, ApiKey) else None,
        )
        return Response({"job_id": str(job.id)}, status=status.HTTP_202_ACCEPTED)
