from rest_framework import serializers

from tables.models import WebhookTrigger
from tables.models.webhook_models import webhook_path_validator
from tables.services.webhook_trigger_service import validate_path_uniqueness


class WebhookTriggerImportSerializer(serializers.ModelSerializer):
    """Needs `context={"org_id": ...}` to validate: paths are unique per organization."""

    class Meta:
        model = WebhookTrigger
        fields = ["id", "path", "provider_type"]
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
        return attrs
