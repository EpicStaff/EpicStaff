import dataclasses

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.services.redis_service import RedisService
from tables.services.spend.limits import update_spend_limits
from tables.services.spend.summary import period_summary

from rbac.access.gates import DenyApiKeyAuth, HasOrgPermission, RestrictApiKeyToUserKeyReads
from rbac.access.org_context import OrgContextService
from rbac.exceptions import OrganizationNotFoundError, OrgMembershipRequiredError
from rbac.governance.organizations import (
    OrganizationManagementService,
)
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.models import Organization, OrganizationConfig
from rbac.models.enums import Permission, ResourceType
from rbac.schemas.organizations import (
    ORGANIZATION_SETTINGS_UPDATE,
    ORGANIZATION_SPEND_GET,
    ORGANIZATION_SPEND_UPDATE,
    ORGANIZATIONS_CREATE_POST,
    ORGANIZATIONS_DEACTIVATE_POST,
    ORGANIZATIONS_DESTROY_DELETE,
    ORGANIZATIONS_LIST_GET,
    ORGANIZATIONS_REACTIVATE_POST,
    ORGANIZATIONS_RETRIEVE_GET,
    ORGANIZATIONS_UPDATE_PATCH,
)
from rbac.scoping.mixins import OrgScopedResolverMixin
from rbac.serializers.delete import OrganizationDeleteReportSerializer
from rbac.serializers.organizations import (
    OrganizationListResponseSerializer,
    OrganizationResponseSerializer,
    OrganizationSettingsUpdateSerializer,
    OrganizationSpendSerializer,
    OrganizationSpendUpdateSerializer,
)
from rbac.validation.hard_delete import HardDeleteValidationService
from rbac.validation.organization import (
    OrganizationValidationService,
)
from rbac.views.cross_org_base import CrossOrgAdminPagination, CrossOrgAdminViewSet

_ORG_ORDERING_WHITELIST = {
    "name": "name",
    "created_at": "created_at",
    "member_count": "member_count",
}


class OrganizationAdminViewSet(CrossOrgAdminViewSet):
    """Adaptive management of Organizations.

    list / retrieve / partial_update are permission-aware (ORGANIZATIONS bits;
    superadmin sees all). create / deactivate / reactivate / destroy are
    platform-level and stay superadmin-only via `superadmin_actions`. Every
    write is JWT-only through the base API-key gate.

    Domain errors (404 not-found, 400 name-conflict, 400 last-active-org) are
    raised by the service layer as CustomAPIExeption subclasses and rendered
    through the project's `custom_exception_handler` envelope; the view layer
    does not catch or translate them.
    """

    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = Organization.objects.none()

    superadmin_actions = frozenset({"create", "deactivate", "reactivate", "destroy"})
    pagination_class = CrossOrgAdminPagination
    rbac_resource_type = ResourceType.ORGANIZATIONS
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "partial_update": Permission.UPDATE,
    }

    _service = OrganizationManagementService()
    _validator = OrganizationValidationService()
    _hard_delete_validator = HardDeleteValidationService()

    @extend_schema(**ORGANIZATIONS_LIST_GET)
    def list(self, request):
        is_active = self._parse_is_active(request.query_params.get("is_active"))
        org_ids = self.requested_org_ids(request)
        scopes = getattr(request, "_rbac_org_scopes", None)
        qs = self._service.list_for_actor(
            actor=request.user,
            is_active=is_active,
            search=request.query_params.get("search"),
            org_ids=org_ids,
            scopes=scopes,
        )
        qs = self._apply_ordering(qs, request.query_params.get("ordering"))
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request, view=self)
        self._service.attach_admins(
            page,
            include_superadmin_fallback=getattr(request.user, "is_superadmin", False),
        )
        return paginator.get_paginated_response(
            OrganizationListResponseSerializer(page, many=True, context={"request": request}).data
        )

    @extend_schema(**ORGANIZATIONS_RETRIEVE_GET)
    def retrieve(self, request, pk=None):
        org_id = int(pk)
        self.require_key_org(request, org_id)
        org = self._service.get_for_read(actor=request.user, org_id=org_id)
        return Response(OrganizationResponseSerializer(org).data)

    @extend_schema(**ORGANIZATIONS_CREATE_POST)
    def create(self, request):
        cleaned = self._validator.validate_create(request.data)
        org = self._service.create_organization(
            name=cleaned["name"], audit_retention_days=cleaned["audit_retention_days"]
        )
        return Response(
            OrganizationResponseSerializer(org).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(**ORGANIZATIONS_UPDATE_PATCH)
    def partial_update(self, request, pk=None):
        cleaned = self._validator.validate_rename(request.data)
        # One transaction so a failed retention update rolls back the rename.
        with transaction.atomic():
            if "name" in cleaned:
                org = self._service.rename_organization(
                    actor=request.user, org_id=int(pk), name=cleaned["name"]
                )
            if "audit_retention_days" in cleaned:
                org = self._service.update_audit_retention(
                    org_id=int(pk),
                    audit_retention_days=cleaned["audit_retention_days"],
                    actor=request.user,
                )
        return Response(OrganizationResponseSerializer(org).data)

    @action(detail=True, methods=["post"], url_path="deactivate")
    @extend_schema(**ORGANIZATIONS_DEACTIVATE_POST)
    def deactivate(self, request, pk=None):
        org = self._service.deactivate_organization(org_id=int(pk))
        return Response(OrganizationResponseSerializer(org).data)

    @action(detail=True, methods=["post"], url_path="reactivate")
    @extend_schema(**ORGANIZATIONS_REACTIVATE_POST)
    def reactivate(self, request, pk=None):
        org = self._service.reactivate_organization(org_id=int(pk))
        return Response(OrganizationResponseSerializer(org).data)

    @extend_schema(**ORGANIZATIONS_DESTROY_DELETE)
    def destroy(self, request, pk=None):
        """Permanently delete an organization and everything it owns, or preview the deletion."""
        if self._is_truthy(request.query_params.get("dry_run")):
            report = self._service.preview_delete(actor=request.user, org_id=int(pk))
        else:
            report = self._service.delete_organization(
                actor=request.user,
                org_id=int(pk),
                verification_phrase=self._hard_delete_validator.extract_verification_phrase(
                    request.data
                ),
            )
        return Response(OrganizationDeleteReportSerializer(dataclasses.asdict(report)).data)

    def _apply_ordering(self, qs, raw):
        if not raw:
            return qs  # default: -is_active, name (from _list_organizations)
        descending = raw.startswith("-")
        key = raw.lstrip("-")
        field = _ORG_ORDERING_WHITELIST.get(key)
        if field is None:
            return qs
        return qs.order_by(f"-{field}" if descending else field, "id")

    @staticmethod
    def _parse_is_active(value):
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0"):
            return False
        return None

    @staticmethod
    def _is_truthy(raw):
        return str(raw).strip().lower() in ("true", "1") if raw is not None else False


class OrganizationSelfServiceViewSet(viewsets.ViewSet):
    """Active-context self-service settings for the caller's own organization.

    PATCH /api/admin/organizations/settings/ (X-Organization-Id header) — an
    Org Admin managing their own org's settings, distinct from
    OrganizationAdminViewSet's superadmin-only org CRUD above.

    JWT-only: `RestrictApiKeyToUserKeyReads` refuses every API key here, as on the
    cross-org governance writes, so a key cannot change audit retention.
    """

    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = Organization.objects.none()

    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated, HasOrgPermission]

    rbac_resource_type = ResourceType.ORGANIZATIONS

    _service = OrganizationManagementService()
    _org_context = OrgContextService()

    def get_permissions(self):
        # Prepended, as in CrossOrgAdminViewSet, so an action's own
        # `permission_classes` cannot drop it.
        return [RestrictApiKeyToUserKeyReads(), *super().get_permissions()]

    @extend_schema(**ORGANIZATION_SETTINGS_UPDATE)
    def partial_update(self, request):
        org_id = self._org_context.resolve(request=request, view_kwargs={})
        serializer = OrganizationSettingsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        org = self._service.update_audit_retention(
            org_id=org_id,
            audit_retention_days=serializer.validated_data["audit_retention_days"],
        )
        return Response(OrganizationResponseSerializer(org).data)


