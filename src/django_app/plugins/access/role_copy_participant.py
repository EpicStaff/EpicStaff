from rbac.access.effective import EffectivePermissions
from rbac.governance.role_copy_participants import AfterCommitStep
from rbac.models import Role

from plugins.access.role_permission_service import PluginRolePermissionService
from plugins.audit import log_role_plugin_actions


class PluginRoleCopyParticipant:
    """Copies a role's plugin actions when rbac copies the role.

    Registered with rbac's role-copy participants at app load. The copy and its ceiling are
    `PluginRolePermissionService.copy_role_permissions`; each plugin whose actions changed is
    logged once the copy has committed.
    """

    def copy(
        self, *, actor, source: Role, role: Role, effective: EffectivePermissions
    ) -> AfterCommitStep:
        changes = PluginRolePermissionService().copy_role_permissions(
            actor, source, role, effective
        )

        def log_changes() -> None:
            for grant, before, after in changes:
                log_role_plugin_actions(
                    actor,
                    role_id=role.pk,
                    org_id=role.org_id,
                    identifier=grant.plugin.identifier,
                    before=before,
                    after=after,
                )

        return log_changes
