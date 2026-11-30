from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.scoping.fields import (
    resolve_active_org_id,
)
from rest_framework import serializers
from tables.models.secret_models import Secret
from tables.models.webhook_models import (
    NgrokWebhookConfig,
    ProviderType,
    WebhookSourceMode,
    WebhookTrigger,
    WebhookTriggerAuthKind,
    webhook_path_validator,
)
from tables.serializers.utils.list_fields import BoundedListField
from tables.serializers.utils.soft_delete_fields import KeptLinkPrimaryKeyRelatedField
from tables.services.webhook_allowed_senders import (
    MAX_RAW_ALLOWED_SENDER_ENTRIES,
    AllowedSendersError,
    allowed_sender_entries_to_store,
)
from tables.services.webhook_reachability import (
    TELEGRAM_NEEDS_PUBLIC_HTTPS,
    TWILIO_NEEDS_PUBLIC_HTTPS,
    is_public_https_url,
)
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
    # The hex form, as it appears in the trigger's URLs.
    public_id = serializers.UUIDField(format="hex", read_only=True)
    source_mode = serializers.ChoiceField(
        choices=WebhookSourceMode.choices,
        required=False,
        help_text=(
            "`any` (default): every sender. `list`: only senders inside `allowed_source_cidrs`, "
            "judged by the address nginx reports. Limits senders; the secret is still required."
        ),
    )
    allowed_source_cidrs = BoundedListField(
        child=serializers.CharField(max_length=100),
        max_length=MAX_RAW_ALLOWED_SENDER_ENTRIES,
        required=False,
        help_text=(
            "`list` mode only (1-50 distinct entries, at most 200 sent): IPv4/IPv6 addresses, "
            "CIDR ranges or `preset:telegram`, stored normalised. Empty with `any`."
        ),
    )

    @transaction.atomic
    def create(self, validated_data):
        from tables.services.webhook_trigger_service import WebhookTriggerService

        # A true create — always inserts a new row. `validate()` already
        # rejects a `path` the organization holds before we get here (path is
        # unique per organization regardless of provider_type), so this always
        # creates a brand-new WebhookTrigger row. No existing-row lookup/merge/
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
            source_mode=validated_data["source_mode"],
            allowed_source_cidrs=validated_data["allowed_source_cidrs"],
            org_id=org_id,
            created_by=validated_data.get("created_by"),
        )

        ngrok_data = validated_data.get("ngrok_config")
        WebhookTriggerService().sync_provider_config(trigger, ngrok_data)

        self._sync_auth(trigger, validated_data)

        return trigger

    @staticmethod
    def _requested_auth(
        trigger: WebhookTrigger | None, data: dict
    ) -> tuple[str, Secret | None] | None:
        """The auth kind and secret this request sets on the trigger, or None if it sets none.

        None also when the request repeats the trigger's current auth: the secret was
        validated when it was linked, and it may be in the recycle bin now, where it can't
        be read back.
        """
        if "auth_secret_id" not in data and "auth_kind" not in data:
            return None

        existing = getattr(trigger, "auth", None)
        kind = data.get("auth_kind")
        if kind is None:
            kind = existing.kind if existing is not None else WebhookTriggerAuthKind.WEBHOOK

        secret = data.get("auth_secret_id", existing.secret if existing is not None else None)
        if (
            existing is not None
            and existing.kind == kind
            and existing.secret_id == (secret.pk if secret is not None else None)
        ):
            return None
        return kind, secret

    def _sync_auth(self, trigger: WebhookTrigger, validated_data: dict) -> bool:
        """Apply `auth_secret_id`/`auth_kind` onto this trigger's user-settable auth row.

        A no-op when the request sets no auth or repeats the current one. When the
        resulting kind is `telegram`, also re-registers the Telegram trigger nodes
        attached to this trigger: a secret change must reach Telegram's `setWebhook` at
        once, not on the next unrelated node save.

        Returns:
            Whether the attached Telegram trigger nodes were re-registered.
        """
        requested_auth = self._requested_auth(trigger, validated_data)
        if requested_auth is None:
            return False
        kind, secret = requested_auth

        from tables.services.webhook_trigger_service import WebhookTriggerService

        try:
            WebhookTriggerService().set_trigger_auth_secret(trigger, secret=secret, kind=kind)
        except ValueError as e:
            raise serializers.ValidationError({"auth_secret_id": str(e)}) from e

        if kind != WebhookTriggerAuthKind.TELEGRAM:
            return False
        self._resync_telegram_nodes(trigger, saved_change="The secret")
        return True

    @staticmethod
    def _resync_telegram_nodes(trigger: WebhookTrigger, saved_change: str) -> None:
        from tables.services.telegram_trigger_service import TelegramTriggerService

        warning = TelegramTriggerService().reregister_trigger_nodes(
            trigger, saved_change=saved_change
        )
        if warning:
            # Read by to_representation, which adds it to the response.
            trigger._telegram_registration_warning = warning

    def update(self, instance, validated_data):
        from tables.services.webhook_trigger_service import WebhookTriggerService

        # Update the existing trigger in place (no get_or_create) so a
        # provider_type change re-points the same row instead of spawning
        # a new WebhookTrigger.

        new_provider = validated_data.get("provider_type", instance.provider_type)
        old_path = instance.path
        instance.path = validated_data.get("path", instance.path)
        instance.provider_type = new_provider
        path_changed = instance.path != old_path
        if path_changed:
            # The old one-segment URL named the old path; the new path never had one.
            instance.legacy_path_route = False
        old_senders = (instance.source_mode, instance.allowed_source_cidrs)
        instance.source_mode = validated_data.get("source_mode", instance.source_mode)
        instance.allowed_source_cidrs = validated_data.get(
            "allowed_source_cidrs", instance.allowed_source_cidrs
        )
        senders_changed = (instance.source_mode, instance.allowed_source_cidrs) != old_senders
        instance.save()

        ngrok_data = validated_data.get("ngrok_config")

        service = WebhookTriggerService()
        service.sync_provider_config(instance, ngrok_data)
        if path_changed or senders_changed:
            # The path and the allowed senders are the trigger's, so no config row is saved
            # when only they change.
            service.register_webhooks_after_commit(
                f"WebhookTrigger ID: {instance.pk} path or allowed senders changed"
            )

        telegram_nodes_resynced = self._sync_auth(instance, validated_data)

        if path_changed and not telegram_nodes_resynced:
            # Telegram keeps calling the old path, which the webhook service no longer serves.
            self._resync_telegram_nodes(instance, saved_change="The new path")

        return instance

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        ngrok = getattr(instance, "ngrok", None)
        rep["ngrok_config"] = NgrokConfigInlineSerializer(ngrok).data if ngrok else None
        try:
            from tables.services.webhook_trigger_service import (
                WebhookTriggerService,
                build_legacy_webhook_url,
                build_webhook_url,
            )

            base_url = WebhookTriggerService().get_tunnel_url_for_trigger(instance)
            if base_url is None:
                rep["live_url"] = None
                rep["legacy_url"] = None
            else:
                rep["live_url"] = build_webhook_url(base_url, instance)
                rep["legacy_url"] = build_legacy_webhook_url(base_url, instance)
        except Exception:
            logger.exception("Failed to resolve live_url for WebhookTrigger id=%s", instance.pk)
            rep["live_url"] = None
            rep["legacy_url"] = None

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
        if self.instance is not None:
            org_id = self.instance.org_id
        else:
            request = self.context.get("request")
            org_id = resolve_active_org_id(request) if request is not None else None
        try:
            validate_path_uniqueness(
                path=path,
                org_id=org_id,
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

        switch_refusal = self._refusal_to_switch_to_direct(data, effective_provider)
        if switch_refusal:
            raise serializers.ValidationError({"provider_type": switch_refusal})

        auth_refusal = self._refusal_to_set_auth_on_direct(data, effective_provider)
        if auth_refusal:
            # Reported on the field the request sent: a rotated secret alone keeps the kind.
            field = "auth_kind" if "auth_kind" in data else "auth_secret_id"
            raise serializers.ValidationError({field: auth_refusal})

        self._validate_allowed_senders(data)

        return data

    def _validate_allowed_senders(self, data: dict) -> None:
        """Judge the mode and entries the trigger will have after this request, and put the
        ones to store into `data`.

        Entries not sent are kept while the mode stays the same, and cleared when it
        changes: switching to `list` then needs entries in the same request.
        """
        trigger = self.instance
        source_mode = data.get(
            "source_mode", trigger.source_mode if trigger else WebhookSourceMode.ANY
        )
        if "allowed_source_cidrs" in data:
            entries = data["allowed_source_cidrs"]
        elif trigger is not None and trigger.source_mode == source_mode:
            return
        else:
            entries = []
        try:
            data["allowed_source_cidrs"] = allowed_sender_entries_to_store(
                source_mode, entries, stored_entries=trigger.allowed_source_cidrs if trigger else ()
            )
        except AllowedSendersError as error:
            raise serializers.ValidationError({"allowed_source_cidrs": str(error)}) from error
        data["source_mode"] = source_mode

    def _refusal_to_switch_to_direct(
        self, data: dict, effective_provider: str | None
    ) -> str | None:
        """Why an existing trigger cannot become direct: Telegram or Twilio already use it
        and this server has no public https address for them to call."""
        trigger = self.instance
        if (
            trigger is None
            or effective_provider != ProviderType.DIRECT
            or trigger.provider_type == ProviderType.DIRECT
            or is_public_https_url(settings.WEBHOOK_PUBLIC_BASE_URL)
        ):
            return None

        existing_auth = getattr(trigger, "auth", None)
        # update() is not atomic (see SecretUseCheckedViewSetMixin), so a refusal from
        # set_trigger_auth_secret comes after the path and provider are saved. Refusals
        # that can be judged up front are made here and in _refusal_to_set_auth_on_direct;
        # the rest (a changed auth kind, a node of another type, a secret that is too short
        # or not a valid Telegram token) still leave the path and provider saved. That is
        # why the stored kind decides here, not the requested one: a request asking for
        # another kind would pass this check and then be refused after the switch.
        auth_kind = existing_auth.kind if existing_auth else data.get("auth_kind")
        # all_objects: a binned channel or node still holds its trigger and comes back with
        # it on restore, as set_trigger_auth_secret counts them.
        if (
            auth_kind == WebhookTriggerAuthKind.TWILIO
            or trigger.twilio_channels(manager="all_objects").exists()
        ):
            return TWILIO_NEEDS_PUBLIC_HTTPS
        if (
            auth_kind == WebhookTriggerAuthKind.TELEGRAM
            or trigger.telegram_trigger_nodes(manager="all_objects").exists()
        ):
            return TELEGRAM_NEEDS_PUBLIC_HTTPS
        return None

    def _refusal_to_set_auth_on_direct(
        self, data: dict, effective_provider: str | None
    ) -> str | None:
        """Why the requested Telegram or Twilio auth cannot be set: the trigger will be
        direct and this server has no public https address for them to call.

        Judged before anything is saved, for a new trigger and an existing one alike;
        set_trigger_auth_secret refuses the same, but in update() only after the path and
        provider are saved and sent to the webhook service.
        """
        if effective_provider != ProviderType.DIRECT or is_public_https_url(
            settings.WEBHOOK_PUBLIC_BASE_URL
        ):
            return None

        requested_auth = self._requested_auth(self.instance, data)
        if requested_auth is None:
            return None
        kind, _ = requested_auth
        if kind == WebhookTriggerAuthKind.TELEGRAM:
            return TELEGRAM_NEEDS_PUBLIC_HTTPS
        if kind == WebhookTriggerAuthKind.TWILIO:
            return TWILIO_NEEDS_PUBLIC_HTTPS
        return None

    class Meta:
        model = WebhookTrigger
        fields = [
            "id",
            "path",
            "provider_type",
            "ngrok_config",
            "auth_secret_id",
            "auth_kind",
            "public_id",
            "legacy_path_route",
            "source_mode",
            "allowed_source_cidrs",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["public_id", "legacy_path_route", "created_by", "created_at"]
        # Replaces the generated validators to drop DRF's unique-path check, which
        # `validate_path_uniqueness` does with its own message. The format check stays.
        extra_kwargs = {"path": {"validators": [webhook_path_validator]}}
        validators = []
