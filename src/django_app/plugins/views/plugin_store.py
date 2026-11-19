"""The plugin Store for every signed-in person: browse the plugins the market sources list, open
a plugin's page, and the listings' images.

A person's page: JWT (or a refused API key) only, so no plugin credential is ever read, and API
keys are turned away. Every signed-in person may browse: the catalogue is deployment-wide, and
the only organization fact in it is the active organization's own `organization_status`.
`X-Organization-Id` is optional. Without it, `organization_status` is null and `in_my_org` is
refused. With it, it is resolved like every org-context endpoint: an organization the caller is
not in → 403, an unknown one for a SuperAdmin → 404; no other organization's data is computed
either way.

Installing stays SuperAdmin-only, at `POST /api/admin/plugin-store/install/`. Everything here
reads what the sources' last good syncs stored, so it answers while a market is down.
"""

import re

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiResponse, extend_schema
from epicstaff_plugin.contracts.market import SHA256_PATTERN
from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin
from rbac.access.org_context import OrgContextService
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rest_framework import generics
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from plugins.market.market_media_service import MarketMediaService
from plugins.market.store_catalogue import StoreCatalogue
from plugins.models import MarketListing
from plugins.serializers.plugin_store import (
    StoreFacetsSerializer,
    StoreListingSerializer,
    StorePluginPageSerializer,
    StoreQuerySerializer,
)
from plugins.views.public_config import ICON_CONTENT_SECURITY_POLICY

# A person's credentials only; `DenyApiKeyAuth` then refuses the API keys.
STORE_AUTHENTICATION = [JwtAuthentication, ApiKeyAuthentication]
STORE_PERMISSIONS = [IsAuthenticated, DenyApiKeyAuth]
# An image's URL names its bytes, so it never changes.
MEDIA_CACHE_CONTROL = "public, max-age=31536000, immutable"
_SHA256 = re.compile(SHA256_PATTERN)


def active_org_id(request) -> int | None:
    """The organization the request names and the caller may act in, or None when it names none.

    Raises:
        OrgContextRequiredError: The header is there but is not an organization id.
        OrgMembershipRequiredError: The caller is not a member of it.
        OrganizationNotFoundError: A SuperAdmin named an organization that does not exist.
    """
    if "X-Organization-Id" not in request.headers:
        return None
    return OrgContextService().resolve(request=request)


class StorePagination(PageNumberPagination):
    page_size = 24
    page_size_query_param = "page_size"
    max_page_size = 100


class StoreView(APIView):
    authentication_classes = STORE_AUTHENTICATION
    permission_classes = STORE_PERMISSIONS


class PluginStoreListView(StoreView, generics.ListAPIView):
    """The plugins the sources list, at their highest stable version, by name."""

    serializer_class = StoreListingSerializer
    pagination_class = StorePagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return MarketListing.objects.none()
        org_id = active_org_id(self.request)
        query = StoreQuerySerializer(data=self.request.query_params, context={"org_id": org_id})
        query.is_valid(raise_exception=True)
        return StoreCatalogue().listings(query.filters(), org_id)

    @extend_schema(parameters=[StoreQuerySerializer])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class PluginStoreFacetsView(StoreView):
    """The sources and categories the Store can be narrowed to."""

    @extend_schema(responses=StoreFacetsSerializer)
    def get(self, request):
        active_org_id(request)
        return Response(StoreFacetsSerializer(StoreCatalogue().facets()).data)


class PluginStorePluginView(StoreView):
    """A plugin's page: the listing's details, the release it offers and its versions."""

    @extend_schema(responses=StorePluginPageSerializer)
    def get(self, request, source_id: int, plugin_identifier: str):
        org_id = active_org_id(request)
        page = StoreCatalogue().plugin_page(
            source_id,
            plugin_identifier,
            org_id,
            # Only a SuperAdmin installs or updates; the offer is not computed for anyone else.
            offer_update=IsSuperadmin().has_permission(request, self),
        )
        return Response(StorePluginPageSerializer(page).data)


class PluginStoreMediaView(APIView):
    """A listing's image, as it was checked at sync. No login: `<img>` sends no token.

    Only stored, checked images are served, with the content type they were checked as. The
    hash is the only way to name one, so a person sees an image only through the Store.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={(200, "image/*"): OpenApiResponse(description="The image.")})
    def get(self, request, sha256: str):
        image = MarketMediaService().open(sha256) if _SHA256.fullmatch(sha256) else None
        if image is None:
            raise NotFound("There is no such image.")
        response = HttpResponse(image.data, content_type=image.media_type)
        response["Cache-Control"] = MEDIA_CACHE_CONTROL
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = ICON_CONTENT_SECURITY_POLICY
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        return response
