"""Adding a plugin to the active organization from the Store, removing it, and adding it back.

The grant lifecycle the SuperAdmin's admin runs (`PluginGrantService`, `PluginSuspensionService`,
`SuspendPreviewService`), for someone acting in their organization. Guards on top:

- the escalation ceiling: turning a plugin on gives its service account the plugin's declared
  access in the organization, so a caller may add or resume only a plugin whose access their
  own role holds (`assert_within_ceiling`; a SuperAdmin passes it);
- a removal by someone acting in the organization is a suspension with cause `organization`,
  and such a caller may resume only those; a SuperAdmin's removal, from the Store as from the
  admin, has cause `grant`, so a SuperAdmin's suspension binds the organization;
- the removal preview names only what the caller may read in the organization; the rest is
  counted.

A grant is always found by (plugin, organization), never by an id from the client, so another
organization's grant answers exactly as a missing one does. Every method takes the caller's
permissions in the organization, resolved once per request by the view, which also applies
the verb gate.
"""

import dataclasses

from rbac.access.asserts import assert_within_ceiling
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType

from plugins.access.declared_access import package_declared_access_bits
from plugins.access.organization_plugin_state import ORGANIZATION_RESUMABLE_CAUSES
from plugins.audit import GrantChannel
from plugins.exceptions import GrantNotFoundError, PluginNotFoundError
from plugins.lifecycle.grant_service import PluginGrantService
from plugins.lifecycle.suspend_preview_service import SuspendPreview, SuspendPreviewService
from plugins.lifecycle.suspension_service import PluginSuspensionService
from plugins.models import Plugin, PluginGrant, SuspensionCause

# The preview's named lists, and the resource a caller must read to see each list's names.
_PREVIEW_LIST_READ = {
    "organization_flows": ResourceType.FLOWS,
    "plugin_flows": ResourceType.FLOWS,
    "running_sessions": ResourceType.FLOWS,
    "triggers": ResourceType.FLOWS,
    "realtime_agents": ResourceType.AGENTS,
    "voice_channels": ResourceType.VOICE,
}


class OrganizationPluginService:
    """Add, remove and resume a plugin in one organization, for a caller acting there."""

    def add(
        self, identifier: str, org_id: int, actor, effective: EffectivePermissions
    ) -> PluginGrant:
        """Grant the plugin to organization `org_id`, as `PluginGrantService.grant` does.

        Raises:
            PluginNotFoundError: No plugin with this identifier has an approved version.
            PermissionEscalationError: The plugin declares access the caller's role lacks.
            PluginNotRunningError: The plugin is not running.
            OrganizationInactiveError: The organization is deactivated.
            PluginAlreadyGrantedError: The organization has a grant of it, in any state.
        """
        plugin = _plugin_with_package(identifier)
        if plugin is None:
            raise PluginNotFoundError()
        _assert_within_ceiling(plugin, effective)
        return PluginGrantService().grant(identifier, org_id, actor, via=GrantChannel.ORGANIZATION)

    def remove(
        self, identifier: str, org_id: int, actor, effective: EffectivePermissions
    ) -> PluginGrant:
        """Suspend the organization's grant: its runs, keys and pages stop at once, its data
        stays for the grace period. Cause `organization`, or `grant` for a SuperAdmin, whose
        removal the organization then cannot undo.

        Raises:
            GrantNotFoundError: The organization has no grant of the plugin.
            GrantNotSuspendableError: The grant's state cannot be suspended.
            PluginUninstallingError: The plugin is uninstalled or being deleted.
        """
        grant_id = _grant_in_organization(identifier, org_id)
        cause = SuspensionCause.GRANT if effective.is_superadmin else SuspensionCause.ORGANIZATION
        return PluginSuspensionService().suspend(identifier, grant_id, actor, cause=cause)

    def resume(
        self, identifier: str, org_id: int, actor, effective: EffectivePermissions
    ) -> PluginGrant:
        """Resume the organization's suspended grant.

        The ceiling is applied again: the plugin's current version may declare more access
        than the one that was added. A caller who is not a SuperAdmin resumes only a grant
        removed from the organization (`organization`), checked under the grant's lock.

        Raises:
            GrantNotFoundError: The organization has no grant of the plugin.
            PermissionEscalationError: The plugin declares access the caller's role lacks.
            GrantNotSuspendedError: The grant is not suspended.
            PluginUninstallingError: The plugin is uninstalled or being deleted.
            GrantSuspendedBySuperadminError: A SuperAdmin suspended it, and the caller is not
                one.
        """
        grant_id = _grant_in_organization(identifier, org_id)
        _assert_within_ceiling(_plugin_with_package(identifier), effective)
        return PluginSuspensionService().resume(
            identifier,
            grant_id,
            actor,
            allowed_causes=None if effective.is_superadmin else ORGANIZATION_RESUMABLE_CAUSES,
        )

    def removal_preview(
        self, identifier: str, org_id: int, effective: EffectivePermissions
    ) -> SuspendPreview:
        """What removing the plugin from the organization stops; reads only.

        A list whose rows the caller may not read in the organization keeps its total and
        loses its items; the default model settings, which name LLM configs, are left out
        unless the caller reads those.

        Raises:
            GrantNotFoundError: The organization has no grant of the plugin.
        """
        preview = SuspendPreviewService().build(
            identifier, _grant_in_organization(identifier, org_id)
        )
        hidden = {
            name: dataclasses.replace(getattr(preview, name), items=[])
            for name, resource_type in _PREVIEW_LIST_READ.items()
            if not effective.can(resource_type, Permission.READ)
        }
        if not effective.can(ResourceType.LLM_CONFIGS, Permission.READ):
            hidden["default_models"] = []
        return dataclasses.replace(preview, **hidden)


def _plugin_with_package(identifier: str) -> Plugin | None:
    return (
        Plugin.objects.select_related("current_package")
        .defer("current_package__icon_bytes")
        .filter(identifier=identifier, current_package__isnull=False)
        .first()
    )


def _assert_within_ceiling(plugin: Plugin, effective: EffectivePermissions) -> None:
    assert_within_ceiling(effective, package_declared_access_bits.get(plugin.current_package))


def _grant_in_organization(identifier: str, org_id: int) -> int:
    """The id of organization `org_id`'s grant of the plugin.

    Raises:
        GrantNotFoundError: It has none, whether or not another organization has one.
    """
    grant_id = (
        PluginGrant.objects.filter(plugin__identifier=identifier, org_id=org_id)
        .values_list("pk", flat=True)
        .first()
    )
    if grant_id is None:
        raise GrantNotFoundError()
    return grant_id
