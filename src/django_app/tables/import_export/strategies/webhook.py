from typing import Any, Literal

from django.db.models import Q
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.preparation import shape_error_label
from rbac.authorship import resolve_author
from rbac.models.enums import ResourceType

from tables.import_export.linked_secrets import (
    LinkedSecretsStrategy,
    exported_secret_name,
    secret_name_key,
)
from tables.import_export.serializers.webhook import WebhookTriggerImportSerializer
from tables.models import Secret, WebhookTrigger
from tables.models.webhook_models import WebhookTriggerAuth, WebhookTriggerAuthKind
from tables.services.secrets import SecretResolutionError, secret_resolver
from tables.services.webhook_trigger_service import find_available_path
from tables.validators.trigger_auth_secret_validator import validate_trigger_auth_plaintext

_AUTH_KIND_KEY = "auth_kind"


class WebhookTriggerStrategy(LinkedSecretsStrategy):
    """A webhook trigger, with its auth as `auth_kind` and `auth_secret_name`.

    The auth is a row of its own holding the kind and the secret. An import creates it only
    with a secret: a trigger without auth is not open, the webhook service refuses every
    request to it. It is created on any server, also one Telegram cannot call.
    """

    entity_type = EntityType.WEBHOOK_TRIGGER
    linked_secret_fields = ("auth_secret",)
    owner_name_field = "path"
    resource_type = ResourceType.WEBHOOKS
    serializer_class = WebhookTriggerImportSerializer

    def get_instance(self, entity_id: int) -> WebhookTrigger | None:
        return WebhookTrigger.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: WebhookTrigger) -> dict:
        return {"id": instance.id, "name": instance.path}

    def extract_dependencies_from_instance(self, instance):
        return {}

    def export_entity(self, instance: Any) -> dict:
        return {**self.serializer_class(instance).data, **self.exported_secret_names(instance)}

    def exported_secret_names(self, instance: WebhookTrigger) -> dict[str, str | None]:
        auth: WebhookTriggerAuth | None = getattr(instance, "auth", None)
        secret_name = None if auth is None else exported_secret_name(auth.secret)
        return {
            _AUTH_KIND_KEY: None if secret_name is None else auth.kind,
            secret_name_key("auth_secret"): secret_name,
        }

    def shape_errors(
        self,
        export_data: dict,
        *,
        stage: Literal["before_conversion", "after_conversion"],
    ) -> list[str]:
        """After conversion: the secret's name, and a kind of auth this server knows beside one."""
        errors = super().shape_errors(export_data, stage=stage)
        if stage != "after_conversion":
            return errors
        for entry in self.file_entries(export_data):
            if self.named_secrets(entry) and _auth_kind(entry) not in WebhookTriggerAuthKind.values:
                errors.append(
                    f"{shape_error_label(self.entity_type, entry)}: {_AUTH_KIND_KEY} must be one "
                    f"of {', '.join(WebhookTriggerAuthKind.values)}."
                )
        return errors

    def get_org_scope_q(self, org_id: int) -> Q:
        # WebhookTrigger is org-scoped directly via OrgScopedModel (org_id is
        # NOT NULL at the DB layer, see migration 0206_webhook_trigger_org_not_null).
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> Any:
        org_id = kwargs.get("org_id")
        auth_kind = _auth_kind(data)
        auth_secret = self.linked_secrets(
            data, id_mapper, is_suitable=lambda secret: _can_authenticate(secret, auth_kind)
        )["auth_secret"]
        # Only a trigger imported as the main entity skips find_existing, so only
        # then can the path already be taken in this org.
        data = {**data, "path": find_available_path(data.get("path"), org_id)}
        serializer = self.serializer_class(data=data, context={"org_id": org_id})
        serializer.is_valid(raise_exception=True)

        trigger = serializer.save(org_id=org_id, created_by=resolve_author(kwargs.get("user")))
        if auth_secret is not None:
            WebhookTriggerAuth.objects.create(trigger=trigger, kind=auth_kind, secret=auth_secret)
        return trigger

    def find_existing(
        self, data: dict, id_mapper: IDMapper, org_id: int | None = None
    ) -> Any | None:
        """Reuse the importing org's live trigger with this path, if it has one."""
        return (
            WebhookTrigger.objects.filter(self.get_org_scope_q(org_id))
            .filter(path=data.get("path"))
            .first()
        )


def _auth_kind(entry: dict) -> Any:
    """Return the file's kind of auth; a file naming a secret without one means the API's default."""
    kind = entry.get(_AUTH_KIND_KEY)
    return WebhookTriggerAuthKind.WEBHOOK.value if kind is None else kind


def _can_authenticate(secret: Secret, kind: str) -> bool:
    """Tell whether a trigger with `kind` auth accepts the secret's value, as the API decides it."""
    try:
        plaintext = secret_resolver.resolve(
            secret_id=secret.pk, org_id=secret.org_id, context="WebhookTriggerAuth.secret (import)"
        )
        validate_trigger_auth_plaintext(plaintext, kind=kind)
    except (SecretResolutionError, ValueError):
        return False
    return True
