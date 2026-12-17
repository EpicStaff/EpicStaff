from django.conf import settings
from django.db import models
from tables.models.base_models import SoftDeleteFields, soft_delete_consistency_constraint


class PythonCodeToolFavorite(SoftDeleteFields, models.Model):
    """Per-user favorite marker for a `PythonCodeTool`.

    Deliberately NOT org-scoped (not `OrgScopedModel`) — favoriting is a
    personal preference keyed off the user, not the org. Cross-org visibility
    of the underlying tool is still enforced by the viewset's org-scoped
    `get_queryset()`/`get_object()`, not by this model.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorited_python_code_tools",
    )
    tool = models.ForeignKey(
        "PythonCodeTool",
        on_delete=models.CASCADE,
        related_name="favorited_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tables_pythoncodetoolfavorite"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(
                "tables_pythoncodetoolfavorite_soft_delete_consistency"
            ),
            models.UniqueConstraint(
                fields=["user", "tool"],
                name="unique_python_tool_favorite",
            ),
        ]


class McpToolFavorite(SoftDeleteFields, models.Model):
    """Per-user favorite marker for an `McpTool`. See `PythonCodeToolFavorite`
    for the rationale on not being org-scoped."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorited_mcp_tools",
    )
    tool = models.ForeignKey(
        "McpTool",
        on_delete=models.CASCADE,
        related_name="favorited_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tables_mcptoolfavorite"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint("tables_mcptoolfavorite_soft_delete_consistency"),
            models.UniqueConstraint(
                fields=["user", "tool"],
                name="unique_mcp_tool_favorite",
            ),
        ]
