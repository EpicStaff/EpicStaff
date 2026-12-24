from django.apps import AppConfig
from django.db.models.signals import post_delete


class RbacConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "rbac"

    def ready(self):
        from rbac.access.entity_permissions._rule_deletions import _recompute_after_rule_deleted
        from rbac.access.entity_permissions.ceiling import EntityPermissionRoleAssignmentCheck
        from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
        from rbac.authorship import checks  # noqa: F401
        from rbac.governance.role_assignment_checks import register_role_assignment_check

        # Assigning a role must not hand out, on any single item, more than the assigner holds.
        register_role_assignment_check(EntityPermissionRoleAssignmentCheck())

        for kind in ENTITY_PERMISSION_KINDS.values():
            # A rule deleted with its item (a purge) leaves the role's computed mask
            # wider than its rules until it is recomputed.
            post_delete.connect(
                _recompute_after_rule_deleted,
                sender=kind.rule_model,
                weak=False,
                dispatch_uid=f"rbac.entity_permission_rule_deleted.{kind.code}",
            )
