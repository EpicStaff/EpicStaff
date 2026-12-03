from datetime import UTC

from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from src.shared.schedule.trigger_builder import max_every_for_unit
from tables.constants.telegram_constants import TelegramRegistrationBlockerCode
from tables.models.graph_models import (
    Graph,
    ScheduleTriggerNode,
    TelegramTriggerNode,
    TelegramTriggerNodeField,
    WebhookTriggerNode,
)
from tables.models.secret_models import Secret
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuthKind,
)
from tables.serializers.base_serializer import (
    BaseGraphEntityMixin,
    ContentHashWritableMixin,
)
from tables.serializers.base_serializers import WebhookTriggerNestedSerializer
from tables.serializers.model_serializers.node_serializers.storage_access_list_serializers import (
    _storage_access_rows_field,
    _StorageAccessListsSerializerMixin,
)
from tables.serializers.model_serializers.python_serializers import PythonCodeSerializer
from tables.serializers.utils.mixins import NestedPythonCodeMixin
from tables.serializers.utils.reference_names import ReferenceNamesSerializerMixin
from tables.serializers.utils.soft_delete_fields import KeptLinkPrimaryKeyRelatedField
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tables.services.webhook_reachability import (
    TELEGRAM_NEEDS_PUBLIC_HTTPS,
    trigger_has_public_https_url,
)
from tables.validators.schedule_trigger_validator import (
    ScheduleTriggerInputParser,
    ScheduleTriggerValidator,
)
from tables.validators.trigger_payload_validator import validate_trigger_payload

_OTHER_NODE_TYPE_RELATED_NAME = {
    WebhookTriggerAuthKind.WEBHOOK: "telegram_trigger_nodes",
    WebhookTriggerAuthKind.TELEGRAM: "webhook_trigger_nodes",
}


def _reject_cross_type_trigger_conflict(wt: WebhookTrigger | None, expected_kind: str) -> None:
    if wt is None:
        return

    auth = getattr(wt, "auth", None)
    if auth is not None and auth.kind != expected_kind:
        raise serializers.ValidationError(
            {
                "webhook_trigger": (
                    f"This trigger is already configured for "
                    f"kind='{auth.kind}' auth (by a node, possibly in the recycle "
                    f"bin, or a reservation) and cannot be attached to a "
                    f"node expecting kind='{expected_kind}' auth."
                )
            }
        )

    other_related_name = _OTHER_NODE_TYPE_RELATED_NAME[expected_kind]
    # all_objects: a node in the recycle bin keeps its trigger until it's
    # purged, so restoring its flow can't give the trigger two node types.
    if getattr(wt, other_related_name)(manager="all_objects").exists():
        raise serializers.ValidationError(
            {
                "webhook_trigger": (
                    "This trigger is already attached to a different "
                    "trigger node type (possibly in the recycle bin) and "
                    "cannot also serve a "
                    f"kind='{expected_kind}' node -- a trigger serves "
                    "exactly one node type."
                )
            }
        )


class WebhookTriggerNodeSerializer(
    _StorageAccessListsSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    BaseGraphEntityMixin,
    NestedPythonCodeMixin,
    serializers.ModelSerializer,
):
    python_code = PythonCodeSerializer()
    webhook_trigger = KeptLinkPrimaryKeyRelatedField(
        queryset=WebhookTrigger.all_objects.all(), required=False, allow_null=True
    )
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    storage_access_list = _storage_access_rows_field("storage_access_list")

    class Meta(BaseGraphEntityMixin.Meta):
        model = WebhookTriggerNode
        fields = [
            "id",
            "uuid",
            "node_name",
            "node_number",
            "graph",
            "python_code",
            "webhook_trigger",
            "storage_access_list",
            "storage_grant_read",
            "storage_grant_write",
            "storage_grant_delete",
            "created_by",
            "test_payload",
            *BaseGraphEntityMixin.Meta.common_fields,
        ]
        # The code reaches files through `storage_access_list` alone; the old flags are
        # shown until their columns go.
        read_only_fields = [
            "node_number",
            "storage_grant_read",
            "storage_grant_write",
            "storage_grant_delete",
        ]
        extra_kwargs = {"test_payload": {"validators": [validate_trigger_payload]}}

    def validate(self, attrs):
        _reject_cross_type_trigger_conflict(
            attrs.get("webhook_trigger"), WebhookTriggerAuthKind.WEBHOOK
        )
        return attrs


