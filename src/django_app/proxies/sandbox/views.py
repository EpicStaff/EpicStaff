from collections.abc import Sequence

from django.conf import settings
from django.db.models import Exists, OuterRef, Value
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_view
from import_export.enums import EntityType
from import_export.models import TransferJob
from import_export.serializers import ExportJobCreateSerializer
from import_export.services.import_export_service import ViewSetImportExportService
from import_export.views.mixins import ExportJobActionMixin, InspectActionMixin
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.gates import DenyPluginCredential, HasOrgPermission
from rbac.authorship.policy import resolve_author
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedServiceViewSetMixin, OrgScopedViewSetMixin
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet
from src.shared.models import UserAction
from tables.serializers.serializers import ImportRequestSerializer
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_use_checks import check_venv_write
from tables.services.storage_grants.actor import GrantActor
from tables.services.storage_grants.tool_lock import (
    check_venv_write as check_venv_storage_grant_write,
)
from tables.services.storage_grants.tool_lock import (
    grant_locks_for_venvs,
    libs_lock_message,
)
from tables.swagger_schemas.tools_schemas import CUSTOM_LIBRARY_IMPORT_POST, VENV_IMPORT_POST
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from user_audit.recorder import record_user_action
from user_audit.targets import TargetDescription, target_type

from proxies.models import AbstractBinding
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from proxies.sandbox.recycle_bin import VENV_BIN
from proxies.sandbox.services import CustomLibraryService, VenvService


def serialize_owner(binding: AbstractBinding) -> dict | None:
    """The binding's creator as a lightweight embed, or null when unknown."""
    if binding.created_by is None:
        return None
    owner = binding.created_by
    return {
        "id": owner.id,
        "email": owner.email,
        "display_name": owner.display_name,
    }


class TransferActionsMixin(InspectActionMixin, ExportJobActionMixin):
    """Adds `import/`, `import/inspect/` and `export-jobs/` for `import_export_service`'s entity.

    The import runs within the request, and the export file is the `.zip` an export
    job writes: a venv's carries the custom libraries it installs, each with its wheels.
    """

    import_export_service: ViewSetImportExportService

    @action(detail=False, methods=["post"], url_path="import")
    def import_entity(self, request: Request) -> Response:
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        summary = self.import_export_service.import_entity(
            file_serializer.validated_data["file"],
            user=request.user,
            org_id=self.get_active_org_id(),
        )
        return Response(summary, status=status.HTTP_200_OK)


class FavoriteActionMixin:
    """Adds `favorite/` (POST marks, DELETE unmarks) and the caller's `is_favorite` on each binding.

    A favorite is personal: it belongs to the user who set it, not to the organization
    the binding belongs to. Set `favorites_related_name` to the user's reverse name of
    the binding's `favorited_by`.
    """

    favorites_related_name: str

    def get_queryset(self):
        """The organization's bindings, each carrying whether the caller favorited it.

        One `EXISTS` subquery for the whole page rather than a lookup per row. A caller
        that is not a person -- an API key, a plugin service account -- favorites
        nothing, so the annotation is a constant for them.
        """
        author = resolve_author(self.request.user)
        is_favorite = (
            Exists(getattr(author, self.favorites_related_name).filter(pk=OuterRef("pk")))
            if author is not None
            else Value(False)
        )
        return super().get_queryset().annotate(is_favorite=is_favorite)

    def get_permissions(self):
        permissions = super().get_permissions()
        # A favorite belongs to a person.
        if self.action == "favorite":
            return [*permissions, DenyPluginCredential()]
        return permissions

    @action(detail=True, methods=["post", "delete"], url_path="favorite")
    def favorite(self, request: Request, pk: str) -> Response:
        """Mark this item as the caller's favorite, or take the mark off again.

        Idempotent both ways: marking what is already marked, and unmarking what is
        not, both answer 200.

        Raises:
            Http404: No item with this id in the active org.
        """
        binding = self._get_binding_or_404(pk)
        if request.method == "POST":
            binding.favorited_by.add(request.user)
        else:
            binding.favorited_by.remove(request.user)
        return Response(status=status.HTTP_200_OK)


FAVORITE_ACTION_MAP = {"favorite": Permission.READ}

TRANSFER_ACTION_MAP = {
    "export_jobs": Permission.EXPORT,
    "import_entity": Permission.CREATE,
    "inspect_import": Permission.CREATE,
}


