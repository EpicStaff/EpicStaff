from functools import partial

from django.apps import AppConfig
from django.db.models.signals import post_delete, post_save


def _write_rules_of_new_entity(writer, kind, instance, created, **kwargs):
    if created:
        writer.write_for(kind, [instance])


class RbacConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "rbac"

    def ready(self):
        from rbac.access.entity_permissions._rule_deletions import _recompute_after_rule_deleted
        from rbac.access.entity_permissions.ceiling import EntityPermissionRoleAssignmentCheck
        from rbac.access.entity_permissions.new_entity_writer import NewEntityPermissionWriter
        from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
        from rbac.authorship import checks  # noqa: F401
        from rbac.governance.role_assignment_checks import register_role_assignment_check

        # Assigning a role must not hand out, on any single item, more than the assigner holds.
        register_role_assignment_check(EntityPermissionRoleAssignmentCheck())

        # An item saved for the first time is hidden from the roles that do not apply
        # their Default Actions to new items. The registry names the models, so a new
        # kind is connected without being listed here; `bulk_create` sends no signal
        # and is covered by the managers of those models (tables.models.base_models).
        writer = NewEntityPermissionWriter()
        for kind in ENTITY_PERMISSION_KINDS.values():
            # A rule deleted with its item (a purge) leaves the role's computed mask
            # wider than its rules until it is recomputed.
            post_delete.connect(
                _recompute_after_rule_deleted,
                sender=kind.rule_model,
                weak=False,
                dispatch_uid=f"rbac.entity_permission_rule_deleted.{kind.code}",
            )
            if kind.supports_auto_grant:
                post_save.connect(
                    partial(_write_rules_of_new_entity, writer, kind),
                    sender=kind.model,
                    weak=False,
                    dispatch_uid=f"rbac.new_entity_permissions.{kind.code}",
                )
