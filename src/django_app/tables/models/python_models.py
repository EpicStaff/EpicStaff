from django.conf import settings
from django.db import models
from django.db.models import Prefetch
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel

from tables.models.base_models import (
    ActiveManager,
    ContentHashMixin,
    SoftDeleteFields,
    SoftDeleteMixin,
    TimestampMixin,
    soft_delete_consistency_constraint,
    without_internal_rows,
)

#: The sandbox's own venv every built-in tool runs in: it holds each library they import.
BUILTIN_TOOLS_SYSTEM_VENV = "builtin_tools"

#: Where `linked_secrets_prefetch()` puts a PythonCode's secrets, binned ones included.
LINKED_SECRETS_ATTR = "prefetched_linked_secrets"


def linked_secrets_prefetch(python_code_path: str) -> Prefetch:
    """Prefetch the secrets the PythonCode at `python_code_path` links to, for `linked_secrets()`."""
    secret_model = PythonCode.secrets.field.related_model
    return Prefetch(
        f"{python_code_path}__secrets",
        queryset=without_internal_rows(secret_model.all_objects.all()),
        to_attr=LINKED_SECRETS_ATTR,
    )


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


def default_execution_timeout() -> int:
    # A callable, so the default follows deployment configuration instead of being frozen
    # into the migration. NOTE: migrations reference it by import path; never rename or move.
    return settings.DEFAULT_EXECUTION_TIMEOUT_SECONDS


class PythonCode(ContentHashMixin, models.Model):
    venv = models.ForeignKey(
        "proxies.SandboxVenvBinding",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="python_codes",
    )
    code = models.TextField()
    entrypoint = models.TextField(default="main")
    global_kwargs = models.JSONField(default=dict)
    secrets = models.ManyToManyField("Secret", blank=True, related_name="python_codes")
    execution_timeout = models.PositiveIntegerField(
        default=default_execution_timeout,
        help_text="Seconds a single run of this code may take before it is killed.",
    )

    def linked_secrets(self):
        """Every secret this code links to, binned ones included: they stay linked until purged.

        For editing only. Running the code reads `secrets` (live only), so a binned secret
        is never delivered. Uses `linked_secrets_prefetch()` when the query added it; a plain
        `secrets` prefetch can't be used, since its cache holds live secrets only.
        """
        prefetched = getattr(self, LINKED_SECRETS_ATTR, None)
        if prefetched is not None:
            return prefetched
        return list(without_internal_rows(self.secrets.model.all_objects.filter(python_codes=self)))

    def forget_linked_secrets(self) -> None:
        """Drop the prefetched list after the links change: a plain attribute, so nothing else does."""
        self.__dict__.pop(LINKED_SECRETS_ATTR, None)


class PythonCodeTool(
    OrgScopedModel, LastEditTrackedModel, TimestampMixin, SoftDeleteMixin, models.Model
):
    objects = ActiveManager()

    name = models.TextField()
    description = models.TextField()
    variables = models.JSONField(default=list, blank=True)
    python_code = models.ForeignKey("PythonCode", on_delete=models.CASCADE, null=False)
    built_in = models.BooleanField(default=False)
    use_storage = models.BooleanField(default=False)
    libraries = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Libraries a built-in tool's code imports, from its requirements.txt, as venv "
            'libraries ({"name": ..., "specification": "==<version>"}). A copy of the tool '
            "gets a venv with them. Empty for a custom tool."
        ),
    )
    labels = models.ManyToManyField("Label", blank=True, related_name="python_code_tools")

    class Meta(OrgScopedModel.Meta):
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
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
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]
        unique_together = (
            "org",
            "tool",
            "name",
        )


class PythonCodeResult(OrgScopedModel, models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        COMPLETED = "completed"
        ERROR = "error"

    python_code = models.ForeignKey(
        "PythonCode", on_delete=models.SET_NULL, null=True, related_name="executions"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, default=None)

    execution_id = models.CharField(max_length=255, primary_key=True)
    result_data = models.TextField(null=True, default=None)
    stderr = models.TextField(default="")
    stdout = models.TextField(default="")
    returncode = models.IntegerField(null=True, default=None)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
