"""The import-review and export-job actions every import- or export-capable viewset shares."""

from django.contrib.auth.base_user import AbstractBaseUser
from drf_spectacular.utils import extend_schema
from rbac.access.resolver import resolve_request_permissions
from rbac.authorship import resolve_author
from rbac.models import ApiKey
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.settings import api_settings
from tables.throttles import TransferJobCreateThrottle
from user_audit.read_only import reads_only

from import_export.exceptions import TransferJobRequiresUserError
from import_export.serializers import (
    ExportJobCreatedSerializer,
    ExportJobCreateSerializer,
    InspectImportRequestSerializer,
)
from import_export.transfer_jobs.export_definitions import (
    ExportJobDefinition,
    export_definition,
)
from import_export.transfer_jobs.job_service import TransferJobService

# Starting a job is throttled on top of the project defaults, in one bucket with imports.
EXPORT_JOB_THROTTLE_CLASSES = [*api_settings.DEFAULT_THROTTLE_CLASSES, TransferJobCreateThrottle]


class InspectActionMixin:
    """Adds a ``inspect_import`` action to an import-capable ViewSet.

    The review is the caller's: besides `review_items` it tells what an import by the
    caller into the active org would do with the secret names the file's code declares
    (see `ViewSetImportExportService.inspect_entity`). It needs no permission beyond the
    action's own, and never refuses for a missing secrets right; the import does.
    """

    @action(detail=False, methods=["post"], url_path="import/inspect")
    @reads_only
    def inspect_import(self, request):
        serializer = InspectImportRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.import_export_service.inspect_entity(
            serializer.validated_data["file"],
            org_id=self.get_active_org_id(),
            user=request.user,
            effective_permissions=resolve_request_permissions(request),
        )
        return Response(result, status=status.HTTP_200_OK)


class ExportJobActionMixin:
    """Adds an ``export_jobs`` action that queues a background export of the viewset's items.

    Set `export_job_main_entity` (a `TransferJob.MainEntity` with a registered definition) and,
    when the body holds more than `ids`, `export_job_request_serializer_class` to validate it.
    The definition is looked up per request, never in the class body: owner apps register
    theirs in `ready()`, which may run after a view module is imported.
    Map `export_jobs` to the definition's `permission` in `rbac_action_map`, and give
    the action its request schema with `@extend_schema_view`. A viewset whose body
    needs resolving first (e.g. filters into ids) overrides `export_job_data`. The job
    belongs to the requesting user, so a caller with no user row is refused before
    anything else runs. Starting a job changes nothing a user-action record would
    name, so it records none, like the export it queues.
    """

    export_job_main_entity: str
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
            author,
            export_definition(self.export_job_main_entity),
            self.export_job_data(serializer.validated_data),
        )

    def export_job_data(self, validated_data: dict) -> dict:
        """The data the job is built from; the validated body unless a viewset resolves it."""
        return validated_data

    def export_job_author(self) -> AbstractBaseUser:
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
        self, author: AbstractBaseUser, definition: ExportJobDefinition, validated_data: dict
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
