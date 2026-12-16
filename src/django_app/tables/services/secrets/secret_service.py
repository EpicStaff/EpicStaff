import functools

from django.db import transaction
from rbac.authorship.last_edit import record_last_edit
from src.shared.models import UserAction
from tables.models import Secret
from tables.models.webhook_models import WebhookTriggerAuth
from tables.services.secrets.encryption import secret_encryption
from tables.services.secrets.exceptions import SecretValueRejectedError
from tables.services.secrets.secret_use_service import SecretActor, secret_use_service
from tables.services.secrets.value_change_propagation import (
    forget_telegram_registrations,
    push_changed_value,
)
from tables.validators.secret_name_validator import validate_secret_name
from tables.validators.trigger_auth_secret_validator import validate_trigger_auth_plaintext
from user_audit.recorder import record_user_action


class SecretService:
    """Create/update Secret rows."""

    def create(self, *, text: str, system: bool = False, **fields) -> Secret:
        """Encrypt `text` and save it as a new Secret.

        Validates the name itself as a guard: callers that skip a serializer
        (quickstart, system storage credentials) build their names on the
        server, so a forbidden name here is a programming error.
        """
        secret = Secret(system=system, **fields)
        validate_secret_name(secret.name)
        secret_encryption.encrypt(text=text).write_to(secret)
        # One transaction: the secret never exists without what its first save writes
        # with it, the rules that hide it from roles among them (NewEntityPermissionWriter).
        with transaction.atomic():
            secret.save()
        return secret

    @transaction.atomic
    def change_value(self, *, secret: Secret, text: str, actor: SecretActor | None) -> Secret:
        """Replace `secret`'s value with `text`, keeping its id and name.

        Everything bound to the secret (by FK, by name, by header marker) uses the new
        value from its next run. The integrations that hold the value between runs get
        it after commit: the post_save signal re-pushes the trigger registry, then
        `push_changed_value` re-registers Telegram webhooks and runs the registered
        value-change listeners. Records one UPDATED user action and the last edit;
        neither carries the value or its tail.

        Args:
            secret: Already resolved in the caller's active organization.

        Raises:
            SecretUseDeniedError: `actor` may not change this secret's value.
            SecretValueRejectedError: A webhook trigger authenticated by this secret
                cannot accept `text`.
            SecretTooLargeError: `text` exceeds the size limit.
        """
        secret_use_service.check_value_change(actor, secret_id=secret.pk)
        self._validate_for_trigger_auths(secret=secret, text=text)
        secret_encryption.encrypt(text=text).write_to(secret)
        secret.save(update_fields=["value", "tail", "updated_at"])
        forget_telegram_registrations(secret.pk)
        # Registered after save, so it runs after the signal's trigger registry re-push.
        # robust: the change has committed, so a failing push must not turn it into a 500.
        transaction.on_commit(functools.partial(push_changed_value, secret.pk), robust=True)
        record_last_edit(secret, actor.user if actor is not None else None)
        # Recorded here rather than left to the audit middleware's fallback, which would
        # name the record after the custom action (`value`) instead of UPDATED.
        record_user_action(action=UserAction.UPDATED, org_id=secret.org_id, target=secret)
        return secret

    def _validate_for_trigger_auths(self, *, secret: Secret, text: str) -> None:
        # all_objects: a binned trigger keeps its auth, and its restore would use the value.
        kinds = set(
            WebhookTriggerAuth.all_objects.filter(secret=secret).values_list("kind", flat=True)
        )
        try:
            for kind in kinds:
                validate_trigger_auth_plaintext(text, kind=kind)
        except ValueError as error:
            raise SecretValueRejectedError(str(error)) from None


secret_service = SecretService()
