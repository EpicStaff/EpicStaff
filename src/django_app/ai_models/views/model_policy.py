from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
)
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from rbac.views.cross_org_base import CrossOrgAdminViewSet
from rest_framework.response import Response
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE, error_example

from ai_models.domain.specs import ModelKind
from ai_models.serializers.model_policy_serializers import (
    ModelPolicyModelsQuerySerializer,
    ModelPolicyProviderModelsSerializer,
    OrganizationModelPolicyResponseSerializer,
    OrganizationModelPolicyUpdateRequestSerializer,
)
from ai_models.services.model_access import LIST_FIELD
from ai_models.services.model_policy_service import OrganizationModelPolicyService

_DENIED_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description="Caller can see the organization but lacks the ORGANIZATIONS permission needed.",
)
_NOT_FOUND_404_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT, description="Organization not found or not accessible."
)


class OrganizationModelPolicyAdminViewSet(CrossOrgAdminViewSet):
    """GET / PATCH /api/admin/organizations/{id}/model-policy/ and GET .../model-policy/models/.

    Gated like the retention endpoint: the door gate needs the ORGANIZATIONS bit in some
    organization, and the service checks it in the target one.
    """

    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = Organization.objects.none()

    rbac_resource_type = ResourceType.ORGANIZATIONS
    rbac_action_map = {
        "retrieve": Permission.READ,
        "partial_update": Permission.UPDATE,
        "selectable_models": Permission.READ,
    }

    _service = OrganizationModelPolicyService()

    @extend_schema(
        summary="Get an organization's allowed models (ORGANIZATIONS.READ or superadmin)",
        description=(
            "The enabled list of each kind, the custom-models switch and the switch for System "
            "One configs that link an LLM config. A null list allows every catalog model of "
            "its kind, an empty one allows none. An organization that never changed its policy "
            "returns null lists, both switches `true` and null `updated_at` / "
            "`updated_by`. `catalog_counts` is how many models the catalog holds per kind, "
            "deprecated ones included, as `models/` lists them."
        ),
        responses={
            200: OrganizationModelPolicyResponseSerializer,
            401: UNAUTHORIZED_401_RESPONSE,
            403: _DENIED_403_RESPONSE,
            404: _NOT_FOUND_404_RESPONSE,
        },
    )
    def retrieve(self, request, pk=None):
        org_id = int(pk)
        self.require_key_org(request, org_id)
        policy = self._service.get_policy(actor=request.user, org_id=org_id)
        return Response(
            OrganizationModelPolicyResponseSerializer(policy, context=self._context(request)).data
        )

    @extend_schema(
        summary="Change an organization's allowed models (ORGANIZATIONS.UPDATE or superadmin)",
        description=(
            "Send any subset of the fields; at least one is required. Entries are "
            "`{provider, model}` catalog models, stored under the catalog's own provider "
            "name, once each. Every field may be sent by anyone with ORGANIZATIONS.UPDATE "
            "there, or a superadmin."
        ),
        request=OrganizationModelPolicyUpdateRequestSerializer,
        responses={
            200: OrganizationModelPolicyResponseSerializer,
            400: OpenApiResponse(
                response=OpenApiTypes.OBJECT,
                description=(
                    "One error item per rejected field, `attr` the field (null when no policy "
                    "field was sent): a list that is not a list or null, an entry the catalog "
                    "does not have, or a non-boolean switch. The rejected entries are not sent "
                    "back."
                ),
                examples=[
                    OpenApiExample(
                        "Model not in the catalog",
                        value=error_example(
                            "invalid", "Not a catalog llm model.", "enabled_llm_models"
                        ),
                        response_only=True,
                        status_codes=["400"],
                    ),
                ],
            ),
            401: UNAUTHORIZED_401_RESPONSE,
            403: OpenApiResponse(
                response=OpenApiTypes.OBJECT,
                description="Caller lacks ORGANIZATIONS.UPDATE there, or used an API key.",
            ),
            404: _NOT_FOUND_404_RESPONSE,
        },
    )
    def partial_update(self, request, pk=None):
        policy = self._service.update_policy(actor=request.user, org_id=int(pk), data=request.data)
        return Response(
            OrganizationModelPolicyResponseSerializer(policy, context=self._context(request)).data
        )

    @extend_schema(
        summary="List the models an allowed-models editor may pick (ORGANIZATIONS.READ or superadmin)",
        description=(
            "Every model the catalog holds for `kind`. Deprecated models are included, so an "
            "entry whose model was deprecated later still shows. Grouped by provider; a "
            "provider with no model is left out."
        ),
        parameters=[
            OpenApiParameter("kind", str, enum=[str(kind) for kind in LIST_FIELD], required=True),
        ],
        responses={
            200: ModelPolicyProviderModelsSerializer(many=True),
            400: OpenApiResponse(
                response=OpenApiTypes.OBJECT, description="Missing or invalid `kind`."
            ),
            401: UNAUTHORIZED_401_RESPONSE,
            403: _DENIED_403_RESPONSE,
            404: _NOT_FOUND_404_RESPONSE,
        },
    )
    def selectable_models(self, request, pk=None):
        org_id = int(pk)
        self.require_key_org(request, org_id)
        query = ModelPolicyModelsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        models = self._service.selectable_models(
            actor=request.user,
            org_id=org_id,
            kind=ModelKind(query.validated_data["kind"]),
        )
        return Response(ModelPolicyProviderModelsSerializer(models, many=True).data)

    def _context(self, request) -> dict:
        return {"request": request, "catalog_counts": self._service.catalog_counts()}
