from django.db import models


class RoleEntityPermissionBase(models.Model):
    """A role's actions on one item, overriding the role's permissions for new items of its
    resource type.

    `permissions` is the same bit mask as `RolePermission.permissions`; 0 means no
    actions on the item. A rule goes with its role, and with its item when the item is
    purged. Moving the item to the recycle bin keeps the rule, so a restored item keeps
    its access: each concrete model adds the item foreign key and names it in its own
    `soft_delete_kept_link_fields` (see tables.services.soft_delete.is_kept_link), and
    the FK's CASCADE deletes the rule on purge.
    """

    role = models.ForeignKey("rbac.Role", on_delete=models.CASCADE, related_name="+")
    permissions = models.IntegerField(default=0)

    class Meta:
        abstract = True


class RoleFlowEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("graph",)
    graph = models.ForeignKey(
        "tables.Graph", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_flow_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "graph"], name="rbac_role_flow_entity_permission_uniq"
            )
        ]


class RoleAgentEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("agent_definition",)
    agent_definition = models.ForeignKey(
        "agents.AgentDefinition", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_agent_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "agent_definition"], name="rbac_role_agent_entity_permission_uniq"
            )
        ]


class RolePythonToolEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("python_code_tool",)
    python_code_tool = models.ForeignKey(
        "tools.PythonCodeTool", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_python_tool_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "python_code_tool"],
                name="rbac_role_python_tool_entity_permission_uniq",
            )
        ]


class RoleMcpToolEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("mcp_tool",)
    mcp_tool = models.ForeignKey(
        "tools.McpTool", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_mcp_tool_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "mcp_tool"], name="rbac_role_mcp_tool_entity_permission_uniq"
            )
        ]


class RoleKnowledgeSourceEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("source_collection",)
    source_collection = models.ForeignKey(
        "knowledge.SourceCollection",
        on_delete=models.CASCADE,
        related_name="role_entity_permissions",
    )

    class Meta:
        db_table = "rbac_role_knowledge_source_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "source_collection"],
                name="rbac_role_knowledge_source_entity_permission_uniq",
            )
        ]


class RoleSecretEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("secret",)
    secret = models.ForeignKey(
        "tables.Secret", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_secret_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "secret"], name="rbac_role_secret_entity_permission_uniq"
            )
        ]


class RoleFileEntityPermission(RoleEntityPermissionBase):
    soft_delete_kept_link_fields = ("storage_file",)
    storage_file = models.ForeignKey(
        "tables.StorageFile", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_file_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "storage_file"], name="rbac_role_file_entity_permission_uniq"
            )
        ]
