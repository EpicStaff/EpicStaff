"""SuperAdmin market sources: preview a market, add it, list, show, set the update policy and
the beta opt-in, sync,
confirm a new key the market proposes, set or remove a private market's read token, and remove
sources.

Deployment-wide, like installed plugins, and JWT-only: the same gate as every plugin admin view.
Sync now only queues a sync for the background worker and answers 202 with the source, its
`sync.activity` `queued` (or `running`, when one was already under way: nothing more is
queued). The outcome shows later in `sync.status`; a refused sync as `failing`. Confirming a key
and setting or removing the read token queue a sync the same way and answer 200 with the
source. No response holds the read token or its ciphertext: only whether one is set, its last 4
characters and when.
"""

from django.db.models.functions import Lower
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from plugins.exceptions import source_not_found
from plugins.market.market_source_service import MarketSourceService, Unchanged
from plugins.market.market_sync_schedule import MarketSyncSchedule
from plugins.models import MarketSource
from plugins.serializers.market import (
    MarketKeyConfirmSerializer,
    MarketPreviewRequestSerializer,
    MarketPreviewSerializer,
    MarketReadTokenSerializer,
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
        source = MarketSourceService().add(
            body["url"],
            body["public_key"],
            request.user,
            read_token=body.get("read_token"),
            internal_network=body["internal_network"],
            ca_certificates=body.get("internal_ca_certificates"),
        )
        return Response(market_source_details(source.pk), status=status.HTTP_201_CREATED)


class MarketSourcePreviewView(APIView):
    """Read a market's `market.json` and show its name and signing key. Saves nothing."""

    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=MarketPreviewRequestSerializer, responses=MarketPreviewSerializer)
    def post(self, request):
        serializer = MarketPreviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        body = serializer.validated_data
        preview = MarketSourceService().preview(
            body["url"],
            request.user,
            read_token=body.get("read_token"),
            internal_network=body["internal_network"],
            ca_certificates=body.get("internal_ca_certificates"),
        )
        return Response(MarketPreviewSerializer(preview).data)


class MarketSourceDetailView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses=MarketSourceSerializer)
    def get(self, request, source_id: int):
        return Response(market_source_details(source_id))

    @extend_schema(request=MarketSourceUpdateSerializer, responses=MarketSourceSerializer)
    def patch(self, request, source_id: int):
        """Set the source's update policy (from the next sync on), whether it offers beta
        versions, whether it is on the internal network, and its CA certificates. Turning beta
        on, or changing either of the last two, queues a sync."""
        serializer = MarketSourceUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        body = serializer.validated_data
        service = MarketSourceService()
        if "internal_network" in body or "internal_ca_certificates" in body:
            service.set_internal_network(
                source_id,
                request.user,
                internal_network=body.get("internal_network"),
                ca_certificates=body.get("internal_ca_certificates", Unchanged),
            )
        if "update_policy" in body:
            service.set_update_policy(source_id, body["update_policy"], request.user)
        if "include_beta" in body:
            service.set_include_beta(source_id, body["include_beta"], request.user)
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


class MarketSourceKeyConfirmView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=MarketKeyConfirmSerializer, responses=MarketSourceSerializer)
    def post(self, request, source_id: int):
        """Pin a key the source's market proposes, then queue a sync.

        Confirm only a fingerprint the market's operator gave through another channel. 409
        `market_key_changed` when the market does not propose the key now.
        """
        serializer = MarketKeyConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        MarketSourceService().confirm_key(
            source_id, serializer.validated_data["public_key"], request.user
        )
        return Response(market_source_details(source_id))


class MarketSourceReadTokenView(APIView):
    authentication_classes = ADMIN_AUTHENTICATION
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(request=MarketReadTokenSerializer, responses=MarketSourceSerializer)
    def put(self, request, source_id: int):
        """Store the source's read token, replacing any, then queue a sync."""
        serializer = MarketReadTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        MarketSourceService().set_read_token(
            source_id, serializer.validated_data["read_token"], request.user
        )
        return Response(market_source_details(source_id))

    @extend_schema(request=None, responses=MarketSourceSerializer)
    def delete(self, request, source_id: int):
        """Forget the source's read token, then queue a sync; 200 also without a token."""
        MarketSourceService().remove_read_token(source_id, request.user)
        return Response(market_source_details(source_id))