class WebhookTriggerNodeReadSerializer(WebhookTriggerNodeSerializer):
    webhook_trigger = WebhookTriggerNestedSerializer(read_only=True)


class TelegramTriggerNodeFieldSerializer(ContentHashWritableMixin, serializers.ModelSerializer):
    class Meta:
        model = TelegramTriggerNodeField
        fields = [
            "id",
            "parent",
            "field_name",
            "variable_path",
            "content_hash",
        ]


class TelegramTriggerNodeSerializer(
    ReferenceNamesSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    reference_name_fields = {"telegram_bot_api_key_secret_id": "secret"}

    telegram_bot_api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="telegram_bot_api_key_secret",
        required=False,
        allow_null=True,
    )
    webhook_trigger = KeptLinkPrimaryKeyRelatedField(
        queryset=WebhookTrigger.all_objects.all(), required=False, allow_null=True
    )
    fields = TelegramTriggerNodeFieldSerializer(many=True)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = TelegramTriggerNode
        fields = [
            "id",
            "uuid",
            "node_name",
            "node_number",
            "telegram_bot_api_key_secret_id",
            "graph",
            "fields",
            "webhook_trigger",
            "created_by",
            "test_payload",
            *BaseGraphEntityMixin.Meta.common_fields,
        ]
        read_only_fields = ["node_number"]
        extra_kwargs = {"test_payload": {"validators": [validate_trigger_payload]}}

    def validate(self, attrs):
        attrs = super().validate(attrs)

        wt = attrs.get("webhook_trigger")

        # Only a new or changed link: the flow bulk save resends the trigger with every
        # change to the node (`self.instance` is the stored node there too), and an existing
        # link the server can no longer serve is reported by the `public_url_not_https`
        # registration blocker instead of blocking every save of the node and its flow.
        links_new_trigger = wt is not None and (
            self.instance is None or wt.pk != self.instance.webhook_trigger_id
        )
        if links_new_trigger and not trigger_has_public_https_url(wt):
            raise serializers.ValidationError({"webhook_trigger": TELEGRAM_NEEDS_PUBLIC_HTTPS})

        _reject_cross_type_trigger_conflict(wt, WebhookTriggerAuthKind.TELEGRAM)

        return attrs

    def create(self, validated_data):
        fields_data = validated_data.pop("fields", [])
        node = TelegramTriggerNode.objects.create(**validated_data)
        for item in fields_data:
            TelegramTriggerNodeField.objects.create(telegram_trigger_node=node, **item)
        return node

    def update(self, instance, validated_data):
        fields_data = validated_data.pop("fields", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if fields_data is not None:
            instance.fields.all().delete()
            for item in fields_data:
                TelegramTriggerNodeField.objects.create(telegram_trigger_node=instance, **item)

        return instance


class TelegramTriggerNodeReadSerializer(TelegramTriggerNodeSerializer):
    webhook_trigger = WebhookTriggerNestedSerializer(read_only=True)


class TelegramTriggerNodeDataFieldsSerializer(serializers.Serializer):
    data = serializers.JSONField()


class TelegramRegistrationBlockerSerializer(serializers.Serializer):
    code = serializers.ChoiceField(
        choices=[code.value for code in TelegramRegistrationBlockerCode],
        help_text="Stable machine-readable reason; switch on this, not on `message`.",
    )
    message = serializers.CharField(
        help_text="Human-readable explanation. Never contains a secret value."
    )


class TelegramWebhookInfoSerializer(serializers.Serializer):
    """Read-only shape of `TelegramWebhookStatus` for the node's webhook-info action."""

    registered_url = serializers.CharField(allow_null=True)
    expected_url = serializers.CharField(allow_null=True)
    is_match = serializers.BooleanField(
        allow_null=True,
        help_text=(
            "False when Telegram has no webhook set or it points elsewhere; "
            "null only when `expected_url` is null."
        ),
    )
    pending_update_count = serializers.IntegerField(allow_null=True)
    last_error_message = serializers.CharField(allow_null=True)
    last_error_date = serializers.DateTimeField(allow_null=True, default_timezone=UTC)
    registration_blocker = TelegramRegistrationBlockerSerializer(
        allow_null=True,
        help_text=(
            "Why registering this node's webhook cannot work, derived from its "
            "configuration without calling Telegram; null when nothing blocks it. "
            "Independent of `registered_url`/`is_match`, which still reflect Telegram."
        ),
    )


_MAX_EVERY_BY_UNIT = {
    unit: max_every_for_unit(unit) for unit in ScheduleTriggerNode.TimeUnit.values
}


class _ScheduleIntervalInputSerializer(serializers.Serializer):
    every = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        # The per-unit limit is enforced by ScheduleTriggerValidator; this is the
        # widest of them, so the OpenAPI schema is bounded too.
        max_value=max(_MAX_EVERY_BY_UNIT.values()),
        help_text="Largest value per unit: "
        + ", ".join(f"{unit} {limit}" for unit, limit in _MAX_EVERY_BY_UNIT.items())
        + ".",
    )
    unit = serializers.ChoiceField(
        choices=ScheduleTriggerNode.TimeUnit.choices,
        required=False,
        allow_null=True,
    )
    weekdays = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_null=True,
        allow_empty=True,
    )


