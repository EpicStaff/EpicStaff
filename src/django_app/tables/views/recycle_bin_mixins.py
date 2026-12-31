"""Recycle-bin actions for every viewset whose items can be restored."""

from django.db import transaction
from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin
from rbac.access.resolver import resolve_request_permissions
from rbac.models.api_key import ApiKey
from rbac.models.enums import Permission
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.serializers.recycle_bin_serializers import (
    RecycleBinBulkPurgeResponseSerializer,
    RecycleBinBulkRequestSerializer,
    RecycleBinBulkRestoreResponseSerializer,
    RecycleBinContentsSerializer,
    RecycleBinEntrySerializer,
    RestoreResultSerializer,
)
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.recycle_bin.bin_contents_service import BinContentsService
from tables.services.recycle_bin.bin_service import DEFAULT_ENTRY_ORDERING, RecycleBinService
from tables.services.recycle_bin.bulk_service import (
    RecycleBinBulkService,
    _assert_user_may_restore,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.presentation import BinPresentation, bin_presentations
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.recycle_bin.registry import BinResource, bin_resource_for, bin_resources
from tables.services.recycle_bin.restore_service import RestoreResult, RestoreService
from tables.swagger_schemas.recycle_bin_schemas import (
    RECYCLE_BIN_CONTENTS_GET,
    RECYCLE_BIN_LIST_GET,
)
from utils.pagination import DefaultLimitOffsetPagination

# Seeing the bin is a read and restoring brings an item back (a create). One bit
# per action, so the any-bit can() is exact. A restore that brings trigger nodes
# back also needs flows:USE, checked per item by TriggerNodeAccess, and one that brings
# code declaring secrets back needs secrets:USE (SecretCodeAccess). The purges are
# left out on purpose: they are superadmin-only (purge_permissions), and an
# unmapped action is denied, so a purge stays closed if a view ever loses that gate.
RECYCLE_BIN_ACTION_MAP = {
    "recycle_bin": Permission.READ,
    "recycle_bin_contents": Permission.READ,
    "restore": Permission.CREATE,
    "bulk_restore": Permission.CREATE,
}
# Purging is the one bin action that can't be undone, so only a superadmin may ask
# for it, and only from a user session. A file write over the storage quota is the
# one other way in: it purges the oldest storage entries for a session user with
# FILES:DELETE (StorageBinPurgeAccess), because the bin's bytes count toward the quota.
PURGE_ACTIONS = frozenset({"purge", "bulk_purge"})


class RecycleBinPagination(DefaultLimitOffsetPagination):
    """`?limit=`/`?offset=` paging of every bin list, storage's too.

    The limit is capped: every entry on a page costs its contents and details queries.
    """

    default_limit = 50
    max_limit = 100


class RecycleBinDestroyMixin:
    """`perform_destroy` bins the row and records the request user as who deleted it.

    RecycleBinActionsMixin includes it. Use it on its own on a viewset whose bin actions
    live on another viewset (flow versions: FlowVersionRecycleBinViewSet).
    """

    def perform_destroy(self, instance):
        move_to_recycle_bin(instance, self.request.user)


class RecycleBinActionsMixin(RecycleBinDestroyMixin):
    """Add the bin actions to a viewset: `recycle-bin/` (list), `<pk>/recycle-bin-contents/`
    ("Show all"), `<pk>/restore/`, `<pk>/purge/`, and the bulk `recycle-bin/restore/` and
    `recycle-bin/purge/`.

    The viewset sets `recycle_bin_resource_key` (a key of `bin_resources()` and
    `bin_presentations()`), merges RECYCLE_BIN_ACTION_MAP into its `rbac_action_map`,
    and has `get_active_org_id()` (every OrgScoped* mixin provides it). Every action
    starts from `_binned()`, so a row of another org, a live row, or a row the list
    hides (an item the caller could not View were it restored) is a 404. A restore
    asks that View plus Create on the type, which the viewset's gate checks.

    Both purges are superadmin-only and refuse API keys (403), as emptying the
    whole bin does: a purge can't be undone, so neither an org admin nor a leaked
    key may wipe the bin type by type. Listing and restoring follow the viewset's
    permission bits and stay open to API keys. A restore that brings trigger nodes
    back or live also needs flows:USE, and one that brings Python code declaring a
    secret back or live (a flow's nodes, a tool, the nodes a webhook trigger
    reconnects) also needs secrets:USE: a single restore is a 403, a bulk one reports
    the item as failed. The flows:USE check runs first. A flow version restored while
    its flow is in the bin comes back in a new flow, named in the result's `created_flow`
    (RestoreService, `restore_without_owner`).

    `perform_destroy` bins the row and records the request user as who deleted it.
    A viewset that overrides it, or deletes outside it (a bulk delete), calls
    move_to_recycle_bin itself.
    """

    recycle_bin_resource_key: str

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action in PURGE_ACTIONS:
            return purge_permissions(permissions)
        return permissions

    def _bin_resource(self) -> BinResource:
        return bin_resources()[self.recycle_bin_resource_key]

    def _bin_presentation(self) -> BinPresentation:
        return bin_presentations()[self.recycle_bin_resource_key]

    def _bin_viewer(self) -> EffectivePermissions:
        """The request user's permissions in the active org: what the bin may name for them."""
        return resolve_request_permissions(self.request)

    def _binned(self) -> QuerySet:
        """The org's bin entries of this resource the caller may see and act on.

        An item that takes per-item rules is one only if the caller could View it were
        it restored (its own rule, else the permissions for new items); every other action of the
        bin starts here, so a hidden entry answers like a missing one.
        """
        binned = RecycleBinService.binned(self._bin_resource(), self.get_active_org_id())
        kind = kind_for_model(self._bin_resource().model)
        if kind is None:
            return binned
        resolver = EntityPermissionResolver.for_request(self.request)
        return resolver.accessible(kind, queryset=binned, include_binned=True)

    def _assert_may_restore(self, roots) -> None:
        """Refuse restoring `roots`, bin entries of `_binned()`, beyond the bin's own checks.

        Nothing more by default. A viewset whose items follow another item overrides it.
        """

    def _get_binned_or_404(self, pk):
        # DRF's get_object_or_404 turns a non-numeric pk into a 404, not a 500.
        return get_object_or_404(self._binned(), pk=pk)

    @extend_schema(**RECYCLE_BIN_LIST_GET)
    @action(detail=False, methods=["get"], url_path="recycle-bin")
    def recycle_bin(self, request):
        # Filtered, sorted and counted in SQL; entries are built for the page only.
        resource = self._bin_resource()
        presentation = self._bin_presentation()
        org_id = self.get_active_org_id()
        paginator = RecycleBinPagination()
        rows = BinContentsService.entry_rows(
            resource,
            presentation,
            self._binned(),
            search=request.query_params.get("search", "").strip(),
            ordering=request.query_params.get("ordering", DEFAULT_ENTRY_ORDERING),
            contents=request.query_params.get("contents", ""),
        )
        page = paginator.paginate_queryset(rows, request, view=self)
        entries = BinContentsService.to_entries(
            resource, presentation, org_id, page, viewer=self._bin_viewer(), request=request
        )
        return paginator.get_paginated_response(RecycleBinEntrySerializer(entries, many=True).data)

    @extend_schema(**RECYCLE_BIN_CONTENTS_GET)
    @action(detail=True, methods=["get"], url_path="recycle-bin-contents")
    def recycle_bin_contents(self, request, pk=None):
        contents = BinContentsService.contents_of(
            self._bin_presentation(), self._get_binned_or_404(pk), viewer=self._bin_viewer()
        )
        return Response(RecycleBinContentsSerializer(contents).data)

    @extend_schema(request=None, responses=RestoreResultSerializer)
    @action(detail=True, methods=["post"], url_path="restore")
    def restore(self, request, pk=None):
        org_id = self.get_active_org_id()
        with transaction.atomic():
            # The checks judge the item under the lock its restore takes.
            lock_org_checked_saves(org_id)
            root = self._get_binned_or_404(pk)
            self._assert_may_restore([root])
            _assert_user_may_restore(self._bin_resource(), request.user, org_id, root)
            result = RestoreService.restore(root, user=request.user)
        return Response(
            RestoreResultSerializer(_restore_result_data(self._bin_resource(), result)).data
        )

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["delete"], url_path="purge")
    def purge(self, request, pk=None):
        PurgeService.purge(self._get_binned_or_404(pk), actor=request_actor(request))
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=RecycleBinBulkRequestSerializer, responses=RecycleBinBulkRestoreResponseSerializer
    )
    @action(detail=False, methods=["post"], url_path="recycle-bin/restore")
    def bulk_restore(self, request):
        """Restore the selected items, or the whole bin with `all: true`. Failures are reported per item."""
        ids = self._bulk_ids(request)
        binned = self._binned()
        # Items named by id are refused all or nothing; the whole bin (`all: true`) is
        # judged item by item, so one refused item does not keep the rest in the bin.
        if ids is not None:
            self._assert_may_restore(binned.filter(pk__in=ids))
        result = RecycleBinBulkService.restore_many(
            self._bin_resource(),
            self.get_active_org_id(),
            ids,
            request.user,
            binned=binned,
            _assert_may_restore=self._assert_may_restore if ids is None else None,
        )
        resource = self._bin_resource()
        return Response(
            RecycleBinBulkRestoreResponseSerializer(
                {
                    "restored": [
                        _restore_result_data(resource, restored) for restored in result.restored
                    ],
                    "failed": result.failed,
                }
            ).data
        )

    @extend_schema(
        request=RecycleBinBulkRequestSerializer, responses=RecycleBinBulkPurgeResponseSerializer
    )
    @action(detail=False, methods=["post"], url_path="recycle-bin/purge")
    def bulk_purge(self, request):
        """Delete the selected items for good, or empty the bin with `all: true`."""
        result = RecycleBinBulkService.purge_many(
            self._bin_resource(),
            self.get_active_org_id(),
            self._bulk_ids(request),
            actor=request_actor(request),
        )
        return Response(
            RecycleBinBulkPurgeResponseSerializer(
                {"purged": result.purged, "failed": result.failed}
            ).data
        )

    @staticmethod
    def _bulk_ids(request) -> list[int] | None:
        """The selected ids, or None for "every item in the bin"."""
        serializer = RecycleBinBulkRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return None if serializer.validated_data["all"] else serializer.validated_data["ids"]


