"""The active organization's plugins from the Store: add one, remove it, add it back, see what
removing it stops, and ask the organization's admins for one.

Plain APIViews (recipe D of the RBAC guide), one per action, each through the four layers:

1. authentication: a person's JWT only, as the Store (`STORE_AUTHENTICATION`); API keys are
   refused (`DenyApiKeyAuth`), so a leaked key, a member's own included, adds no plugin and
   sends no email, and no plugin credential is ever read;
2. organization: `X-Organization-Id` is required and resolved by `OrgContextService` (a
   non-member gets 403, a SuperAdmin naming an unknown organization 404);
3. verb gate: adding, removing and resuming need `organizations.update`
   (`access.plugin_management`) in that organization. Of the built-in roles only Org Admin
   holds it, and a custom role holding it may do the same; no resource type of its own, so no
   built-in role changes. Requesting needs only membership: it is for those without it. The
   caller's permissions are resolved once per request and handed to the services and the
   state reader;
4. rows: the grant is always the active organization's, found by (plugin, organization), and a
   request only ever the caller's own; no grant id or organization id is read from the client.

Every answer but the preview is the plugin's state in the organization
(`OrganizationPluginSerializer`), whose `actions` the page offers. None reads a body.
"""

from dataclasses import dataclass

from drf_spectacular.utils import extend_schema
from rbac.access.effective import EffectivePermissions
from rbac.access.org_context import OrgContextService
from rbac.access.resolver import PermissionResolver
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from plugins.access.organization_plugin_state import OrganizationPluginStateReader
from plugins.access.plugin_management import can_manage_plugins
from plugins.lifecycle.organization_plugin_service import OrganizationPluginService
from plugins.market.market_updates import market_update_of
from plugins.models import Plugin
from plugins.plugin_requests.plugin_request_notifier import (
    PluginRequestNotifier,
    default_request_notifier,
)
from plugins.plugin_requests.plugin_request_service import PluginRequestService
from plugins.serializers.organization_plugins import OrganizationPluginSerializer
from plugins.serializers.suspension import SuspendPreviewSerializer
from plugins.views.plugin_store import StoreView


@dataclass(frozen=True)
class OrganizationCaller:
    """The active organization and the caller's permissions there, resolved once."""

    org_id: int
    effective: EffectivePermissions


class OrganizationPluginBaseView(StoreView):
    def resolve_caller(self, request, *, must_manage: bool) -> OrganizationCaller:
        """The active organization and the caller's permissions there; with `must_manage`,
        refused unless the caller may manage its plugins."""
        org_id = OrgContextService().resolve(request=request)
        effective = PermissionResolver().resolve(request.user, org_id)
        if must_manage and not can_manage_plugins(effective):
            raise PermissionDenied("You do not have permission to perform this action.")
        return OrganizationCaller(org_id, effective)

    def state_response(
        self,
        request,
        identifier: str,
        caller: OrganizationCaller,
        status_code: int,
        notifier: PluginRequestNotifier | None = None,
    ) -> Response:
        plugin = Plugin.objects.with_upgrade_facts(with_manifest=True).get(identifier=identifier)
        state = OrganizationPluginStateReader(notifier=notifier).for_plugin(
            plugin,
            caller.org_id,
            request.user,
            caller.effective,
            market_update=market_update_of(plugin),
        )
        return Response(OrganizationPluginSerializer(state).data, status=status_code)


class OrganizationPluginView(OrganizationPluginBaseView):
    @extend_schema(request=None, responses={201: OrganizationPluginSerializer})
    def post(self, request, identifier: str):
        """Add the plugin to the active organization, with the access its version declares."""
        caller = self.resolve_caller(request, must_manage=True)
        OrganizationPluginService().add(identifier, caller.org_id, request.user, caller.effective)
        return self.state_response(request, identifier, caller, status.HTTP_201_CREATED)


class OrganizationPluginResumeView(OrganizationPluginBaseView):
    @extend_schema(request=None, responses=OrganizationPluginSerializer)
    def post(self, request, identifier: str):
        """Add back a plugin removed from the active organization; one a SuperAdmin suspended
        needs a SuperAdmin."""
        caller = self.resolve_caller(request, must_manage=True)
        OrganizationPluginService().resume(
            identifier, caller.org_id, request.user, caller.effective
        )
        return self.state_response(request, identifier, caller, status.HTTP_200_OK)


class OrganizationPluginRemovalPreviewView(OrganizationPluginBaseView):
    @extend_schema(responses=SuspendPreviewSerializer)
    def get(self, request, identifier: str):
        """What removing the plugin from the active organization stops. A list whose rows the
        caller may not read keeps its `total` and comes with no `items`; `default_models` is
        empty unless the caller reads LLM configs."""
        caller = self.resolve_caller(request, must_manage=True)
        preview = OrganizationPluginService().removal_preview(
            identifier, caller.org_id, caller.effective
        )
        return Response(SuspendPreviewSerializer(preview).data)


class OrganizationPluginRemoveView(OrganizationPluginBaseView):
    @extend_schema(request=None, responses=OrganizationPluginSerializer)
    def post(self, request, identifier: str):
        """Remove the plugin from the active organization: it stops at once, and its data is
        kept until the grace period ends. A SuperAdmin's removal only a SuperAdmin undoes."""
        caller = self.resolve_caller(request, must_manage=True)
        OrganizationPluginService().remove(
            identifier, caller.org_id, request.user, caller.effective
        )
        return self.state_response(request, identifier, caller, status.HTTP_200_OK)


class OrganizationPluginRequestView(OrganizationPluginBaseView):
    @extend_schema(request=None, responses={201: OrganizationPluginSerializer})
    def post(self, request, identifier: str):
        """Ask the active organization's admins, by email, to add the plugin."""
        caller = self.resolve_caller(request, must_manage=False)
        # One notifier for the request and the answer's `request_blocked`, so they agree.
        notifier = default_request_notifier()
        PluginRequestService(notifier).request(
            identifier, caller.org_id, request.user, caller.effective
        )
        return self.state_response(
            request, identifier, caller, status.HTTP_201_CREATED, notifier=notifier
        )
