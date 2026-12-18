from django.db import transaction
from proxies.sandbox.models import SandboxVenvBinding
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import (
    AuthorStampingSerializerMixin,
    AuthorSummarySerializerMixin,
    LastEditFieldsSerializerMixin,
)
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    OrgScopedUniqueTogetherValidator,
    OrgScopedUniqueValidator,
    OrgVisiblePrimaryKeyRelatedField,
)
from rbac.serializers.entity_permission_fields import EntityActionsAllowedSerializerMixin
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.fields import SkipField
from tables.exceptions import (
    BuiltInToolModificationError,
    PythonCodeToolConfigSerializerError,
)
from tables.models.label_models import Label
from tables.models.python_models import (
    PythonCode,
    PythonCodeResult,
    PythonCodeTool,
    PythonCodeToolConfig,
)
from tables.models.secret_models import Secret
from tables.serializers.base_serializer import ContentHashWritableMixin
from tables.serializers.model_serializers.secret_serializers import SecretNameSerializer
from tables.serializers.utils.description_sanitizer import validate_tool_description
from tables.serializers.utils.org_scoped_labels import (
    org_scoped_label_ids,
    set_org_scoped_labels,
)
from tables.serializers.utils.soft_delete_fields import (
    ExcludeSoftDeleteFieldsMixin,
    KeptLinkPrimaryKeyRelatedField,
)
from tables.services.copy_services.helpers import (
    apply_python_code_fields,
    create_python_code,
)
from tables.services.secrets.parse_code import parse_secret_names
from tables.validators.execution_timeout_validator import normalize_execution_timeout
from tables.validators.python_code_tool_config_validator import (
    PythonCodeToolConfigValidator,
)
from tables.validators.python_entrypoint_validator import validate_python_entrypoint


class PythonCodeSerializer(ContentHashWritableMixin, serializers.ModelSerializer):
    secrets = SecretNameSerializer(
        many=True,
        read_only=True,
        source="linked_secrets",
        help_text=(
            "Secrets this code is allowed to read, by name. Includes a secret in the "
            "recycle bin, which stays linked until it's purged."
        ),
    )
    secret_ids = KeptLinkPrimaryKeyRelatedField(
        many=True,
        queryset=Secret.all_objects.all(),
        source="secrets",
        write_only=True,
        required=False,
        help_text=("Secrets this code is allowed to read."),
    )
    venv_id = OrgScopedPrimaryKeyRelatedField(
        source="venv",
        queryset=SandboxVenvBinding.objects.all(),
        required=False,
        allow_null=True,
        help_text="The virtual environment this code runs in. Null runs it in the default one.",
    )

    class Meta:
        model = PythonCode
        fields = [
            "id",
            "code",
            "entrypoint",
            "venv_id",
            "global_kwargs",
            "secrets",
            "secret_ids",
            "execution_timeout",
        ]
        read_only_fields = ["id"]
        extra_kwargs = {
            "code": {"allow_blank": True},
            "entrypoint": {"allow_blank": True, "validators": [validate_python_entrypoint]},
        }

    def validate_execution_timeout(self, value: int) -> int:
        return normalize_execution_timeout(value)

    def _current_python_code(self):
        """The persisted PythonCode for this field, resolved through the parent when nested."""
        if self.instance is not None:
            return self.instance
        parent_instance = getattr(self.parent, "instance", None)
        if parent_instance is None:
            return None
        return getattr(parent_instance, self.field_name, None)

    def get_current_secret_reference(self, source):
        """The persisted secrets for the `secret_ids` kept-link field, resolved through the parent when nested.

        Nested under a parent, this serializer has no instance of its own, so the
        kept-link field cannot read what the PythonCode links to now by its source.
        """
        python_code = self._current_python_code()
        return getattr(python_code, source, None) if python_code is not None else None

    def validate(self, attrs):
        """Reject code that reads a secret this PythonCode did not declare."""
        attrs = super().validate(attrs)

        code = attrs.get("code")
        if code is None:
            code = getattr(self.instance, "code", "") or ""

        if "secrets" in attrs:
            declared = {secret.name for secret in attrs["secrets"]}
        else:
            current = self._current_python_code()
            declared = (
                {secret.name for secret in current.linked_secrets()}
                if current is not None
                else set()
            )

        parsed = parse_secret_names(code=code)
        undeclared = parsed - declared
        if undeclared:
            raise serializers.ValidationError(
                {"secret_ids": self._undeclared_message(undeclared=undeclared, declared=declared)}
            )

        return attrs

    def _undeclared_message(self, *, undeclared: set[str], declared: set[str]) -> str:
        """Name what is wrong and list what would work."""
        # Sorted because `undeclared` is a set: unsorted, the same failure would
        # word itself differently between runs.
        calls = ", ".join(f'get_secret("{name}")' for name in sorted(undeclared))
        selected = ", ".join(sorted(declared)) or "none"
        available = ", ".join(self._available_secret_names()) or "none"
        return (
            f"Code calls {calls} but "
            f"{'those secrets are' if len(undeclared) > 1 else 'that secret is'} "
            f"not selected for this node. Selected: {selected}. "
            f"Available in this organization: {available}. "
            "Select them under Secrets, or remove the calls."
        )

    def _available_secret_names(self) -> list[str]:
        """The names of the secrets the caller may view, or empty when they cannot be determined."""
        request = self.context.get("request")
        if request is None:
            return []
        try:
            resolver = EntityPermissionResolver.for_request(request)
        except APIException:
            # No active organization or no membership in it: no secret to list.
            return []
        viewable = resolver.accessible(kind_for_model(Secret))
        return sorted(viewable.values_list("name", flat=True))


