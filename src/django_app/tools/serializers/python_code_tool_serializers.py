from django.db import transaction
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
from rest_framework import serializers
from tables.exceptions import (
    BuiltInToolModificationError,
    PythonCodeToolConfigSerializerError,
)
from tables.models.label_models import Label
from tables.serializers.model_serializers.python_serializers import PythonCodeSerializer
from tables.serializers.utils.description_sanitizer import validate_tool_description
from tables.serializers.utils.org_scoped_labels import (
    org_scoped_label_ids,
    prefetched_labels,
    set_org_scoped_labels,
)
from tables.serializers.utils.soft_delete_fields import (
    ExcludeSoftDeleteFieldsMixin,
)
from tables.services.copy_services.helpers import (
    apply_python_code_fields,
    create_python_code,
)

from tools.models import PythonCodeTool, PythonCodeToolConfig
from tools.validators.python_code_tool_config_validator import PythonCodeToolConfigValidator


class PythonCodeToolSerializer(
    AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin, serializers.ModelSerializer
):
    python_code = PythonCodeSerializer()
    built_in = serializers.ReadOnlyField()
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
    # Apart from `labels`: the client sends `labels` back on every save, and a built-in
    # label id there is refused because it belongs to no organization.
    built_in_labels = serializers.SerializerMethodField()

    class Meta:
        model = PythonCodeTool
        fields = [
            "id",
            "name",
            "description",
            "variables",
            "python_code",
            "built_in",
            "labels",
            "built_in_labels",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "built_in", "created_by", "created_at", "updated_at"]

    def get_built_in_labels(self, instance) -> list[int]:
        labels = prefetched_labels(instance)
        if labels is not None:
            return sorted(label.id for label in labels if label.org_id is None)
        return list(
            instance.labels.filter(org__isnull=True).order_by("id").values_list("id", flat=True)
        )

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

            for attr, value in validated_data.items():
                if attr != "built_in":
                    setattr(instance, attr, value)
            instance.save()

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
