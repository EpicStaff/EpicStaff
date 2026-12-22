from django.db import models
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from tables.models.base_models import (
    ActiveManager,
    SoftDeleteFields,
    SoftDeleteMixin,
    TimestampMixin,
    soft_delete_consistency_constraint,
)

#: The sandbox's own venv every built-in tool runs in: it holds each library they import.
BUILTIN_TOOLS_SYSTEM_VENV = "builtin_tools"


def normalize_tool_variables(raw: object) -> list[dict]:
    """Return a tool's `variables` value as the list of named variable dicts readers expect.

    `PythonCodeTool.variables` is stored without a shape check: an API create or an
    import of an old export can leave a dict (an args JSON schema), a string or a list
    with other entries in it. Readers treat a value that is not a list as declaring
    no variables, and skip entries that are not dicts with a string `name`.
    """
    if not isinstance(raw, list):
        return []
    return [
        variable
        for variable in raw
        if isinstance(variable, dict) and isinstance(variable.get("name"), str)
    ]


def tool_user_input_defaults(variables: list[dict]) -> dict:
    """Return the default value of each user input of a tool's declared variables, by name.

    A run passes them to the tool's code as globals; a variable without a default gives none.
    """
    return {
        variable["name"]: variable["default_value"]
        for variable in variables
        if variable.get("input_type") in ("user_input", "mixed")
        and variable.get("default_value") is not None
    }


class PythonCodeTool(
    OrgScopedModel, LastEditTrackedModel, TimestampMixin, SoftDeleteMixin, models.Model
):
    objects = ActiveManager()

    name = models.TextField()
    description = models.TextField()
    variables = models.JSONField(default=list, blank=True)
    python_code = models.ForeignKey("tables.PythonCode", on_delete=models.CASCADE, null=False)
    built_in = models.BooleanField(default=False)
    libraries = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Libraries a built-in tool's code imports, from its requirements.txt, as venv "
            'libraries ({"name": ..., "specification": "==<version>"}). A copy of the tool '
            "gets a venv with them. Empty for a custom tool."
        ),
    )
    labels = models.ManyToManyField("tables.Label", blank=True, related_name="python_code_tools")

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_pythoncodetool"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint("tables_pythoncodetool_soft_delete_consistency"),
            models.UniqueConstraint(
                fields=["org", "name"],
                condition=models.Q(active=True),
                name="unique_pythoncodetool_name_per_org",
            ),
        ]

    def records_last_edit(self) -> bool:
        # Built-in tools are shared by every organization; an editor of one org
        # must not be shown to the others.
        return not self.built_in

    @property
    def declared_variables(self) -> list[dict]:
        """The tool's variables as a list of variable dicts; read them through this.

        `variables` is stored unchecked (see `normalize_tool_variables`), so a malformed
        value reads as no variables. The stored value is never rewritten on read.
        """
        return normalize_tool_variables(self.variables)

    @property
    def system_venv(self) -> str | None:
        """The sandbox's own venv this tool runs in; None for a tool that is not built in."""
        return BUILTIN_TOOLS_SYSTEM_VENV if self.built_in else None


class PythonCodeToolConfig(OrgScopedModel, SoftDeleteFields):
    name = models.CharField(blank=False, null=False, max_length=255)
    tool = models.ForeignKey("PythonCodeTool", on_delete=models.CASCADE)
    configuration = models.JSONField(default=dict)

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_pythoncodetoolconfig"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(
                "tables_pythoncodetoolconfig_soft_delete_consistency"
            )
        ]
        unique_together = (
            "org",
            "tool",
            "name",
        )