@extend_schema_view(
    import_entity=extend_schema(**VENV_IMPORT_POST),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class SandboxVenvBindingViewSet(
    RecycleBinActionsMixin,
    FavoriteActionMixin,
    TransferActionsMixin,
    OrgScopedViewSetMixin,
    GenericViewSet,
):
    """Venvs as this API exposes them: addressed by their binding, never by the
    sandbox's own id. The upstream id stays inside this package.

    Records its own creates and updates as user actions: the binding has no name, so the
    middleware's fallback could name none. A delete moves the venv to the recycle bin,
    which records it. They are recorded here, not in
    `VenvService`, because an import creates venvs through the service too and is
    recorded as one import.
    """

    queryset = SandboxVenvBinding.objects.all()
    service_class = VenvService
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VENVS
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **TRANSFER_ACTION_MAP,
        **FAVORITE_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "default": Permission.UPDATE,
    }
    recycle_bin_resource_key = VENV_BIN
    export_job_main_entity = TransferJob.MainEntity.VENV
    import_export_service = ViewSetImportExportService(EntityType.VENV)
    favorites_related_name = "favorited_venvs"
    lookup_value_regex = "[0-9]+"

    def list(self, request: Request) -> Response:
        bindings = self.get_queryset().select_related("created_by")
        if request.query_params.get("is_favorite") == "true":
            # Filtering the annotation keeps the one query shape: a caller who favorites
            # nothing gets an empty page instead of a second branch here.
            bindings = bindings.filter(is_favorite=True)
        page, pairs = self.service_class().list_page(
            bindings,
            search=request.query_params.get("search"),
            order=request.query_params.get("order"),
            limit=request.query_params.get("limit"),
            offset=request.query_params.get("offset"),
        )
        libs_locks = self._libs_locks(request, [binding for _, binding in pairs])
        page["result"] = [
            self._as_response(venv, binding, libs_locks.get(binding.pk)) for venv, binding in pairs
        ]
        return Response(page)

    def retrieve(self, request: Request, pk: str) -> Response:
        binding = self._get_binding_or_404(pk)
        libs_lock = self._libs_locks(request, [binding]).get(binding.pk)
        return Response(
            self._as_response(self.service_class().retrieve(binding), binding, libs_lock)
        )

    def create(self, request: Request) -> Response:
        binding, venv = self.service_class().create(
            request.data,
            org_id=self.get_active_org_id(),
            created_by=resolve_author(request.user),
        )
        _record_binding_action(
            UserAction.CREATED, SandboxVenvBinding, binding.org_id, binding.pk, venv.get("name")
        )
        # A venv that was just created has no code running in it, so nothing locks it.
        return Response(
            self._as_response(venv, binding, libs_lock=None), status=status.HTTP_201_CREATED
        )

    def partial_update(self, request: Request, pk: str) -> Response:
        """Change a venv's name or libraries.

        Changing the libraries of a venv that code declaring secrets runs in needs
        secrets:USE (`check_venv_write`), checked before anything is sent to the sandbox.
        Likewise for the storage grants of that code. A change that leaves the libraries
        as they are, a rename, needs neither.

        Raises:
            Http404: No venv with this id in the active org.
            SecretUseDeniedError: The libraries change and the caller lacks secrets:USE.
                Rendered as a 400 under `libs`.
        """
        binding = self._get_binding_or_404(pk)
        service = self.service_class()
        check_venv_write(
            actor_from_request(request),
            binding,
            request.data,
            read_current_libs=lambda: service.retrieve(binding).get("libs"),
        )
        # The libraries of a venv are part of what code run with a storage grant executes.
        check_venv_storage_grant_write(
            GrantActor.for_request(request),
            binding,
            request.data,
            org_id=self.get_active_org_id(),
            read_current_libs=lambda: service.retrieve(binding).get("libs"),
        )
        venv = service.update(binding, request.data)
        # Not RENAMED: telling a rename apart would take an extra sandbox call for the old name.
        _record_binding_action(
            UserAction.UPDATED, SandboxVenvBinding, binding.org_id, binding.pk, venv.get("name")
        )
        libs_lock = self._libs_locks(request, [binding]).get(binding.pk)
        return Response(self._as_response(venv, binding, libs_lock))

    def destroy(self, request: Request, pk: str) -> Response:
        """Move a venv no live tool or node runs in to the recycle bin.

        Raises:
            Http404: No venv with this id in the active org.
            VenvInUseError: A live tool or node runs in it. Rendered as 409.
        """
        self.service_class().delete(self._get_binding_or_404(pk), request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post", "delete"], url_path="default")
    def default(self, request: Request, pk: str) -> Response:
        """Make this venv the organization's default (POST), or take the mark off (DELETE).

        Idempotent both ways, like `favorite/`. Only a change of the mark is recorded.

        Raises:
            Http404: No venv with this id in the active org.
            FailedVenvCannotBeDefaultError: POST on a venv whose build failed. Rendered as 409.
        """
        binding = self._get_binding_or_404(pk)
        service = self.service_class()
        if request.method == "POST":
            changed = service.set_default(binding)
        else:
            changed = service.clear_default(binding)
        if changed:
            _record_binding_action(
                UserAction.UPDATED,
                SandboxVenvBinding,
                binding.org_id,
                binding.pk,
                service.name(binding),
            )
        return Response(status=status.HTTP_200_OK)

    def _get_binding_or_404(self, pk: str) -> SandboxVenvBinding:
        return get_object_or_404(self.get_queryset().select_related("created_by"), pk=pk)

    def _libs_locks(
        self, request: Request, bindings: Sequence[SandboxVenvBinding]
    ) -> dict[int, str]:
        """Why the caller cannot change the libraries of each venv, keyed by binding id.

        A venv no granted code runs in, or whose grants the caller holds, has no entry.
        The locks of all `bindings` are read in one query per code slot.
        """
        actor = GrantActor.for_request(request)
        locks = grant_locks_for_venvs(
            [binding.pk for binding in bindings], org_id=self.get_active_org_id()
        )
        messages = {
            binding_id: libs_lock_message(actor, lock) for binding_id, lock in locks.items()
        }
        return {binding_id: message for binding_id, message in messages.items() if message}

    def _as_response(self, item: dict, binding: SandboxVenvBinding, libs_lock: str | None) -> dict:
        """Replace the upstream id with the binding's own, and add its owner.

        Callers address a venv by its binding: that is the row carrying the
        organization allowed to reach it, and the sandbox's id never leaves here.
        `libs_lock` says why the caller may not change the venv's libraries, if so.
        """
        item["id"] = binding.pk
        item["owner"] = serialize_owner(binding)
        item["is_favorite"] = bool(getattr(binding, "is_favorite", False))
        item["is_default"] = binding.is_default
        item["libs_lock"] = libs_lock
        return item


@extend_schema_view(
    import_entity=extend_schema(**CUSTOM_LIBRARY_IMPORT_POST),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class SandboxCustomLibraryBindingViewSet(
    FavoriteActionMixin, TransferActionsMixin, OrgScopedViewSetMixin, GenericViewSet
):
    """Custom libraries as this API exposes them: addressed by their binding, never
    by the sandbox's own id. The upstream id stays inside this package.

    Records its own creates and deletes as user actions, as venvs do: the binding has
    no name, so the middleware's fallback could name none.
    """

    queryset = SandboxCustomLibraryBinding.objects.all()
    service_class = CustomLibraryService
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.CUSTOM_LIBRARIES
    rbac_action_map = {**DEFAULT_ACTION_MAP, **TRANSFER_ACTION_MAP, **FAVORITE_ACTION_MAP}
    export_job_main_entity = TransferJob.MainEntity.CUSTOM_LIBRARY
    import_export_service = ViewSetImportExportService(EntityType.CUSTOM_LIBRARY)
    favorites_related_name = "favorited_custom_libraries"
    lookup_value_regex = "[0-9]+"

    def list(self, request: Request) -> Response:
        page, pairs = self.service_class().list_page(
            self.get_queryset().select_related("created_by"),
            limit=request.query_params.get("limit"),
            offset=request.query_params.get("offset"),
        )
        page["result"] = [self._as_response(library, binding) for library, binding in pairs]
        return Response(page)

    def retrieve(self, request: Request, pk: str) -> Response:
        binding = self._get_binding_or_404(pk)
        return Response(self._as_response(self.service_class().retrieve(binding), binding))

    def create(self, request: Request) -> Response:
        """Create a library from an uploaded wheel, which names it.

        Raises:
            ValidationError: The request carries no file.
        """
        file = request.FILES.get("file")
        if file is None:
            raise ValidationError({"file": "No file was uploaded."})
        binding, library = self.service_class().create(
            file,
            org_id=self.get_active_org_id(),
            created_by=resolve_author(request.user),
        )
        _record_binding_action(
            UserAction.CREATED,
            SandboxCustomLibraryBinding,
            binding.org_id,
            binding.pk,
            library.get("name"),
        )
        return Response(self._as_response(library, binding), status=status.HTTP_201_CREATED)

    def destroy(self, request: Request, pk: str) -> Response:
        """Delete a library no live venv installs, for good: libraries have no recycle bin.

        Raises:
            Http404: No library with this id in the active org.
            CustomLibraryInUseError: A live venv installs it. Rendered as 409.
            ClientConflictError: The sandbox's own check found a venv naming it, one
                created during this delete. Rendered as 409.
        """
        binding = self._get_binding_or_404(pk)
        # The delete clears the binding's pk.
        binding_id = binding.pk
        name = self.service_class().delete(binding)
        _record_binding_action(
            UserAction.DELETED, SandboxCustomLibraryBinding, binding.org_id, binding_id, name
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _get_binding_or_404(self, pk: str) -> SandboxCustomLibraryBinding:
        return get_object_or_404(self.get_queryset().select_related("created_by"), pk=pk)

    def _as_response(self, item: dict, binding: SandboxCustomLibraryBinding) -> dict:
        """Replace the upstream id with the binding's own, and add its owner and the caller's favorite mark."""
        item["id"] = binding.pk
        item["owner"] = serialize_owner(binding)
        item["is_favorite"] = bool(getattr(binding, "is_favorite", False))
        return item


class SandboxWheelViewSet(OrgScopedServiceViewSetMixin, GenericViewSet):
    """The versions of one custom library.

    Addressed only under their library, and scoped by its binding: a library the
    active org does not own is a 404 before the sandbox is asked anything. The
    sandbox's wheel ids are passed through, because they mean nothing outside the
    library that the caller already had to own.

    An upload or a delete is recorded as an update of the library (`_record_library_change`).
    """

    service_class = CustomLibraryService
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.CUSTOM_LIBRARIES
    rbac_action_map = {**DEFAULT_ACTION_MAP, "download": Permission.READ}
    lookup_value_regex = "[0-9]+"

    def list(self, request: Request, library_pk: str) -> Response:
        return Response(self.service_class().list_wheels(self._get_library_or_404(library_pk)))

    def retrieve(self, request: Request, library_pk: str, pk: str) -> Response:
        binding = self._get_library_or_404(library_pk)
        return Response(self.service_class().retrieve_wheel(binding, pk))

    def create(self, request: Request, library_pk: str) -> Response:
        """Upload a wheel or a source archive as a new version.

        Raises:
            Http404: No library with this id in the active org.
            ValidationError: The request carries no file.
        """
        binding = self._get_library_or_404(library_pk)
        file = request.FILES.get("file")
        if file is None:
            raise ValidationError({"file": "No file was uploaded."})
        service = self.service_class()
        wheel = service.upload_wheel(binding, file)
        _record_library_change(service, binding)
        return Response(wheel, status=status.HTTP_201_CREATED)

    def destroy(self, request: Request, library_pk: str, pk: str) -> Response:
        binding = self._get_library_or_404(library_pk)
        service = self.service_class()
        service.remove_wheel(binding, pk)
        _record_library_change(service, binding)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="file")
    def download(self, request: Request, library_pk: str, pk: str) -> HttpResponse:
        """Hand back the wheel itself, named the way the sandbox named it."""
        binding = self._get_library_or_404(library_pk)
        content, disposition = self.service_class().download_wheel(binding, pk)
        response = HttpResponse(content, content_type="application/octet-stream")
        if disposition:
            response["Content-Disposition"] = disposition
        return response

    def _get_library_or_404(self, library_pk: str) -> SandboxCustomLibraryBinding:
        return self.get_in_active_org_or_404(SandboxCustomLibraryBinding, library_pk)


def _record_binding_action(
    action: str,
    binding_model: type[AbstractBinding],
    org_id: int,
    binding_id: int,
    name: str | None,
) -> None:
    """Record a write to a venv or custom library under its binding's id, the one this
    API exposes, and the name the sandbox stored."""
    record_user_action(
        action=action,
        org_id=org_id,
        target_description=TargetDescription(
            type=target_type(binding_model), id=str(binding_id), name=name
        ),
    )


def _record_library_change(
    service: CustomLibraryService, binding: SandboxCustomLibraryBinding
) -> None:
    """Record a wheel uploaded or deleted as an update of its library.

    A wheel has no row here and is reached only under its library, so, as a RAG change
    is recorded on its collection, the record names the library. Reading the library's
    name costs a sandbox call, made only while the trail is on.
    """
    if not settings.USER_AUDIT_TRAIL_ENABLED:
        return
    _record_binding_action(
        UserAction.UPDATED,
        SandboxCustomLibraryBinding,
        binding.org_id,
        binding.pk,
        service.name(binding),
    )
