from django.db import models


class RoleEntityPermissionBase(models.Model):
    """A role's actions on one item, overriding the role's default actions for its resource type.

    `permissions` is the same bit mask as `RolePermission.permissions`; 0 means no
    actions on the item. Each concrete model adds the item foreign key, named in
    `soft_delete_kept_link_fields`. A rule goes with its role and with its item when
    the item is purged; moving the item to the recycle bin keeps the rule, so a
    restored item keeps its access.
    """

    # The item FK of every concrete model: binning the item leaves the rule as it is
    # (see tables.services.soft_delete.is_kept_link), and the FK's CASCADE deletes it
    # on purge.
    soft_delete_kept_link_fields = (
        "graph",
        "agent_definition",
        "python_code_tool",
        "mcp_tool",
        "source_collection",
        "secret",
        "storage_file",
    )

    role = models.ForeignKey("rbac.Role", on_delete=models.CASCADE, related_name="+")
    permissions = models.IntegerField(default=0)

    class Meta:
        abstract = True


class RoleFlowEntityPermission(RoleEntityPermissionBase):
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
    python_code_tool = models.ForeignKey(
        "tables.PythonCodeTool", on_delete=models.CASCADE, related_name="role_entity_permissions"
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
    mcp_tool = models.ForeignKey(
        "tables.McpTool", on_delete=models.CASCADE, related_name="role_entity_permissions"
    )

    class Meta:
        db_table = "rbac_role_mcp_tool_entity_permission"
        constraints = [
            models.UniqueConstraint(
                fields=["role", "mcp_tool"], name="rbac_role_mcp_tool_entity_permission_uniq"
            )
        ]


class RoleKnowledgeSourceEntityPermission(RoleEntityPermissionBase):
    source_collection = models.ForeignKey(
        "tables.SourceCollection", on_delete=models.CASCADE, related_name="role_entity_permissions"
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
