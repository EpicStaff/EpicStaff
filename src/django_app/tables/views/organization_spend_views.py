from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rbac.access.gates import DenyApiKeyAuth, HasOrgPermission
from rbac.exceptions import OrganizationNotFoundError, OrgMembershipRequiredError
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.models import Organization, OrganizationConfig
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.serializers.organization_spend_serializers import (
    OrganizationSpendSerializer,
    OrganizationSpendUpdateSerializer,
)
from tables.services.redis_service import RedisService
from tables.services.spend.limits import update_spend_limits
from tables.services.spend.summary import period_summary
from tables.swagger_schemas.organization_spend_schemas import (
    ORGANIZATION_SPEND_GET,
    ORGANIZATION_SPEND_UPDATE,
)


class OrganizationSpendViewSet(OrgScopedResolverMixin, viewsets.ViewSet):
    """The active organization's spend limits and its live spend per period.

    GET/PATCH /api/organizations/spend/ (X-Organization-Id header). Both need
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
        serializer.is_valid(raise_exception=True)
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