# Where a view puts the `PythonToolCodeLock` of its caller, for a response about one tool.
_CODE_EDIT_LOCK_CONTEXT_KEY = "python_tool_code_lock"
# Where the reason fields keep the `ToolLockReasons` they read, by tool id, for one response.
_LOCK_REASONS_CONTEXT_KEY = "python_tool_lock_reasons"


class _ToolLockReasonField(serializers.CharField):
    """Why the caller may not change part of the tool (spec 8.2), or null when they may.

    `part` names a field of the `ToolLockReasons` the view's `PythonToolCodeLock`
    returns. Rendered only when the view put a lock in the context; left out otherwise,
    never computed per row of a list.
    """

    def __init__(self, part: str):
        super().__init__(read_only=True, allow_null=True)
        self._part = part

    def get_attribute(self, instance) -> str | None:
        lock = self.context.get(_CODE_EDIT_LOCK_CONTEXT_KEY)
        if lock is None:
            raise SkipField()
        # Every reason field reads the same reach: read it once per tool and response.
        reasons_by_tool = self.context.setdefault(_LOCK_REASONS_CONTEXT_KEY, {})
        if instance.pk not in reasons_by_tool:
            reasons_by_tool[instance.pk] = lock.lock_reasons(instance)
        return getattr(reasons_by_tool[instance.pk], self._part)


