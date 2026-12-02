import json
from collections.abc import Iterator
from functools import cached_property

from django.db.models import Exists, OuterRef
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import HasOrgPermission
from rbac.access.resolver import PermissionResolver
from rbac.authorship import (
    authorship_prefetches,
    record_last_edit,
    resolve_author,
    user_summaries_by_id,
)
from rbac.models import ApiKey
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet
from src.shared.models import UserAction
from tables.exceptions import NotInRecycleBinError
from tables.models import GraphStorageFile, StorageFile
from tables.models.graph_models import Graph
from tables.serializers.recycle_bin_serializers import (
    RecycleBinBulkPurgeResponseSerializer,
    RecycleBinBulkRequestSerializer,
    RecycleBinBulkRestoreResponseSerializer,
    RecycleBinContentsSerializer,
)
from tables.serializers.storage_serializers import (
    GraphStorageFileSerializer,
    StorageAddToGraphSerializer,
    StorageBulkDeleteSerializer,
    StorageCopySerializer,
    StorageDownloadZipSerializer,
    StorageFilesByIdsQuerySerializer,
    StorageFileSerializer,
    StorageGraphFilesQuerySerializer,
    StorageMkdirSerializer,
    StorageMoveSerializer,
    StoragePathQuerySerializer,
    StorageRecycleBinEntrySerializer,
    StorageRecycleBinPageSerializer,
    StorageRemoveFromGraphSerializer,
    StorageRenameSerializer,
    StorageSearchQuerySerializer,
    StorageTreeQuerySerializer,
    StorageUploadLimitsResponseSerializer,
    StorageUsageRequestSerializer,
)
from tables.services.storage_service import get_storage_manager
from tables.services.storage_service import upload as upload_service
from tables.services.storage_service.access import StorageAccess
from tables.services.storage_service.dataclasses import FolderInfo
from tables.services.storage_service.recycle_bin import ENTRY_ORDERINGS, StorageRecycleBinService
from tables.services.storage_service.usage import find_storage_usage
from tables.swagger_schemas.storage_schema import (
    STORAGE_ADD_TO_GRAPH_SWAGGER,
    STORAGE_COPY_SWAGGER,
    STORAGE_DELETE_SWAGGER,
    STORAGE_DOWNLOAD_SWAGGER,
    STORAGE_DOWNLOAD_ZIP_SWAGGER,
    STORAGE_FILES_BY_IDS_SWAGGER,
    STORAGE_GRAPH_FILES_SWAGGER,
    STORAGE_INFO_SWAGGER,
    STORAGE_LIST_SWAGGER,
    STORAGE_MKDIR_SWAGGER,
    STORAGE_MOVE_SWAGGER,
    STORAGE_PREVIEW_SWAGGER,
    STORAGE_RECYCLE_BIN_CONTENTS_SWAGGER,
    STORAGE_REMOVE_FROM_GRAPH_SWAGGER,
    STORAGE_RENAME_SWAGGER,
    STORAGE_SEARCH_SWAGGER,
    STORAGE_TREE_SWAGGER,
    STORAGE_UPLOAD_LIMITS_SWAGGER,
    STORAGE_USAGE_SWAGGER,
)
from tables.views.recycle_bin_mixins import (
    PURGE_ACTIONS,
    RECYCLE_BIN_ACTION_MAP,
    RecycleBinPagination,
    purge_permissions,
    request_actor,
)
from tables.views.role_access_mixin import _STORAGE_ROLE_ACCESS_SCHEMA, RoleAccessActionMixin
from tables.views.storage_bin_purge_access import StorageBinPurgeAccess
from user_audit.context import mark_request_handled
from user_audit.read_only import reads_only
from user_audit.recorder import record_user_action

_USER_ID_KEYS = ("created_by", "last_edited_by")

# NOTE: nginx's default proxy buffer holds every response header in 4 KB, so the zip
# manifest stays under half of it: it counts every skipped file and names as many as
# fit. Should the client need every name, move the manifest into the response body.
_ZIP_MANIFEST_MAX_BYTES = 2048


