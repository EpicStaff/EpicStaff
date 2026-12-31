from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rbac.access.gates import IsSystemApiKeyAuthenticated
from rbac.access.org_context import OrgContextService
from rbac.identity.authentication import authenticate_access_token
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken
from tables.models import Secret
from tables.services.secrets import SecretActor, secret_resolver, secret_use_service
from user_audit.read_only import reads_only


class SealedSecretValueRequestSerializer(serializers.Serializer):
    token = serializers.CharField(help_text="The access JWT of the user the secret is read for.")
    org_id = serializers.IntegerField(min_value=1)
    secret_id = serializers.IntegerField(min_value=1)


class SealedSecretValueResponseSerializer(serializers.Serializer):
    value = serializers.CharField(help_text="The secret's value, sealed with the transport key.")


class SealedSecretValueView(APIView):
    """Hands a secret's sealed value to another service (the chat service) for one of its users.

    The system key is superadmin, so this view checks the user itself: the token must be
    one Bearer authentication would accept, and its user must hold Use on the secret. A
    user with Use on no secret is refused before the lookup, and a secret the user cannot
    view is answered like a missing one, so neither tells which ids exist.
    """

    permission_classes = [IsSystemApiKeyAuthenticated]
    uses_organization_context = False

    @extend_schema(
        summary="Read a secret's sealed value for a user",
        description="System API key only. Returns the secret's value encrypted with the "
        "transport key shared by the services, never in plain text.",
        request=SealedSecretValueRequestSerializer,
        responses={
            200: SealedSecretValueResponseSerializer,
            400: OpenApiResponse(description="Malformed body."),
            401: OpenApiResponse(
                description="No valid credential, or the user's token is invalid, expired or "
                "revoked, or its user is inactive."
            ),
            403: OpenApiResponse(
                description="Not a system API key, or the user lacks Use on the secret."
            ),
            404: OpenApiResponse(
                description="The user may not act in the org, or it has no such live secret the user can view."
            ),
        },
    )
    @reads_only
    def post(self, request):
        serializer = SealedSecretValueRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        org_id = serializer.validated_data["org_id"]

        authenticated = authenticate_access_token(serializer.validated_data["token"])
        if authenticated is None:
            raise InvalidToken()
        user, _ = authenticated
        if not OrgContextService().may_act_in(user, org_id):
            raise NotFound()
        actor = SecretActor(user=user, org_id=org_id)
        if not secret_use_service.may_use_some_secret(actor):
            raise PermissionDenied('The user lacks the "Use" permission on Secrets.')

        # Looked up first: the resolver answers a missing row and an undecryptable value alike.
        secret = get_object_or_404(
            Secret.objects.only("pk"), pk=serializer.validated_data["secret_id"], org_id=org_id
        )
        if not secret_use_service.may_view(actor, secret.pk):
            raise NotFound()
        if not secret_use_service.may_use(actor, [secret.pk]):
            raise PermissionDenied('The user lacks the "Use" permission on this secret.')
        return Response(
            {"value": secret_resolver.resolve_sealed(secret_id=secret.pk, org_id=org_id)}
        )
