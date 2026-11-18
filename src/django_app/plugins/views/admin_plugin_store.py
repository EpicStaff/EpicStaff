"""The plugin store: every source's listed plugins at their highest stable version. SuperAdmin.

Read from the listings the sources' last good syncs stored, so it answers while a market is down.
"""

from rbac.views.cross_org_base import CrossOrgAdminPagination
from rest_framework import generics

from plugins.models import MarketListing
from plugins.serializers.market import StoreListingSerializer
from plugins.views.admin_plugins import ADMIN_AUTHENTICATION, ADMIN_PERMISSIONS


class PluginStoreView(generics.ListAPIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS
    serializer_class = StoreListingSerializer
    pagination_class = CrossOrgAdminPagination

    def get_queryset(self):
        return MarketListing.objects.store_listings()
