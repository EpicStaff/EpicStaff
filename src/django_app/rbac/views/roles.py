from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from utils.dry_run import DryRunQuerySerializer

from rbac.governance.roles import RoleManagementService
from rbac.models import Role
from rbac.models.enums import Permission, ResourceType
from rbac.schemas.roles import (
    ROLES_CREATE_POST,
    ROLES_DESTROY_DELETE,
    ROLES_DUPLICATE_POST,
    ROLES_LIST_GET,
    ROLES_RETRIEVE_GET,
    ROLES_UPDATE_PATCH,
)
from rbac.serializers.entity_permissions import RoleAccessChangeSummarySerializer
from rbac.serializers.permissions import RoleResponseSerializer
from rbac.serializers.roles import RoleDuplicateResponseSerializer
from rbac.validation.role import RoleValidationService
from rbac.views.cross_org_base import CrossOrgAdminPagination, CrossOrgAdminViewSet


class RoleAdminViewSet(CrossOrgAdminViewSet):
    """Flat, permission-gated role management surface.

    list:            GET    /api/admin/roles/            (?org_ids= or
                                                  ?assignable_org_ids= filter)
    retrieve:        GET    /api/admin/roles/{id}/
    create:          POST   /api/admin/roles/            (org_id in body)
    partial_update:  PATCH  /api/admin/roles/{id}/       (?dry_run=true previews)
    destroy:         DELETE /api/admin/roles/{id}/       (?dry_run=true previews)
    duplicate:       POST   /api/admin/roles/{id}/duplicate/

    The door gate is HasResourcePermissionAnywhere(ROLES); precise per-org
    authorization + the ceiling rule are enforced in RoleManagementService.
    """

    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = Role.objects.none()

    pagination_class = CrossOrgAdminPagination

    rbac_resource_type = ResourceType.ROLES
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "create": Permission.CREATE,
        "partial_update": Permission.UPDATE,
        "destroy": Permission.DELETE,
        "duplicate": Permission.CREATE,
    }

    _service = RoleManagementService()
    _validator = RoleValidationService()

    @extend_schema(**ROLES_LIST_GET)
    def list(self, request):
        # `assignable_org_ids` is `org_ids` plus the assignability filter, so
        # when present it defines the org scope as well.
        # Checked on the raw query: for a key `requested_org_ids` is never None, so
        # without this guard every key request would switch on the assignability filter.
        assignable_ids = (
            self.requested_org_ids(request, "assignable_org_ids")
            if request.query_params.get("assignable_org_ids")
            else None
        )
        org_ids = assignable_ids if assignable_ids is not None else self.requested_org_ids(request)
        scopes = getattr(request, "_rbac_org_scopes", None)
        # One resolution for the whole request: it decides which orgs the
        # built-in counts cover, and raises the 403 fail-loud on a forbidden
        # ?org_ids= entry.
        scope_org_ids = self._service.resolve_scope_org_ids(
            actor=request.user, org_ids=org_ids, scopes=scopes
        )
        assignable_in = self._service.resolve_assignable_scopes(
            actor=request.user, org_ids=assignable_ids, scopes=scopes
        )
        custom_qs = self._service.list_custom_roles(
            actor=request.user,
            org_ids=org_ids,
            scopes=scopes,
            assignable_in=assignable_in,
            search=request.query_params.get("search"),
        )
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(custom_qs, request, view=self)
        self._service.attach_role_display(roles=page, scope_org_ids=scope_org_ids)
        response = paginator.get_paginated_response(RoleResponseSerializer(page, many=True).data)
        built_ins = self._service.list_built_in_roles(
            scope_org_ids=scope_org_ids,
            assignable_in=assignable_in,
            search=request.query_params.get("search"),
        )
        response.data["built_in_roles"] = RoleResponseSerializer(built_ins, many=True).data
        return response

    @extend_schema(**ROLES_RETRIEVE_GET)
    def retrieve(self, request, pk=None):
        role = self._service.get_role_for_read(
            actor=request.user,
            role_id=pk,
            scopes=getattr(request, "_rbac_org_scopes", None),
            org_ids=self.key_org_ids(request),
        )
        return Response(RoleResponseSerializer(role).data)

    @extend_schema(**ROLES_CREATE_POST)
    def create(self, request):
        cleaned = self._validator.validate_create(request.data)
        role = self._service.create_role(
            actor=request.user,
            org_id=cleaned["org_id"],
            name=cleaned["name"],
            description=cleaned["description"],
            permissions=cleaned["permissions"],
            auto_grant_new_entities=cleaned["auto_grant_new_entities"],
            entity_permission_changes=cleaned["entity_permission_changes"],
            give_actions_everywhere=cleaned["give_actions_everywhere"],
            remove_actions_everywhere=cleaned["remove_actions_everywhere"],
            keep_existing_item_actions=cleaned["keep_existing_item_actions"],
        )
        return Response(RoleResponseSerializer(role).data, status=status.HTTP_201_CREATED)

    @extend_schema(**ROLES_DUPLICATE_POST)
    @action(detail=True, methods=["post"])
    def duplicate(self, request, pk=None):
        cleaned = self._validator.validate_duplicate(request.data)
        role = self._service.duplicate_role(actor=request.user, role_id=pk, **cleaned)
        return Response(RoleDuplicateResponseSerializer(role).data, status=status.HTTP_201_CREATED)

    @extend_schema(**ROLES_UPDATE_PATCH)
    def partial_update(self, request, pk=None):
        cleaned = self._validator.validate_update(request.data)
        query = DryRunQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        if query.validated_data["dry_run"]:
            summary = self._service.preview_update(actor=request.user, role_id=pk, changes=cleaned)
            return Response(RoleAccessChangeSummarySerializer(summary).data)
        role = self._service.update_role(actor=request.user, role_id=pk, changes=cleaned)
        return Response(RoleResponseSerializer(role).data)

    @extend_schema(**ROLES_DESTROY_DELETE)
    def destroy(self, request, pk=None):
        query = DryRunQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        if query.validated_data["dry_run"]:
            preview = self._service.preview_delete(actor=request.user, role_id=pk)
            return Response(preview, status=status.HTTP_200_OK)
        reassigned = self._service.delete_role(actor=request.user, role_id=pk)
        return Response({"reassigned_count": reassigned}, status=status.HTTP_200_OK)