class PythonCodeToolSerializer(
    EntityActionsAllowedSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    python_code = PythonCodeSerializer()
    built_in = serializers.ReadOnlyField()
    is_favorite = serializers.BooleanField(read_only=True, default=False)
    code_edit_locked_reason = _ToolLockReasonField("code")
    model_facing_fields_locked_reason = _ToolLockReasonField("model_facing_fields")
    # Per-org unique name → clean 400 instead of a DB IntegrityError (500).
    name = serializers.CharField(
        validators=[
            OrgScopedUniqueValidator(
                queryset=PythonCodeTool.objects.all(),
                message="A tool with this name already exists.",
                global_queryset=PythonCodeTool.objects.filter(built_in=True),
                global_message="A built-in tool with this name already exists.",
            )
        ]
    )
    labels = OrgScopedPrimaryKeyRelatedField(
        many=True,
        required=False,
        queryset=Label.objects.filter(scope=Label.Scope.TOOL),
    )

    class Meta:
        model = PythonCodeTool
        fields = [
            "id",
            "name",
            "description",
            "variables",
            "python_code",
            "is_favorite",
            "built_in",
            "use_storage",
            "code_edit_locked_reason",
            "model_facing_fields_locked_reason",
            "labels",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "built_in", "created_by", "created_at", "updated_at"]

    def validate_description(self, value: str) -> str:
        """See validate_tool_description: this text reaches the LLM tool schema verbatim."""
        return validate_tool_description(value)

    def validate(self, attrs):
        """Refuse any change to a built-in tool other than its labels.

        Runs in `is_valid()`, before the view's `perform_update`, so a refused request
        never reaches the connection-impact check. A built-in tool is shared by every
        org, so that check would otherwise run against a row no org owns.
        """
        attrs = super().validate(attrs)
        if self.instance is not None and self.instance.built_in and attrs.keys() - {"labels"}:
            raise BuiltInToolModificationError(
                "Built-in tools cannot be modified, except for labels"
            )
        return attrs

    def to_representation(self, instance):
        """Scope the serialized `labels` to the active org.

        `PythonCodeTool.labels` is a single M2M; a shared built-in tool
        (`org=None`) can carry attachments from several orgs on the same
        row. Without this, GET would leak another org's label ids on that
        shared row.
        """
        representation = super().to_representation(instance)
        representation["labels"] = org_scoped_label_ids(instance, self.context.get("request"))
        return representation

    def create(self, validated_data):
        labels = validated_data.pop("labels", [])
        python_code_data = validated_data.pop("python_code")
        with transaction.atomic():
            python_code = create_python_code(python_code_data=python_code_data)
            python_code_tool = PythonCodeTool.objects.create(
                python_code=python_code, **validated_data
            )
            set_org_scoped_labels(python_code_tool, labels, self.context.get("request"))
        return python_code_tool

    def update(self, instance, validated_data):
        labels = validated_data.pop("labels", None)
        python_code_data = validated_data.pop("python_code", None)

        with transaction.atomic():
            if python_code_data:
                apply_python_code_fields(
                    python_code=instance.python_code,
                    python_code_data=python_code_data,
                )

            # Only the columns the request changes are written: the rest of `instance` may
            # be older than the row, and writing it back would undo another save.
            changed_fields = [attr for attr in validated_data if attr != "built_in"]
            for attr in changed_fields:
                setattr(instance, attr, validated_data[attr])
            instance.save(update_fields=[*changed_fields, "updated_at"])

            if labels is not None:
                set_org_scoped_labels(instance, labels, self.context.get("request"))

        return instance


class PythonCodeToolConfigSerializer(
    ExcludeSoftDeleteFieldsMixin, AuthorSummarySerializerMixin, serializers.ModelSerializer
):
    # Org isolation (hybrid): built-in tools OR the caller's active-org custom ones.
    tool = OrgVisiblePrimaryKeyRelatedField(queryset=PythonCodeTool.objects.all())

    def __init__(self, *args, tool_config_validator=None, **kwargs):
        super().__init__(*args, **kwargs)

        self.tool_config_validator = tool_config_validator or PythonCodeToolConfigValidator(
            validate_null_fields=True,
            validate_missing_required_fields=True,
        )

    class Meta:
        model = PythonCodeToolConfig
        fields = "__all__"
        read_only_fields = ["org", "created_by"]
        # Per-org unique (tool, name) → clean 400 instead of a DB IntegrityError.
        validators = [
            OrgScopedUniqueTogetherValidator(
                queryset=PythonCodeToolConfig.objects.all(),
                fields=["tool", "name"],
                error_field="name",
                message="A config with this name already exists for this tool.",
            )
        ]

    def validate(self, data: dict):
        name = data.get("name")
        tool = data.get("tool")
        configuration = data.get("configuration", {})

        if name is None:
            raise PythonCodeToolConfigSerializerError("Name for configuration is not provided.")
        if tool is None:
            raise PythonCodeToolConfigSerializerError("Tool is not provided.")
        if configuration is None:
            raise PythonCodeToolConfigSerializerError("Configuration is not provided.")

        try:
            validated_configuration = self.tool_config_validator.validate(
                name=name,
                tool=tool,
                configuration=configuration,
            )
            data["configuration"] = validated_configuration
        except serializers.ValidationError as e:
            raise PythonCodeToolConfigSerializerError(e.message) from e

        return data


class PythonCodeResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = PythonCodeResult
        fields = [
            "execution_id",
            "status",
            "result_data",
            "stderr",
            "stdout",
            "returncode",
            "created_at",
            "finished_at",
        ]
