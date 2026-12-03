from rest_framework import serializers

from tables.models import WebhookTrigger
from tables.models.webhook_models import WebhookSourceMode, webhook_path_validator
from tables.serializers.utils.list_fields import BoundedListField
from tables.services.webhook_allowed_senders import (
    MAX_RAW_ALLOWED_SENDER_ENTRIES,
    AllowedSendersError,
    allowed_sender_entries_to_store,
)
from tables.services.webhook_trigger_service import validate_path_uniqueness


class WebhookTriggerImportSerializer(serializers.ModelSerializer):
    """Needs `context={"org_id": ...}` to validate: paths are unique per organization.

    A file without the allowed-sender fields imports as `any` with no entries. The
    entries are judged by the same rules as the API, so an edited file cannot store
    what the API refuses. A file without `is_enabled` imports the trigger Online.
    """

    source_mode = serializers.ChoiceField(
        choices=WebhookSourceMode.choices, default=WebhookSourceMode.ANY
    )
    allowed_source_cidrs = BoundedListField(
        child=serializers.CharField(max_length=100),
        max_length=MAX_RAW_ALLOWED_SENDER_ENTRIES,
        default=list,
    )
    is_enabled = serializers.BooleanField(default=True)

    class Meta:
        model = WebhookTrigger
        fields = [
            "id",
            "path",
            "provider_type",
            "source_mode",
            "allowed_source_cidrs",
            "is_enabled",
        ]
        # Replaces the generated validators: DRF builds a server-wide unique-path check
        # from the partial legacy-URL constraint without its condition, which would
        # refuse a path another organization holds. `validate` checks within the org.
        extra_kwargs = {"path": {"validators": [webhook_path_validator]}}
        validators = []

    def validate(self, attrs):
        validate_path_uniqueness(
            path=attrs.get("path"),
            org_id=self.context["org_id"],
            exclude_pk=self.instance.pk if self.instance else None,
        )
        try:
            attrs["allowed_source_cidrs"] = allowed_sender_entries_to_store(
                attrs["source_mode"],
                attrs["allowed_source_cidrs"],
                stored_entries=self.instance.allowed_source_cidrs if self.instance else (),
            )
        except AllowedSendersError as error:
            raise serializers.ValidationError({"allowed_source_cidrs": str(error)}) from error
        return attrs