class _ScheduleEndInputSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=ScheduleTriggerNode.EndType.choices)
    date_time = serializers.CharField(required=False, allow_null=True)
    max_runs = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class _ScheduleConfigInputSerializer(serializers.Serializer):
    """Wire-shape DTO for the nested `schedule` block. Primitive shape only.

    Used both as the OpenAPI schema for the `schedule` field on
    ScheduleTriggerNodeSerializer and as the shape validator inside
    ScheduleTriggerInputParser. Domain rules and wire↔model translation live
    in tables.validators.schedule_trigger_validator.
    """

    run_mode = serializers.ChoiceField(
        choices=ScheduleTriggerNode.RunMode.choices,
        required=False,
        allow_null=True,
    )
    timezone = serializers.CharField(required=False, allow_null=True)
    start_date_time = serializers.CharField(required=False, allow_null=True)
    interval = _ScheduleIntervalInputSerializer(required=False, allow_null=True)
    end = _ScheduleEndInputSerializer(required=False, allow_null=True)


class ScheduleTriggerNodeSerializer(
    AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin, serializers.Serializer
):
    """Shape/type validation only. Domain rules → ScheduleTriggerValidator.
    Persistence → ScheduleTriggerService.

    Translates the nested `schedule` block to/from the model's flat columns and
    converts naive ISO datetimes between the user's tz and UTC at the boundary.
    """

    id = serializers.IntegerField(read_only=True)
    uuid = serializers.UUIDField(read_only=True)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    node_name = serializers.CharField(max_length=255)
    node_number = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(required=False)
    metadata = serializers.JSONField(required=False)
    content_hash = serializers.CharField(required=False, allow_null=True)
    schedule = _ScheduleConfigInputSerializer(required=False, allow_null=True, write_only=True)
    current_runs = serializers.IntegerField(read_only=True)
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            return super().to_internal_value(data)
        data = dict(data)
        raw_schedule = data.pop("schedule", serializers.empty)
        attrs = super().to_internal_value(data)
        if raw_schedule is not serializers.empty:
            attrs.update(
                ScheduleTriggerInputParser().parse_to_internal_value(raw_schedule, self.instance)
            )
        return attrs

    def validate(self, attrs):
        state = ScheduleTriggerValidator.compose_state(self.instance, attrs, self.initial_data)
        ScheduleTriggerValidator().validate(state, self.instance)
        return attrs

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        rep["schedule"] = ScheduleTriggerInputParser.render_to_representation(instance)
        return rep

    def create(self, validated_data):
        return ScheduleTriggerService().create_node(validated_data)

    def update(self, instance, validated_data):
        return ScheduleTriggerService().update_node(instance, validated_data)