class OrganizationSpendViewSet(OrgScopedResolverMixin, viewsets.ViewSet):
    """The active organization's spend limits and its live spend per period.

    GET/PATCH /api/admin/organizations/spend/ (X-Organization-Id header). Both need
    ORGANIZATIONS:update: the limits are an admin setting, and members refused by a limit
    already read the period, limit and reset in the 429. JWT-only, reads included.
    """

    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = Organization.objects.none()

    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    # DenyApiKeyAuth before the verb gate, so a key is refused before any org lookup.
    permission_classes = [IsAuthenticated, DenyApiKeyAuth, HasOrgPermission]

    rbac_resource_type = ResourceType.ORGANIZATIONS
    rbac_action_map = {"retrieve": Permission.UPDATE, "partial_update": Permission.UPDATE}

    def check_permissions(self, request):
        # An organisation the caller may not act in is answered as missing, as on the other
        # admin surfaces: a 403 would confirm that it exists.
        try:
            super().check_permissions(request)
        except OrgMembershipRequiredError as error:
            raise OrganizationNotFoundError() from error

    @extend_schema(**ORGANIZATION_SPEND_GET)
    def retrieve(self, request):
        org_id = self.get_active_org_id()
        return self._spend_response(
            org_id, OrganizationConfig.objects.filter(org_id=org_id).first()
        )

    @extend_schema(**ORGANIZATION_SPEND_UPDATE)
    def partial_update(self, request):
        serializer = OrganizationSpendUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            # Raw field errors, so each sits under its period (`limits.week`) for the form.
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        org_id = self.get_active_org_id()
        config = update_spend_limits(
            RedisService().redis_client, org_id=org_id, changes=serializer.validated_data["limits"]
        )
        return self._spend_response(org_id, config)

    @staticmethod
    def _spend_response(org_id: int, config: OrganizationConfig | None) -> Response:
        limits = (
            config.spend_limits() if config is not None else OrganizationConfig().spend_limits()
        )
        periods = period_summary(
            RedisService().redis_client, org_id=org_id, limits=limits, now=timezone.now()
        )
        return Response(OrganizationSpendSerializer({"limits": limits, "periods": periods}).data)
