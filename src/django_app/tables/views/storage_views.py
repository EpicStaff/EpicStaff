from collections.abc import Iterator

from django.http import StreamingHttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rbac.access.asserts import assert_org_permission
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
from tables.exceptions import StoragePathExists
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
from tables.utils.streaming import async_chunks
from tables.views.recycle_bin_mixins import (
    PURGE_ACTIONS,
    RECYCLE_BIN_ACTION_MAP,
    RecycleBinPagination,
    purge_permissions,
    request_actor,
)
from tables.views.storage_bin_purge_access import StorageBinPurgeAccess
from user_audit.context import mark_request_handled
from user_audit.read_only import reads_only
from user_audit.recorder import record_user_action
from utils.content_disposition import file_disposition

_USER_ID_KEYS = ("created_by", "last_edited_by")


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


class StorageAPIView(OrgScopedResolverMixin, ViewSet):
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
        "copy": Permission.UPDATE,
        "delete_file": Permission.DELETE,
        "usage": Permission.READ,
        "remove_from_graph": Permission.READ,
        **RECYCLE_BIN_ACTION_MAP,
    }

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.manager = get_storage_manager()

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
            try:
                self.manager.info(org_id, prefix)
            except FileNotFoundError as e:
                raise NotFound({"path": f"Path does not exist: {prefix}"}) from e

        items = [item.to_dict() for item in self.manager.list_(org_id, prefix)]
        _replace_user_ids_with_summaries(items, request)
        return Response({"path": prefix, "items": items})

    @extend_schema(**STORAGE_INFO_SWAGGER)
    @action(detail=False, methods=["get"], url_path="info")
    def info(self, request):
        org_id = self.get_active_org_id()
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        path = params.validated_data["path"]

        try:
            data = self.manager.info(org_id, path)
        except FileNotFoundError as e:
            raise NotFound({"path": f"File does not exist: {path}"}) from e

        response = data.to_dict()
        _replace_user_ids_with_summaries([response], request)

        graph_path = path
        if isinstance(data, FolderInfo) and not graph_path.endswith("/"):
            graph_path = graph_path + "/"

        effective_permissions = PermissionResolver().resolve(user=request.user, org_id=org_id)
        # Flow names only for callers who could list those flows anyway.
        if effective_permissions.can(ResourceType.FLOWS, Permission.READ):
            response["graphs"] = list(
                Graph.objects.filter(
                    storage_files__storage_file__path=graph_path,
                    storage_files__storage_file__org_id=org_id,
                ).values("id", "name")
            )
        else:
            response["graphs"] = []
        return Response(response)

    def _file_content_response(self, request, *, as_attachment: bool) -> StreamingHttpResponse:
        org_id = self.get_active_org_id()
        params = StoragePathQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        path = params.validated_data["path"]

        try:
            stream = self.manager.open_download(org_id, path, request.headers.get("Range"))
        except FileNotFoundError as e:
            raise NotFound({"path": f"File does not exist: {path}"}) from e

        filename = path.rstrip("/").split("/")[-1] if path else "file"
        response = StreamingHttpResponse(
            async_chunks(stream.chunks),
            content_type="application/octet-stream",
            status=status.HTTP_206_PARTIAL_CONTENT if stream.content_range else status.HTTP_200_OK,
        )
        response["Content-Length"] = str(stream.content_length)
        response["Content-Disposition"] = file_disposition(filename, as_attachment=as_attachment)
        response["Accept-Ranges"] = "bytes"
        if stream.content_range:
            response["Content-Range"] = stream.content_range
        return response

    @extend_schema(**STORAGE_DOWNLOAD_SWAGGER)
    @action(detail=False, methods=["get"], url_path="download")
    def download(self, request):
        return self._file_content_response(request, as_attachment=True)

    @extend_schema(**STORAGE_PREVIEW_SWAGGER)
    @action(detail=False, methods=["get"], url_path="preview")
    def preview(self, request):
        return self._file_content_response(request, as_attachment=False)

    @extend_schema(**STORAGE_DOWNLOAD_ZIP_SWAGGER)
    @action(detail=False, methods=["post"], url_path="download-zip")
    @reads_only
    def download_zip(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageDownloadZipSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        paths = serializer.validated_data["paths"]

        try:
            zip_filename, zip_chunks = self.manager.download_zip(org_id, paths)
        except (FileNotFoundError, ValueError) as e:
            raise ValidationError({"paths": str(e)}) from e

        response = StreamingHttpResponse(async_chunks(zip_chunks), content_type="application/zip")
        response["Content-Disposition"] = file_disposition(zip_filename, as_attachment=True)
        return response

    @extend_schema(**STORAGE_MKDIR_SWAGGER)
    @action(detail=False, methods=["post"], url_path="mkdir")
    def mkdir(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageMkdirSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        path = serializer.validated_data["path"]

        try:
            self.manager.info(org_id, path)
        except FileNotFoundError:
            pass
        except ValueError as e:
            raise ValidationError({"detail": str(e)}) from e
        else:
            raise StoragePathExists(path)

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
        # Each binned entry records itself; a path with nothing live at it records nothing.
        mark_request_handled()

        for path in serializer.validated_data["paths"]:
            try:
                self.manager.delete(org_id, path, user=request.user)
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

        usage = find_storage_usage(org_id, serializer.validated_data["paths"])
        effective_permissions = PermissionResolver().resolve(user=request.user, org_id=org_id)

        def _report(entries: list[dict], resource_type: ResourceType) -> dict:
            # `used` is the truth for everyone; names only for callers who could list them anyway.
            can_read = effective_permissions.can(resource_type, Permission.READ)
            return {"used": bool(entries), "items": entries if can_read else []}

        return Response(
            {
                "flows": _report(usage.flows, ResourceType.FLOWS),
                "surfaces": _report(usage.surfaces, ResourceType.SURFACES),
                "agents": _report(usage.agents, ResourceType.AGENTS),
            }
        )

    @extend_schema(**STORAGE_RENAME_SWAGGER)
    @action(detail=False, methods=["post"], url_path="rename")
    def rename(self, request):
        org_id = self.get_active_org_id()
        serializer = StorageRenameSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from_path = serializer.validated_data["from"]
        to_path = serializer.validated_data["to"]

        try:
            self.manager.rename(org_id, from_path, to_path, user=request.user)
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
                # Within one org a move adds no bytes, so it never purges.
                self.manager.move(org_id, from_path, to_path, user=request.user)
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
                bin_access = StorageBinPurgeAccess.for_request(request, org_id)
                purged = self.manager.copy(
                    org_id, from_path, to_path, user=request.user, bin_purge=bin_access.grant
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
            try:
                info = self.manager.info(org_id, prefix)
            except FileNotFoundError as e:
                raise NotFound({"path": f"Path does not exist: {prefix}"}) from e

            if not isinstance(info, FolderInfo):
                raise ValidationError({"path": "tree requires a folder path"})

        root, truncated = self.manager.list_tree(org_id, prefix, max_depth=max_depth)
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
        qs = StorageFile.objects.filter(
            org_id=org_id, id__in=params.validated_data["ids"]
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
        rows = StorageRecycleBinService.entry_rows(
            self.get_active_org_id(),
            search=request.query_params.get("search", "").strip(),
            ordering=request.query_params.get("ordering", "-deleted_at"),
            item_type=request.query_params.get("item_type", ""),
        )
        page = paginator.paginate_queryset(rows, request, view=self)
        entries = StorageRecycleBinService.to_entries(
            self.get_active_org_id(), page, request=request
        )
        return paginator.get_paginated_response(
            StorageRecycleBinEntrySerializer(entries, many=True).data
        )

    @extend_schema(**STORAGE_RECYCLE_BIN_CONTENTS_SWAGGER)
    @action(detail=False, methods=["get"], url_path=r"recycle-bin/(?P<entry_id>\d+)/contents")
    def recycle_bin_contents(self, request, entry_id=None):
        contents, total = StorageRecycleBinService.contents_of(
            self.get_active_org_id(), int(entry_id)
        )
        return Response(
            RecycleBinContentsSerializer(
                {"contents": contents, "hidden_contents": [], "contents_total": total}
            ).data
        )

    @extend_schema(
        request=RecycleBinBulkRequestSerializer, responses=RecycleBinBulkRestoreResponseSerializer
    )
    @action(detail=False, methods=["post"], url_path="recycle-bin/restore")
    def restore(self, request):
        """Restore the selected ids, or the whole bin with `all: true`. Failures are reported per item."""
        result = StorageRecycleBinService(self.manager).restore_many(
            self.get_active_org_id(), self._bulk_ids(request)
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
                            "created_flow": None,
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
