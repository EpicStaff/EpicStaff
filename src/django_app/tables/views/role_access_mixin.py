"""The "Who has access" report of one item, served next to the item's other endpoints."""

from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_serializer,
)
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.role_access_report import RoleAccessReport
from rbac.access.gates import RestrictApiKeyToUserKeyReads
from rbac.access.resolver import resolve_request_permissions
from rbac.models.enums import Permission, ResourceType
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

_ROLE_ACCESS_ACTION = "role_access"


@extend_schema_serializer(component_name="RoleAccessRow")
class _RoleAccessRowSerializer(serializers.Serializer):
    """One role and what it may do with the item."""

    role_id = serializers.IntegerField()
    role_name = serializers.CharField()
    is_built_in = serializers.BooleanField()
    actions = serializers.ListField(
        child=serializers.CharField(), help_text="What the role may do with the item."
    )
    source = serializers.ChoiceField(
        choices=("built_in_role", "default_actions", "inherited", "own"),
        help_text=(
            "Where `actions` come from: a built-in role's Default Actions, a custom role's "
            "Default Actions, the rule of a folder above the item (files and folders only), "
            "or the role's own rule on the item."
        ),
    )
    inherited_from = serializers.CharField(
        allow_null=True,
        help_text="The folder whose rule gives `actions`, when `source` is inherited.",
    )


_DESCRIPTION = (
    "Every custom role of the active organization and every built-in role but Superadmin, "
    "with what each may do with the item and why. Needs View on the item and read on roles. "
    "An item the caller cannot view, one in the recycle bin and one of another organization "
    "answer 404 like a missing one, before roles are asked about. API keys are held as on the "
    "role endpoints: only a USER key, acting in its own organization."
)

_RESPONSES = {
    200: _RoleAccessRowSerializer(many=True),
    403: OpenApiResponse(
        description="The caller may view the item and may not read roles, or uses an API key "
        "that is not a USER key."
    ),
    404: OpenApiResponse(description="No item the caller can view."),
}


class RoleAccessActionMixin:
    """Adds `GET <item>/role-access/` to a root viewset of `EntityPermissionQuerysetMixin`.

    The viewset maps `role_access` to READ in its `rbac_action_map`: its gate then asks View
    on the item (`get_object`), and this action asks read on roles after it, so a hidden
    item answers 404 like a missing one. A view that names its items otherwise overrides
    `role_access` and passes the item to `_role_access_response`.
    """

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action == _ROLE_ACCESS_ACTION:
            # The report tells about roles: keys are held as on the role endpoints.
            return [RestrictApiKeyToUserKeyReads(), *permissions]
        return permissions

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action == _ROLE_ACCESS_ACTION:
            # The report reads the item alone, not what the viewset prefetches for its payload.
            return queryset.prefetch_related(None)
        return queryset

    @extend_schema(
        summary="Who has access to the item", description=_DESCRIPTION, responses=_RESPONSES
    )
    # One item's report: the viewset's list filters and paging do not apply.
    @action(
        detail=True,
        methods=["get"],
        url_path="role-access",
        pagination_class=None,
        filter_backends=[],
    )
    def role_access(self, request, pk=None):
        return self._role_access_response(kind_for(self.entity_permission_kind), self.get_object())

    def _role_access_response(self, kind: EntityPermissionKind, entity) -> Response:
        """Answer the report on `entity`, an item the caller has been found to view."""
        if not resolve_request_permissions(self.request).can(ResourceType.ROLES, Permission.READ):
            raise PermissionDenied("You do not have permission to read roles.")
        rows = RoleAccessReport(self.get_active_org_id()).for_entity(kind, entity)
        return Response(_RoleAccessRowSerializer(rows, many=True).data)


# The storage endpoint names its item by path.
_STORAGE_ROLE_ACCESS_SCHEMA = {
    "summary": "Who has access to the file or folder",
    "description": _DESCRIPTION,
    "parameters": [
        OpenApiParameter(
            name="path",
            location=OpenApiParameter.QUERY,
            required=True,
            description="The file, else the folder, at this path.",
        )
    ],
    "responses": _RESPONSES,
}