def _restore_result_data(resource: BinResource, result: RestoreResult) -> dict:
    """One restored item, shaped for RestoreResultSerializer."""
    created_owner = result.created_owner
    return {
        "id": result.object.pk,
        "name": result.name if result.name is not None else resource.name_of(result.object),
        "renamed_from": result.renamed_from,
        "links_restored": resource.keeps_references,
        "created_flow": (
            None
            if created_owner is None
            else {
                "id": created_owner.pk,
                "name": getattr(created_owner, bin_resource_for(type(created_owner)).name_field),
            }
        ),
    }


def purge_permissions(view_permissions: list) -> list:
    """The gates of a purge: superadmin only, never an API key, then the view's own.

    Ahead of the view's gates, so a non-superadmin gets IsSuperadmin's 403 before any
    verb check or object lookup: the answer is the same for an id of another org.
    DenyApiKeyAuth goes first, so every API key, a superadmin's too, is told to use a session.
    """
    return [IsAuthenticated(), DenyApiKeyAuth(), IsSuperadmin(), *view_permissions]


def request_actor(request) -> str:
    """Who made the request, for the purge log: the user, and the API key if one was used."""
    # A system API key acts as SystemServicePrincipal, which has no pk.
    user_pk = getattr(request.user, "pk", None)
    who = f"user {user_pk}" if user_pk is not None else str(request.user)
    if isinstance(request.auth, ApiKey):
        return f"{who} via API key {request.auth.pk}"
    return who
