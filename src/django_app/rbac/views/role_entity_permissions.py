from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from rbac.access.entity_permissions._role_access_rows import _RoleAccessRows
from rbac.exceptions import FormValidationError
from rbac.governance.roles import RoleManagementService
from rbac.models import Role
from rbac.models.enums import Permission, ResourceType
from rbac.schemas.role_entity_permissions import (
    NEW_ROLE_ENTITY_PERMISSIONS_LIST_GET,
    NEW_ROLE_FILE_ENTITY_PERMISSIONS_GET,
    ROLE_ENTITY_PERMISSIONS_LIST_GET,
    ROLE_FILE_ENTITY_PERMISSIONS_GET,
)
from rbac.serializers.entity_permissions import (
    RoleEntityPermissionRowSerializer,
    RoleEntityPermissionsQuerySerializer,
    RoleFileEntityPermissionListSerializer,
    RoleFileEntityPermissionsQuerySerializer,
    RoleOwnRuleSummarySerializer,
)
from rbac.views.cross_org_base import CrossOrgAdminPagination, CrossOrgAdminViewSet


class RoleEntityPermissionsViewSet(CrossOrgAdminViewSet):
    """The items a role editor shows, each with the role's permissions.

    list:   GET /api/admin/roles/{id}/entity-permissions/?entity_kind=&search=&page=&page_size=
    files:  GET /api/admin/roles/{id}/entity-permissions/files/?parent_path= or ?search=

    A custom role is listed in its own organization, a built-in role in `?org_id=`. The
    caller needs ROLES READ there; a role or organization they cannot read is a 404.
    """

    # Names the served model for user-action records (`model_of`); never queried.
    queryset = Role.objects.none()
    pagination_class = CrossOrgAdminPagination

    rbac_resource_type = ResourceType.ROLES
    rbac_action_map = {"list": Permission.READ, "files": Permission.READ}

    _roles = RoleManagementService()

    @extend_schema(**ROLE_ENTITY_PERMISSIONS_LIST_GET)
    def list(self, request, pk=None):
        query = _validated(RoleEntityPermissionsQuerySerializer, request.query_params)
        rows = self._rows(request, pk, query)
        kind = query["entity_kind"]
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(rows.items(kind, query["search"]), request, view=self)
        response = paginator.get_paginated_response(
            RoleEntityPermissionRowSerializer(rows.item_rows(kind, page), many=True).data
        )
        # The summary reads the whole kind: sent once, with the first page, not again for
        # every page scrolled.
        response.data["own_rule_summary"] = (
            RoleOwnRuleSummarySerializer(rows.own_rule_summary(kind)).data
            if paginator.page.number == 1
            else None
        )
        return response

    @extend_schema(**ROLE_FILE_ENTITY_PERMISSIONS_GET)
    def files(self, request, pk=None):
        query = _validated(RoleFileEntityPermissionsQuerySerializer, request.query_params)
        rows = self._rows(request, pk, query)
        if query["search"]:
            found = rows.file_search_rows(query["search"])
            results, more_matches = found.rows, found.more_matches
        else:
            results, more_matches = rows.file_rows(query["parent_path"]), False
        listing = {
            "results": results,
            "own_rule_summary": rows.file_own_rule_summary(),
            "more_matches": more_matches,
        }
        return Response(RoleFileEntityPermissionListSerializer(listing).data)

    def _rows(self, request, pk, query) -> _RoleAccessRows:
        # A USER API key reads in its own org only, whatever the query names.
        role, org_id, caller = self._roles.get_role_for_read_in_org(
            actor=request.user,
            role_id=pk,
            org_id=self.key_org_id(request) or query.get("org_id"),
            limit_to_org_ids=self.key_org_ids(request),
        )
        return _RoleAccessRows(role, org_id, caller)


class NewRoleEntityPermissionsViewSet(RoleEntityPermissionsViewSet):
    """The items of an organization for a role being created, which holds nothing yet.

    list:   GET /api/admin/roles/entity-permissions/?org_id=&entity_kind=&search=&page=&page_size=
    files:  GET /api/admin/roles/entity-permissions/files/?org_id=&parent_path= or &search=

    The caller needs ROLES CREATE in `?org_id=`, as creating the role does; an
    organization where they cannot create roles is a 404, like a missing one.
    """

    rbac_action_map = {"list": Permission.CREATE, "files": Permission.CREATE}

    # Restated only for their schemas: the role variant's examples show a role's actions.
    @extend_schema(**NEW_ROLE_ENTITY_PERMISSIONS_LIST_GET)
    def list(self, request, pk=None):
        return super().list(request, pk)

    @extend_schema(**NEW_ROLE_FILE_ENTITY_PERMISSIONS_GET)
    def files(self, request, pk=None):
        return super().files(request, pk)

    def _rows(self, request, pk, query) -> _RoleAccessRows:
        # A USER API key lists its own org, whatever the query names.
        org_id = self.key_org_id(request) or query.get("org_id")
        caller = self._roles.get_role_creator_permissions(actor=request.user, org_id=org_id)
        return _RoleAccessRows(None, org_id, caller)


def _validated(serializer_class: type[serializers.Serializer], query_params) -> dict:
    """Return the query read by `serializer_class`, or refuse it with one error per field."""
    query = serializer_class(data=query_params)
    if not query.is_valid():
        raise FormValidationError(
            {field: [str(reason) for reason in reasons] for field, reasons in query.errors.items()}
        )
    return query.validated_data
