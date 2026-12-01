from django.apps import AppConfig


class RbacConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "rbac"

    def ready(self):
        from rbac.access.entity_permissions.ceiling import EntityPermissionRoleAssignmentCheck
        from rbac.authorship import checks  # noqa: F401
        from rbac.governance.role_assignment_checks import register_role_assignment_check

        # Assigning a role must not hand out, on any single item, more than the assigner holds.
        register_role_assignment_check(EntityPermissionRoleAssignmentCheck())
