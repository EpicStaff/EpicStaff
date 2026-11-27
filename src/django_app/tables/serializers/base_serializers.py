from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.scoping.fields import (
    resolve_active_org_id,
)
from rest_framework import serializers
from rest_framework.exceptions import APIException
from tables.models.secret_models import Secret
from tables.models.webhook_models import (
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
    WebhookTriggerAuthKind,
    webhook_path_validator,
)
from tables.serializers.utils.soft_delete_fields import KeptLinkPrimaryKeyRelatedField
from tables.services.webhook_trigger_service import validate_path_uniqueness
from utils.logger import logger


class NgrokConfigInlineSerializer(serializers.Serializer):
    # Nested, so this serializer has no instance of its own: the kept-link field reads
    # the persisted token from the parent trigger's `ngrok` row.
    parent_attribute = "ngrok"

    name = serializers.CharField(max_length=50)
    auth_token_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="auth_token_secret",
        required=False,
        allow_null=True,
    )
    domain = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True
    )
    region = serializers.ChoiceField(
        choices=NgrokWebhookConfig.Region.choices,
        default=NgrokWebhookConfig.Region.EU,
    )


class WebhookTriggerNestedSerializer(
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    provider_type = serializers.ChoiceField(
        choices=ProviderType.choices, required=False, allow_null=True
    )
    ngrok_config = NgrokConfigInlineSerializer(required=False, allow_null=True)

    auth_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        required=False,
        allow_null=True,
        write_only=True,
    )
    auth_kind = serializers.ChoiceField(
        choices=[
            WebhookTriggerAuthKind.WEBHOOK,
            WebhookTriggerAuthKind.TELEGRAM,
            WebhookTriggerAuthKind.TWILIO,
        ],
        required=False,
        write_only=True,
    )

    @transaction.atomic
    def create(self, validated_data):
        from tables.services.webhook_trigger_service import WebhookTriggerService

        # A true create — always inserts a new row. `validate()` already
        # rejects any `path` duplicate before we get here (path is globally
        # unique regardless of provider_type), so this always creates a
        # brand-new WebhookTrigger row. No existing-row lookup/merge/
        # config-deletion here — that get-or-create behavior used to
        # hijack another provider's row on a path collision.
        request = self.context.get("request")
        org_id = resolve_active_org_id(request) if request is not None else None
        if org_id is None:
            raise serializers.ValidationError(
                "Organization context is required to create a webhook trigger."
            )

        provider_type = validated_data.get("provider_type")
        trigger = WebhookTrigger.objects.create(
            path=validated_data.get("path"),
            provider_type=provider_type,
            org_id=org_id,
            created_by=validated_data.get("created_by"),
        )

        ngrok_data = validated_data.get("ngrok_config")
        WebhookTriggerService().sync_provider_config(trigger, ngrok_data)

        self._sync_auth(trigger, validated_data)

        return trigger

    def _sync_auth(self, trigger: WebhookTrigger, validated_data: dict) -> None:
        """Applies `auth_secret_id`/`auth_kind` onto this trigger's
        user-settable auth row (`kind=webhook` or `kind=telegram`). A no-op
        when the client omitted both keys entirely.

        When the resulting kind is `telegram`, also resyncs any
        `TelegramTriggerNode`s already attached to this trigger -- a
        user-initiated secret change must reach Telegram's `setWebhook`
        immediately, not just on the next unrelated node resave.
        """
        if "auth_secret_id" not in validated_data and "auth_kind" not in validated_data:
            return

        from tables.services.webhook_trigger_service import WebhookTriggerService

        existing = getattr(trigger, "auth", None)
        kind = validated_data.get("auth_kind")
        if kind is None:
            kind = existing.kind if existing is not None else WebhookTriggerAuthKind.WEBHOOK

        secret = validated_data.get(
            "auth_secret_id", existing.secret if existing is not None else None
        )
        if (
            existing is not None
            and existing.kind == kind
            and existing.secret_id == (secret.pk if secret is not None else None)
        ):
            # Nothing changed: the secret was validated when it was linked, and it may be in
            # the recycle bin now, where it can't be read back.
            return

        try:
            WebhookTriggerService().set_trigger_auth_secret(trigger, secret=secret, kind=kind)
        except ValueError as e:
            raise serializers.ValidationError({"auth_secret_id": str(e)}) from e

        if kind == WebhookTriggerAuthKind.TELEGRAM:
            self._resync_telegram_nodes(trigger)

    def _resync_telegram_nodes(self, trigger: WebhookTrigger) -> None:
        from tables.services.telegram_trigger_service import TelegramTriggerService

        telegram_service = TelegramTriggerService()
        registration_failures: list[str] = []
        for node in trigger.telegram_trigger_nodes.all():
            try:
                telegram_service.register_telegram_trigger(telegram_trigger_instance=node)
            except Exception as e:
                # An APIException detail is a message we wrote; the text of
                # any other exception is unvetted and may carry a secret.
                message = str(e.detail) if isinstance(e, APIException) else type(e).__name__
                logger.warning(
                    "[WebhookTrigger] Telegram re-registration failed for node {} "
                    "(trigger {}) after a secret update: {}. The secret was still "
                    "saved; registration will need to be retried.",
                    node.pk,
                    trigger.pk,
                    message,
                )
                registration_failures.append(f"node {node.pk}: {message}")

        if registration_failures:
            trigger._telegram_registration_warning = (
                "The secret was saved, but re-registering it with Telegram "
                "failed for one or more nodes and will need to be retried: "
                + "; ".join(registration_failures)
            )

    def update(self, instance, validated_data):
        from tables.services.webhook_trigger_service import WebhookTriggerService

        # Update the existing trigger in place (no get_or_create) so a
        # provider_type change re-points the same row instead of spawning
        # a new WebhookTrigger.

        new_provider = validated_data.get("provider_type", instance.provider_type)
        instance.path = validated_data.get("path", instance.path)
        instance.provider_type = new_provider
        instance.save()

        ngrok_data = validated_data.get("ngrok_config")

        WebhookTriggerService().sync_provider_config(instance, ngrok_data)

        self._sync_auth(instance, validated_data)

        return instance

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        ngrok = getattr(instance, "ngrok", None)
        rep["ngrok_config"] = NgrokConfigInlineSerializer(ngrok).data if ngrok else None
        try:
            from tables.services.webhook_trigger_service import WebhookTriggerService

            base_url = WebhookTriggerService().get_tunnel_url_for_trigger(instance)
            rep["live_url"] = (
                f"{base_url.rstrip('/')}/webhooks/{instance.path}" if base_url is not None else None
            )
        except Exception:
            logger.exception("Failed to resolve live_url for WebhookTrigger id=%s", instance.pk)
            rep["live_url"] = None

        auth = getattr(instance, "auth", None)
        # The id only, never the name or value: an edit form pre-selects it and
        # resolves the label from the secrets list, as with `auth_token_secret_id`.
        rep["auth"] = (
            {
                "kind": auth.kind,
                "secret_id": auth.secret_id,
                "secret_tail": auth.secret.tail if auth.secret_id else None,
            }
            if auth is not None
            else None
        )

        telegram_registration_warning = getattr(instance, "_telegram_registration_warning", None)
        if telegram_registration_warning:
            rep["telegram_registration_warning"] = telegram_registration_warning

        return rep

    def get_current_secret_reference(self, source):
        """The persisted secret on this trigger's auth row, for the `auth_secret_id` kept-link field.

        `auth_secret_id` is not a model attribute, so the kept-link field cannot read
        what the trigger links to now by its source.
        """
        assert source == "auth_secret_id", f"unexpected kept-link field source: {source!r}"
        existing = getattr(self.instance, "auth", None)
        # The id is enough to compare with: loading the secret row would cost a query.
        return existing.secret_id if existing is not None else None

    def validate(self, data):
        data = super().validate(data)

        provider_type = data.get("provider_type")
        effective_provider = data.get(
            "provider_type", self.instance.provider_type if self.instance else None
        )
        ngrok = data.get("ngrok_config")

        path = data.get("path", self.instance.path if self.instance else None)
        try:
            validate_path_uniqueness(
                path=path,
                exclude_pk=self.instance.pk if self.instance else None,
            )
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages[0] if e.messages else str(e)) from e

        if ngrok and effective_provider == ProviderType.DIRECT:
            raise serializers.ValidationError(
                "ngrok_config is not allowed when provider_type is 'direct'."
            )
        if provider_type == ProviderType.NGROK and not ngrok:
            raise serializers.ValidationError(
                "ngrok_config is required when provider_type is 'ngrok'."
            )

        return data

    class Meta:
        model = WebhookTrigger
        fields = [
            "id",
            "path",
            "provider_type",
            "ngrok_config",
            "auth_secret_id",
            "auth_kind",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["created_by", "created_at"]
        # Replaces the generated validators to drop DRF's unique-path check, which
        # `validate_path_uniqueness` does with its own message. The format check stays.
        extra_kwargs = {"path": {"validators": [webhook_path_validator]}}
        validators = []
