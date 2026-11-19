"""Installing a plugin from the Store, or updating one from its source. SuperAdmin.

Browsing the Store is for every signed-in person (`plugins.views.plugin_store`). An install
downloads the package within the request (up to `PACKAGE_DOWNLOAD_DEADLINE_SECONDS`; nginx gives
this route 300 seconds) and answers with the package's review, as an upload does.
"""

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from plugins.market.market_install_service import MarketInstallService
from plugins.serializers.admin import PackageReviewSerializer
from plugins.serializers.market import StoreInstallRequestSerializer
from plugins.views.admin_plugins import ADMIN_AUTHENTICATION, ADMIN_PERMISSIONS, package_for_review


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
