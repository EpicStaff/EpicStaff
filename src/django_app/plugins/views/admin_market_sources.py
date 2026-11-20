"""SuperAdmin market sources: preview a market, add it, list, show, set the update policy, sync
and remove sources.

Deployment-wide, like installed plugins, and JWT-only: the same gate as every plugin admin view.
Sync now only queues a sync for the background worker and answers 202 with the source, its
`sync.activity` `queued` (or `running`, when one was already under way: nothing more is
queued). The outcome shows later in `sync.status`; a refused sync as `failing`.
"""

from django.db.models.functions import Lower
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from plugins.exceptions import source_not_found
from plugins.market.market_source_service import MarketSourceService
from plugins.market.market_sync_schedule import MarketSyncSchedule
from plugins.models import MarketSource
from plugins.serializers.market import (
    MarketPreviewRequestSerializer,
    MarketPreviewSerializer,
    MarketSourceCreateSerializer,
    MarketSourceSerializer,
    MarketSourceUpdateSerializer,
)
from plugins.views.admin_plugins import ADMIN_AUTHENTICATION, ADMIN_PERMISSIONS


def market_source_details(source_id: int) -> dict:
    """A source as the source list shows it, read again after a change."""
    source = MarketSource.objects.with_admin_details().filter(pk=source_id).first()
    if source is None:
        raise source_not_found()
    return MarketSourceSerializer(source).data


class MarketSourceListView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses=MarketSourceSerializer(many=True))
    def get(self, request):
        sources = MarketSource.objects.with_admin_details().order_by(Lower("name"), "id")
        return Response(MarketSourceSerializer(sources, many=True).data)

    @extend_schema(request=MarketSourceCreateSerializer, responses={201: MarketSourceSerializer})
    def post(self, request):
        serializer = MarketSourceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        body = serializer.validated_data
        source = MarketSourceService().add(body["url"], body["public_key"], request.user)
        return Response(market_source_details(source.pk), status=status.HTTP_201_CREATED)


class MarketSourcePreviewView(APIView):
    """Read a market's `market.json` and show its name and signing key. Saves nothing."""

    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=MarketPreviewRequestSerializer, responses=MarketPreviewSerializer)
    def post(self, request):
        serializer = MarketPreviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        preview = MarketSourceService().preview(serializer.validated_data["url"], request.user)
        return Response(MarketPreviewSerializer(preview).data)


class MarketSourceDetailView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses=MarketSourceSerializer)
    def get(self, request, source_id: int):
        return Response(market_source_details(source_id))

    @extend_schema(request=MarketSourceUpdateSerializer, responses=MarketSourceSerializer)
    def patch(self, request, source_id: int):
        """Set the source's update policy; it applies from the next sync on."""
        serializer = MarketSourceUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        MarketSourceService().set_update_policy(
            source_id, serializer.validated_data["update_policy"], request.user
        )
        return Response(market_source_details(source_id))

    @extend_schema(responses={204: None})
    def delete(self, request, source_id: int):
        """Remove the source, its pinned keys and its listings; installed plugins stay."""
        MarketSourceService().remove(source_id, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MarketSourceSyncView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=None, responses={202: MarketSourceSerializer})
    def post(self, request, source_id: int):
        """Queue a sync of the source, unless one is queued or running; answer 202 either way."""
        MarketSyncSchedule().request(source_id, request.user)
        return Response(market_source_details(source_id), status=status.HTTP_202_ACCEPTED)