def _zip_manifest(skipped: list[StorageFile]) -> str:
    """The `X-Download-Manifest` header: how many files were left out, and the paths that fit."""
    names: list[str] = []
    manifest = json.dumps({"skipped": {"count": len(skipped), "names": names}})
    for row in skipped:
        longer = json.dumps({"skipped": {"count": len(skipped), "names": [*names, row.path]}})
        if len(longer) > _ZIP_MANIFEST_MAX_BYTES:
            break
        names.append(row.path)
        manifest = longer
    return manifest


def _replace_user_ids_with_summaries(entries: list[dict], request) -> None:
    """Swap, in place, the author and editor ids in each entry for their user summaries.

    The storage manager reports `created_by` and `last_edited_by` as ids; this renders
    them for the response. Folder `children` are walked recursively and every author
    and editor loads in one query. A user deleted since renders as None.
    """
    all_entries = list(_with_descendants(entries))
    summaries = user_summaries_by_id(
        (entry[key] for entry in all_entries for key in _USER_ID_KEYS), request
    )
    for entry in all_entries:
        for key in _USER_ID_KEYS:
            entry[key] = summaries.get(entry[key])


def _with_descendants(entries: list[dict]) -> Iterator[dict]:
    for entry in entries:
        yield entry
        yield from _with_descendants(entry.get("children") or [])


def _transfer_response(from_path: str, to_path: str, recycle_bin_purged: list[dict]) -> dict:
    return {
        "from": from_path,
        "to": to_path,
        "success": True,
        "recycle_bin_purged": recycle_bin_purged,
    }


def _record_flows_updated(graphs: list[Graph]) -> None:
    """Record each flow whose attached files changed as updated, or mark a request that
    changed none handled.

    A link has no name a reader would know it by, so its change is recorded on the flow
    it belongs to, as `LastEditTracker` records an unnamed row's change on its owner.
    """
    for graph in graphs:
        record_user_action(action=UserAction.UPDATED, org_id=graph.org_id, target=graph)
    if not graphs:
        mark_request_handled()


