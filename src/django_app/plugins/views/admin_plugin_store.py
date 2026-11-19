"""The plugin store: every source's listed plugins at their highest stable version, and installing
one of them. SuperAdmin.

The list is read from the listings the sources' last good syncs stored, so it answers while a
market is down. An install downloads the package within the request (up to
`PACKAGE_DOWNLOAD_DEADLINE_SECONDS`; nginx gives this route 300 seconds) and answers with the
package's review, as an upload does.
"""

from drf_spectacular.utils import extend_schema
from rbac.views.cross_org_base import CrossOrgAdminPagination
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from plugins.market.market_install_service import MarketInstallService
from plugins.models import MarketListing
from plugins.serializers.admin import PackageReviewSerializer
from plugins.serializers.market import StoreInstallRequestSerializer, StoreListingSerializer
from plugins.views.admin_plugins import ADMIN_AUTHENTICATION, ADMIN_PERMISSIONS, package_for_review


class PluginStoreView(generics.ListAPIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS
    serializer_class = StoreListingSerializer
    pagination_class = CrossOrgAdminPagination

    def get_queryset(self):
        return MarketListing.objects.store_listings()


class PluginStoreInstallView(APIView):
    """Download a listed release and put it up for review; 201 with the package's review."""

    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=StoreInstallRequestSerializer, responses={201: PackageReviewSerializer})
    def post(self, request):
        serializer = StoreInstallRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        body = serializer.validated_data
        package = MarketInstallService().install(
            body["source_id"], body["plugin_identifier"], body["version"], request.user
        )
        return Response(
            PackageReviewSerializer(package_for_review(package.pk)).data,
            status=status.HTTP_201_CREATED,
        )