class StorageAPIView(OrgScopedResolverMixin, RoleAccessActionMixin, ViewSet):
    # Authenticates with the project defaults, so every credential the API accepts
    # (plugin service accounts included) reaches storage under its own permissions.
    # The upload stream app authenticates with this view's classes too.
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FILES
    rbac_action_map = {
        "list_files": Permission.READ,
        "info": Permission.READ,
        "download": Permission.EXPORT,
        "preview": Permission.READ,
        "tree": Permission.READ,
        "graph_files": Permission.READ,
        "files_by_ids": Permission.READ,
        "search": Permission.READ,
        "upload_limits": Permission.READ,
        "download_zip": Permission.EXPORT,
        # Served by storage_upload_stream_view (raw ASGI); overwrites also need UPDATE there.
        "upload_stream": Permission.CREATE,
        "mkdir": Permission.CREATE,
        "add_to_graph": Permission.READ,
        "rename": Permission.UPDATE,
        "move": Permission.UPDATE,
        # Export on what is copied; the destination folder is asked for Create on its own.
        "copy": Permission.EXPORT,
        "delete_file": Permission.DELETE,
        "usage": Permission.READ,
        "remove_from_graph": Permission.READ,
        "role_access": Permission.READ,
        **RECYCLE_BIN_ACTION_MAP,
    }

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.manager = get_storage_manager()

    @cached_property
    def _access(self) -> StorageAccess:
        return StorageAccess(EntityPermissionResolver.for_request(self.request))

    def _item_at(self, path: str, *, not_found: Exception, with_contents: bool = False):
        """Return the item at `path`, requiring the endpoint's action on it (`rbac_action_map`).

        An item the caller cannot view raises `not_found`, the endpoint's answer for a
        missing path, before anything else is checked about it.
        """
        action = self.rbac_action_map[self.action]
        found = self._access.items([path], action, with_contents=with_contents)
        if path not in found:
            raise not_found
        return found[path]

    def _listed_folder(self, org_id: int, path: str, not_found: Exception):
        """Return the info of the folder at `path` the caller may list: one they can view,
        pass through on the way to something they can view, or upload into.

        The folder is asked first, then `path` as the manager reads it; the first one shown
        to the caller answers, so a hidden item never stands in for a shown one of its name.
        """
        for form in dict.fromkeys([f"{path.rstrip('/')}/", path]):
            try:
                info = self.manager.info(org_id, form)
            except FileNotFoundError:
                continue
            if self._access.appearance(info.path).shown:
                return info
        raise not_found

    def _assert_cross_org_superadmin(self, request, src_org_id) -> bool:
        """True when this is a cross-org transfer; such transfers require
        superadmin (operating across organizations is a platform action) signed
        in with a session: an API key acts only in its own org.

        The transfer serializer guarantees both org ids or neither, and that they differ.
        """
        cross_org = src_org_id is not None
        # TODO: refactor by checking permision of READ in src_org_id then check permission of
        # CREATE in dst_org_id, Part of cross-org RBAC feature
        if cross_org and not getattr(request.user, "is_superadmin", False):
            raise PermissionDenied("Cross-organization file transfer requires superadmin.")
        if cross_org and isinstance(request.auth, ApiKey):
            raise PermissionDenied("Cross-organization file transfer is not available to API keys.")
        return cross_org

    @extend_schema(**STORAGE_LIST_SWAGGER)
    @action(detail=False, methods=["get"], url_path="list")
    def list_files(self, request):
        org_id = self.get_active_org_id()
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        prefix = params.validated_data["path"]

        if prefix:
            self._listed_folder(
                org_id, prefix, NotFound({"path": f"Path does not exist: {prefix}"})
            )

        items = [item.to_dict() for item in self.manager.list_(org_id, prefix, access=self._access)]
        _replace_user_ids_with_summaries(items, request)
        return Response({"path": prefix, "items": items})

    @extend_schema(**STORAGE_INFO_SWAGGER)
    @action(detail=False, methods=["get"], url_path="info")
    def info(self, request):
        org_id = self.get_active_org_id()
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        path = params.validated_data["path"]
        not_found = NotFound({"path": f"File does not exist: {path}"})
        item = self._item_at(path, not_found=not_found)

        try:
            data = self.manager.info(org_id, item.path)
        except FileNotFoundError as e:
            raise not_found from e

        response = data.to_dict()
        _replace_user_ids_with_summaries([response], request)

        graph_path = item.path

        # Names of related flows are always shown; the id only of a flow the caller may view.
        attached_flows = Graph.objects.filter(
            storage_files__storage_file__path=graph_path,
            storage_files__storage_file__org_id=org_id,
        )
        viewable = EntityPermissionResolver.for_request(request).accessible(kind_for("flow"))
        rows = attached_flows.annotate(
            viewable=Exists(viewable.filter(pk=OuterRef("pk")))
        ).values_list("id", "name", "viewable")
        response["graphs"] = [
            {"id": flow_id if is_viewable else None, "name": name}
            for flow_id, name, is_viewable in rows
        ]
        return Response(response)

    @extend_schema(**_STORAGE_ROLE_ACCESS_SCHEMA)
    @action(detail=False, methods=["get"], url_path="role-access")
    def role_access(self, request):
        """Who has access to the file or folder at `?path=`: the path form of the item action."""
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        path = params.validated_data["path"]
        item = self._item_at(path, not_found=NotFound({"path": f"File does not exist: {path}"}))
        return self._role_access_response(kind_for("file"), item)

    def _file_content_response(self, request, disposition: str) -> HttpResponse:
        org_id = self.get_active_org_id()
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        path = params.validated_data["path"]
        not_found = NotFound({"path": f"File does not exist: {path}"})
        item = self._item_at(path, not_found=not_found)

        try:
            download = self.manager.download(org_id, item.path, request.headers.get("Range"))
        except FileNotFoundError as e:
            raise not_found from e

        filename = path.rstrip("/").split("/")[-1] if path else "file"
        response = HttpResponse(
            download.content,
            content_type="application/octet-stream",
            status=status.HTTP_206_PARTIAL_CONTENT
            if download.content_range
            else status.HTTP_200_OK,
        )
        response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        response["Accept-Ranges"] = "bytes"
        if download.content_range:
            response["Content-Range"] = download.content_range
        return response

    @extend_schema(**STORAGE_DOWNLOAD_SWAGGER)
    @action(detail=False, methods=["get"], url_path="download")
    def download(self, request):
        return self._file_content_response(request, "attachment")

    @extend_schema(**STORAGE_PREVIEW_SWAGGER)
    @action(detail=False, methods=["get"], url_path="preview")
    def preview(self, request):
        return self._file_content_response(request, "inline")

    @extend_schema(**STORAGE_DOWNLOAD_ZIP_SWAGGER)
    @action(detail=False, methods=["post"], url_path="download-zip")
    @reads_only
    def download_zip(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageDownloadZipSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        paths = serializer.validated_data["paths"]

        try:
            zip_filename, zip_chunks, skipped = self.manager.download_zip(
                org_id, paths, access=self._access
            )
            response = HttpResponse(b"".join(zip_chunks), content_type="application/zip")
        except FileNotFoundError as e:
            raise ValidationError({"paths": str(e)}) from e

        response["Content-Disposition"] = f'attachment; filename="{zip_filename}"'
        # Only files the caller can view are ever left out by name; nothing they cannot
        # view is packed, named or counted.
        response["X-Download-Manifest"] = _zip_manifest(skipped)
        return response

    @extend_schema(**STORAGE_MKDIR_SWAGGER)
    @action(detail=False, methods=["post"], url_path="mkdir")
    def mkdir(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageMkdirSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # A name taken by an item the caller does not know of stays with it; the new
        # folder gets a free "#N" name. Then Create in the folder it goes into.
        path = self._access.clear_path(serializer.validated_data["path"], is_folder=True)
        self._access.require_create_in(path.rpartition("/")[0])

        try:
            self.manager.info(org_id, path)
            return Response(
                {"detail": f"Path already exists: {path}"},
                status=status.HTTP_409_CONFLICT,
            )
        except FileNotFoundError:
            pass
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e

        try:
            self.manager.mkdir(org_id, path, user=request.user)
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        return Response({"path": path, "created": True}, status=status.HTTP_201_CREATED)

    @extend_schema(**STORAGE_DELETE_SWAGGER)
    @action(detail=False, methods=["delete"], url_path="delete")
    def delete_file(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageBulkDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        paths = serializer.validated_data["paths"]
        # All or nothing, folders with everything inside. A path the caller cannot view is
        # skipped like a path with nothing at it.
        deletable = self._access.items(paths, Permission.DELETE, with_contents=True)
        # Each binned entry records itself; a path with nothing live at it records nothing.
        mark_request_handled()

        for path in [path for path in paths if path in deletable]:
            try:
                self.manager.delete(org_id, deletable[path].path, user=request.user)
            except ValueError as e:
                raise ValidationError({"detail": str(e)}) from e

        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(**STORAGE_USAGE_SWAGGER)
    @action(detail=False, methods=["post"], url_path="usage")
    @reads_only
    def usage(self, request):
        """Report what deleting the paths would unlink; `used` is always true, `items` only with READ on that type."""
        org_id = self.get_active_org_id()
        serializer = StorageUsageRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        paths = serializer.validated_data["paths"]
        # A path the caller cannot view is used by nothing, like a path with nothing at it.
        viewable = self._access.items(paths, Permission.READ)
        usage = find_storage_usage(
            org_id, [viewable[path].path for path in paths if path in viewable]
        )
        effective_permissions = PermissionResolver().resolve(user=request.user, org_id=org_id)
        can_read_surfaces = effective_permissions.can(ResourceType.SURFACES, Permission.READ)
        entity_permissions = EntityPermissionResolver.for_request(request)

        def _named_report(entries: list[dict], kind_code: str) -> dict:
            # Names are shown to everyone; an id only of an item the caller can view.
            viewable_ids = set(
                entity_permissions.accessible(kind_for(kind_code))
                .filter(pk__in=[entry["id"] for entry in entries])
                .values_list("pk", flat=True)
            )
            return {
                "used": bool(entries),
                "items": [
                    {
                        "id": entry["id"] if entry["id"] in viewable_ids else None,
                        "name": entry["name"],
                    }
                    for entry in entries
                ],
            }

        return Response(
            {
                "flows": _named_report(usage.flows, "flow"),
                # `used` is the truth for everyone; names only for callers who could list them anyway.
                "surfaces": {
                    "used": bool(usage.surfaces),
                    "items": usage.surfaces if can_read_surfaces else [],
                },
                "agents": _named_report(usage.agents, "agent"),
            }
        )

    @extend_schema(**STORAGE_RENAME_SWAGGER)
    @action(detail=False, methods=["post"], url_path="rename")
    def rename(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageRenameSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from_path = serializer.validated_data["from"]
        # A rename into another folder is a move: everything inside travels with it.
        changes_folder = (
            serializer.validated_data["to"].rpartition("/")[0] != from_path.rpartition("/")[0]
        )
        source = self._item_at(
            from_path,
            not_found=ValidationError({"from": f"Source path does not exist: {from_path}"}),
            with_contents=changes_folder,
        )
        # The exact name is needed: a file and a folder of it alike keep it taken.
        to_path = self._access.clear_path(
            serializer.validated_data["to"],
            is_folder=source.item_type == "folder",
            exact_name=True,
        )
        if changes_folder:
            self._access.require_create_in(to_path.rpartition("/")[0])

        try:
            self.manager.rename(org_id, source.path, to_path, user=request.user)
        except FileNotFoundError as e:
            raise ValidationError({"from": f"Source path does not exist: {from_path}"}) from e
        except FileExistsError as e:
            raise ValidationError({"to": f"Destination already exists: {to_path}"}) from e
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e

        return Response({"from": from_path, "to": to_path, "success": True})

    @extend_schema(**STORAGE_MOVE_SWAGGER)
    @action(detail=False, methods=["post"], url_path="move")
    def move(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageMoveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from_path = serializer.validated_data["from"]
        to_path = serializer.validated_data["to"]
        src_org_id = serializer.validated_data.get("source_org_id")
        dst_org_id = serializer.validated_data.get("destination_org_id")

        recycle_bin_purged = []
        try:
            if self._assert_cross_org_superadmin(request, src_org_id):
                bin_access = StorageBinPurgeAccess.for_request(request, dst_org_id)
                purged = self.manager.move_cross_org(
                    src_org_id,
                    from_path,
                    dst_org_id,
                    to_path,
                    user=request.user,
                    bin_purge=bin_access.grant,
                )
                recycle_bin_purged = bin_access.render(purged)
            else:
                # All or nothing: the item and everything inside it, then the destination.
                source = self._item_at(
                    from_path,
                    not_found=ValidationError({"from": f"Source path does not exist: {from_path}"}),
                    with_contents=True,
                )
                to_path = self._access.clear_path(to_path, is_folder=True, into=True)
                self._access.require_create_in(to_path)
                # Within one org a move adds no bytes, so it never purges.
                self.manager.move(org_id, source.path, to_path, user=request.user)
        except FileNotFoundError as e:
            raise ValidationError({"from": f"Source path does not exist: {from_path}"}) from e
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e

        return Response(_transfer_response(from_path, to_path, recycle_bin_purged))

    @extend_schema(**STORAGE_COPY_SWAGGER)
    @action(detail=False, methods=["post"], url_path="copy")
    def copy(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageCopySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from_path = serializer.validated_data["from"]
        to_path = serializer.validated_data["to"]
        src_org_id = serializer.validated_data.get("source_org_id")
        dst_org_id = serializer.validated_data.get("destination_org_id")

        try:
            if self._assert_cross_org_superadmin(request, src_org_id):
                bin_access = StorageBinPurgeAccess.for_request(request, dst_org_id)
                purged = self.manager.copy_cross_org(
                    src_org_id,
                    from_path,
                    dst_org_id,
                    to_path,
                    user=request.user,
                    bin_purge=bin_access.grant,
                )
            else:
                source = self._item_at(
                    from_path,
                    not_found=ValidationError({"from": f"Source path does not exist: {from_path}"}),
                )
                to_path = self._access.clear_path(to_path, is_folder=True, into=True)
                self._access.require_create_in(to_path)
                bin_access = StorageBinPurgeAccess.for_request(request, org_id)
                # A folder is copied with what the caller may Export inside it.
                purged = self.manager.copy(
                    org_id,
                    source.path,
                    to_path,
                    user=request.user,
                    bin_purge=bin_access.grant,
                    access=self._access,
                )
        except FileNotFoundError as e:
            raise ValidationError({"from": f"Source path does not exist: {from_path}"}) from e
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e

        return Response(_transfer_response(from_path, to_path, bin_access.render(purged)))

    @extend_schema(**STORAGE_ADD_TO_GRAPH_SWAGGER)
    @action(detail=False, methods=["post"], url_path="add-to-graph")
    def add_to_graph(self, request):
        org_id = self.get_active_org_id()
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.UPDATE)
        serializer = StorageAddToGraphSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        paths = serializer.validated_data["paths"]
        requested_graph_ids = serializer.validated_data["graph_ids"]
        # Graphs must live in the active org. A cross-org or non-existent id is
        # rejected identically (no existence leak)
        graphs = list(Graph.objects.filter(id__in=requested_graph_ids, org_id=org_id))
        graph_ids = [graph.id for graph in graphs]
        missing = set(requested_graph_ids) - set(graph_ids)
        if missing:
            raise ValidationError({"graph_ids": f"Graphs not found: {sorted(missing)}"})

        results = []
        attached_graph_ids = set()

        for path in paths:
            try:
                path_info = self.manager.info(org_id, path)
            except FileNotFoundError as e:
                raise ValidationError({"paths": f"Path does not exist: {path}"}) from e

            if isinstance(path_info, FolderInfo) and not path.endswith("/"):
                path = path + "/"

            sf, created = StorageFile.objects.get_or_create(
                org_id=org_id,
                path=path,
                defaults={"created_by": resolve_author(request.user)},
            )
            if created:
                record_last_edit(sf, request.user)

            for graph_id in graph_ids:
                obj, attached = GraphStorageFile.objects.get_or_create(
                    graph_id=graph_id, storage_file=sf
                )
                results.append(obj)
                if attached:
                    attached_graph_ids.add(graph_id)

        _record_flows_updated([graph for graph in graphs if graph.id in attached_graph_ids])
        return Response(
            GraphStorageFileSerializer(results, many=True).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(**STORAGE_REMOVE_FROM_GRAPH_SWAGGER)
    @action(detail=False, methods=["delete"], url_path="remove-from-graph")
    def remove_from_graph(self, request):
        org_id = self.get_active_org_id()
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.UPDATE)
        serializer = StorageRemoveFromGraphSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        paths = serializer.validated_data["paths"]
        graph_ids = serializer.validated_data["graph_ids"]

        normalized_paths = {path for p in paths for path in (p, p.rstrip("/"), p.rstrip("/") + "/")}

        links = GraphStorageFile.objects.filter(
            graph_id__in=graph_ids,
            storage_file__path__in=normalized_paths,
            storage_file__org_id=org_id,
        )
        detached_graphs = list(Graph.objects.filter(pk__in=links.values("graph_id")))
        links.delete()
        _record_flows_updated(detached_graphs)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(**STORAGE_TREE_SWAGGER)
    @action(detail=False, methods=["get"], url_path="tree")
    def tree(self, request):
        org_id = self.get_active_org_id()
        params = StorageTreeQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        prefix = params.validated_data["path"]
        max_depth = params.validated_data.get("max_depth")

        if prefix:
            info = self._listed_folder(
                org_id, prefix, NotFound({"path": f"Path does not exist: {prefix}"})
            )
            if not isinstance(info, FolderInfo):
                raise ValidationError({"path": "tree requires a folder path"})

        root, truncated = self.manager.list_tree(
            org_id, prefix, max_depth=max_depth, access=self._access
        )
        tree = root.to_dict()
        _replace_user_ids_with_summaries([tree], request)
        return Response({"path": prefix, "truncated": truncated, "tree": tree})

    @extend_schema(**STORAGE_GRAPH_FILES_SWAGGER)
    @action(detail=False, methods=["get"], url_path="graph-files")
    def graph_files(self, request):
        org_id = self.get_active_org_id()
        # Checked before the graph lookup: otherwise a caller who cannot read flows
        # could tell existing graph ids (200) from missing ones (404).
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.READ)
        params = StorageGraphFilesQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        graph_id = params.validated_data["graph_id"]

        # Graph must live in the active org (404 otherwise — no existence leak).
        if not Graph.objects.filter(id=graph_id, org_id=org_id).exists():
            raise NotFound({"graph_id": f"Graph not found: {graph_id}"})

        qs = (
            GraphStorageFile.objects.filter(graph_id=graph_id, storage_file__org_id=org_id)
            .select_related("storage_file")
            .order_by("added_at")
        )
        return Response(GraphStorageFileSerializer(qs, many=True).data)

    @extend_schema(**STORAGE_FILES_BY_IDS_SWAGGER)
    @action(detail=False, methods=["get"], url_path="files")
    def files_by_ids(self, request):
        org_id = self.get_active_org_id()
        params = StorageFilesByIdsQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        # An id the caller cannot view is left out, like an id with nothing stored at it.
        qs = self._access._viewable_stored(
            StorageFile.objects.filter(org_id=org_id, id__in=params.validated_data["ids"])
        ).prefetch_related(*authorship_prefetches())
        return Response(StorageFileSerializer(qs, many=True, context={"request": request}).data)

    @extend_schema(**STORAGE_SEARCH_SWAGGER)
    @action(detail=False, methods=["get"], url_path="search")
    def search(self, request):
        org_id = self.get_active_org_id()
        params = StorageSearchQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        results, total = self.manager.search(
            org_id,
            q=params.validated_data["q"],
            path=params.validated_data["path"],
            limit=params.validated_data["limit"],
            offset=params.validated_data["offset"],
            access=self._access,
        )
        _replace_user_ids_with_summaries(results, request)
        return Response(
            {
                "total": total,
                "offset": params.validated_data["offset"],
                "limit": params.validated_data["limit"],
                "results": results,
            }
        )

    @extend_schema(**STORAGE_UPLOAD_LIMITS_SWAGGER)
    @action(detail=False, methods=["get"], url_path="upload-limits")
    def upload_limits(self, request):
        limits = upload_service.upload_limits(self.get_active_org_id())
        return Response(StorageUploadLimitsResponseSerializer(limits).data)

    @extend_schema(
        request=None,
        parameters=[
            OpenApiParameter("limit", int),
            OpenApiParameter("offset", int),
            OpenApiParameter("search", str, description="Part of the item's own name"),
            OpenApiParameter(
                "item_type", str, enum=["file", "folder"], description="Only files or folders"
            ),
            OpenApiParameter(
                "ordering", str, enum=list(ENTRY_ORDERINGS), description="Default: -deleted_at"
            ),
        ],
        responses=StorageRecycleBinPageSerializer,
    )
    @action(detail=False, methods=["get"], url_path="recycle-bin")
    def recycle_bin(self, request):
        # Paged: loose deleted files can be thousands.
        paginator = RecycleBinPagination()
        org_id = self.get_active_org_id()
        rows = StorageRecycleBinService.entry_rows(
            org_id,
            search=request.query_params.get("search", "").strip(),
            ordering=request.query_params.get("ordering", "-deleted_at"),
            item_type=request.query_params.get("item_type", ""),
            viewable=self._access.viewable,
        )
        page = paginator.paginate_queryset(rows, request, view=self)
        entries = StorageRecycleBinService.to_entries(
            org_id, page, access=self._access, request=request
        )
        return paginator.get_paginated_response(
            StorageRecycleBinEntrySerializer(entries, many=True).data
        )

    @extend_schema(**STORAGE_RECYCLE_BIN_CONTENTS_SWAGGER)
    @action(detail=False, methods=["get"], url_path=r"recycle-bin/(?P<entry_id>\d+)/contents")
    def recycle_bin_contents(self, request, entry_id=None):
        contents = StorageRecycleBinService.contents_of(
            self.get_active_org_id(), int(entry_id), access=self._access
        )
        return Response(
            RecycleBinContentsSerializer(
                {
                    "contents": contents.named,
                    "hidden_contents": contents.hidden,
                    "contents_total": contents.total,
                }
            ).data
        )

    @extend_schema(
        request=RecycleBinBulkRequestSerializer, responses=RecycleBinBulkRestoreResponseSerializer
    )
    @action(detail=False, methods=["post"], url_path="recycle-bin/restore")
    def restore(self, request):
        """Restore the selected ids, or the whole bin with `all: true`. Failures are reported per item.

        An entry is restored only for a caller who could view it were it restored, and
        who may create in the folder it comes back to: an id they cannot view is not in
        the bin to them, and a missing Create refuses the whole request.
        """
        org_id = self.get_active_org_id()
        entry_ids = self._bulk_ids(request)
        checked_ids = self._restorable_entry_ids(org_id, entry_ids)
        # With `all: true` only the checked entries go, and one restored or purged by
        # someone else meanwhile is skipped rather than failing the request.
        result = StorageRecycleBinService(self.manager).restore_many(
            org_id,
            entry_ids,
            restorable=lambda entries: entries.filter(pk__in=checked_ids),
        )
        return Response(
            RecycleBinBulkRestoreResponseSerializer(
                {
                    "restored": [
                        {
                            "id": restored.object.pk,
                            "name": restored.object.path,
                            "renamed_from": restored.renamed_from,
                            # A file loses its links on delete (db_sync._delete_links_to).
                            "links_restored": False,
                        }
                        for restored in result.restored
                    ],
                    "failed": result.failed,
                }
            ).data
        )

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action in PURGE_ACTIONS:
            return purge_permissions(permissions)
        return permissions

    @extend_schema(
        request=RecycleBinBulkRequestSerializer, responses=RecycleBinBulkPurgeResponseSerializer
    )
    @action(detail=False, methods=["post"], url_path="recycle-bin/purge")
    def purge(self, request):
        """Delete the selected ids for good, or empty the bin with `all: true`. Superadmin only, never an API key."""
        result = StorageRecycleBinService(self.manager).purge_many(
            self.get_active_org_id(), self._bulk_ids(request), actor=request_actor(request)
        )
        return Response(
            RecycleBinBulkPurgeResponseSerializer(
                {"purged": result.purged, "failed": result.failed}
            ).data
        )

    @staticmethod
    def _bulk_ids(request) -> list[int] | None:
        serializer = RecycleBinBulkRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return None if serializer.validated_data["all"] else serializer.validated_data["ids"]

    def _viewable_bin_entries(self, org_id: int):
        """The org's top-level storage bin entries the caller could view were they restored."""
        return self._access.viewable(StorageRecycleBinService.top_level(org_id))

    def _restorable_entry_ids(self, org_id: int, entry_ids: list[int] | None) -> list[int]:
        """The bin entries checked for a restore: the ids asked for, or every viewable entry for None.

        Raises:
            NotInRecycleBinError: an id isn't an entry of the org's bin the caller can view.
            EntityPermissionDeniedError: the caller may not create in a folder an entry
                comes back to; names every such folder they can view, and nothing is
                restored.
        """
        viewable = self._viewable_bin_entries(org_id)
        if entry_ids is not None:
            viewable = viewable.filter(pk__in=entry_ids)
        entries = list(
            viewable.order_by("-soft_deleted_at", "path", "pk").values_list("pk", "parent_path")
        )
        if entry_ids is not None and len(entries) != len(set(entry_ids)):
            raise NotInRecycleBinError()
        self._access.require_create_in(*(parent_path or "" for _, parent_path in entries))
        return [entry_id for entry_id, _ in entries]
