from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from loguru import logger
from src.shared.models import WebhookConfigData
from tables.import_export.utils import ensure_unique_slug
from tables.models.graph_models import WebhookTriggerNode
from tables.models.secret_models import Secret
from tables.models.webhook_models import (
    RealtimeChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.converter_service import ConverterService
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunAdmissionRefusedError, log_trigger_refusal_once
from tables.services.secrets import SecretResolutionError, secret_resolver
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from tables.services.webhook_reachability import (
    TELEGRAM_NEEDS_PUBLIC_HTTPS,
    TWILIO_NEEDS_PUBLIC_HTTPS,
    trigger_has_public_https_url,
)
from tables.validators.telegram_secret_token_validator import (
    validate_telegram_secret_token,
)
from utils.singleton_meta import SingletonMeta

if TYPE_CHECKING:
    from tables.models.user import User

USER_SETTABLE_AUTH_KINDS = (
    WebhookTriggerAuthKind.WEBHOOK,
    WebhookTriggerAuthKind.TELEGRAM,
    WebhookTriggerAuthKind.TWILIO,
)

AUTH_SECRET_MIN_LENGTH = 32

WEBHOOK_TRIGGER_PATH_MAX_LENGTH = WebhookTrigger._meta.get_field("path").max_length


class WebhookTriggerAuthRefusedError(Exception):
    """The auth kind or secret requested for a trigger cannot be set; the message says why."""


@dataclass(frozen=True)
class SavedWebhookTrigger:
    """A trigger created or updated through `WebhookTriggerService`.

    `telegram_registration_warning` names the attached Telegram nodes that failed to
    re-register with Telegram after the save; None when every node registered, or none
    was re-registered.
    """

    trigger: WebhookTrigger
    telegram_registration_warning: str | None


def build_webhook_url(base_url: str, trigger: WebhookTrigger) -> str:
    """Return the URL a sender calls for `trigger`: `<base>/webhooks/<public id hex>/<path>`.

    The only place the URL is built: the API's `live_url` and Telegram's callback URL
    (which appends "/") both come from here, and the webhook service routes this form.
    """
    return f"{base_url.rstrip('/')}/webhooks/{trigger.public_id.hex}/{trigger.path}"


def build_legacy_webhook_url(base_url: str, trigger: WebhookTrigger) -> str | None:
    """Return the old one-segment URL `<base>/webhooks/<path>` while the trigger answers on it."""
    if not trigger.legacy_path_route:
        return None
    return f"{base_url.rstrip('/')}/webhooks/{trigger.path}"


def validate_path_uniqueness(path: str, org_id: int, exclude_pk: int | None = None) -> None:
    """Refuse a path another live trigger of the same organization holds.

    Other organizations' triggers are not checked: every URL carries its trigger's own
    public id, and the message must not tell whether another organization holds the path.

    Raises:
        ValidationError: The organization already has a live trigger with this path.
    """
    taken = WebhookTrigger.objects.filter(org_id=org_id, path=path)
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    if taken.exists():
        raise ValidationError("A webhook trigger with this path already exists.")


def find_available_path(path: str, org_id: int) -> str:
    """Return `path` if no live trigger of the organization holds it, otherwise `path-N`.

    N starts at 2. The base is shortened, never the suffix, so the result fits
    `max_length`. The check and the later insert are not atomic: a concurrent
    write that takes the same path first makes the insert fail with an
    `IntegrityError` from the unique constraint. That race is not handled here.
    """
    taken_paths = list(WebhookTrigger.objects.filter(org_id=org_id).values_list("path", flat=True))
    available_path = ensure_unique_slug(
        base_name=path,
        existing_names=taken_paths,
        max_length=WEBHOOK_TRIGGER_PATH_MAX_LENGTH,
    )
    if available_path != path:
        logger.info(
            "Webhook trigger path '{}' is taken in org {}; using '{}'.",
            path,
            org_id,
            available_path,
        )
    return available_path


class WebhookTriggerService(metaclass=SingletonMeta):
    def __init__(
        self,
        session_manager_service: SessionManagerService,
        redis_service: RedisService,
        converter_service: ConverterService,
    ):
        self.converter_service = converter_service
        self.redis_service = redis_service
        self.session_manager_service = session_manager_service

    def get_trigger_filters(self, path: str, config_id: str | None = None) -> dict | None:
        """Build the ORM filter kwargs selecting the trigger nodes a webhook event starts.

        Shared by `WebhookTriggerNode` and `TelegramTriggerNode`. `config_id` is the
        `BaseTunnelConfigData.unique_id` (`"direct:<org_id>:<path>"`, the same id as
        `WebhookTrigger.get_redis_key()`) of the config the `webhook` service resolved from
        the request's URL path, never from the spoofable Host header. The filter is always
        scoped to that config's organization: paths are unique only within an
        organization, so a path alone would start flows in every organization that holds it.

        Returns:
            None (start nothing) when `config_id` is missing, empty or malformed (no
            colon, a prefix other than `direct`, no org segment, an org segment that is
            not an int), or names a path other than `path`. Otherwise the filter kwargs.
        """
        if not config_id or ":" not in config_id:
            # The webhook service always sends one; an event without it names no
            # organization, so it may not reach any.
            logger.error(
                "Webhook event for path '{}' carries no config id ({!r}) -- starting nothing.",
                path,
                config_id,
            )
            return None

        # Live triggers only: flow nodes keep their link to a binned trigger, and its
        # path is free for a new trigger while it's in the recycle bin. Online ones only:
        # an event the webhook service accepted just before the trigger went offline
        # must not start a flow after it.
        filters = {
            "webhook_trigger__path": path,
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
        }

        parts = config_id.split(":", 2)
        prefix = parts[0]
        # Any other prefix (an id from an older webhook service during a rolling deploy)
        # is dropped, never matched on the path alone.
        if prefix != "direct":
            logger.error(
                "Unknown config id prefix '{}' for config '{}' "
                "-- rejecting for org-scoping safety rather than falling back "
                "to an unscoped path-only match.",
                prefix,
                config_id,
            )
            return None

        if len(parts) != 3:
            logger.error(
                f"config_id '{config_id}' is missing the org segment "
                "(expected 'direct:<org_id>:<path>') -- rejecting for "
                "org-scoping safety."
            )
            return None

        _, org_id_str, registered_path = parts
        if registered_path != path:
            return None

        try:
            org_id = int(org_id_str)
        except ValueError:
            logger.error(f"Unparseable org segment in config_id '{config_id}' -- rejecting.")
            return None

        filters["webhook_trigger__org_id"] = org_id

        return filters

    def handle_webhook_trigger(
        self,
        path: str,
        payload: dict,
        config_id: str | None = None,
    ) -> None:
        filters = self.get_trigger_filters(path, config_id)
        if filters is None:
            return

        webhook_trigger_node_list = WebhookTriggerNode.objects.filter(**filters)

        for webhook_trigger_node in webhook_trigger_node_list:
            # One flow failing to start must not keep the other flows on this path
            # from running.
            try:
                # Persistent-variable merging is owned by run_session. The external
                # payload sits under a fixed key, so it reaches a persistent path only
                # where the flow editor declared one there.
                self.session_manager_service.run_session(
                    graph_id=webhook_trigger_node.graph_id,
                    variables={"trigger_payload": payload},
                    trigger=TriggerSpec.webhook(webhook_trigger_node, path, config_id),
                    allow_persistent_override=True,
                )
            except RunAdmissionRefusedError as error:
                log_trigger_refusal_once(
                    trigger="webhook",
                    node_id=webhook_trigger_node.pk,
                    graph_id=webhook_trigger_node.graph_id,
                    error=error,
                )
            except Exception:
                logger.exception(
                    "Webhook trigger node {} could not start graph {}",
                    webhook_trigger_node.pk,
                    webhook_trigger_node.graph_id,
                )

    def register_webhooks(self) -> bool:
        """Publish the full config set of every live, online trigger to the webhook service.

        The webhook service serves exactly this set: a trigger left out (binned, offline,
        or one whose secret cannot be read) has its routes answer 404.

        Returns:
            Whether any webhook service instance received the message.
        """
        direct_configs = []
        for trigger in WebhookTrigger.enabled_objects.select_related("auth", "auth__secret"):
            try:
                direct_configs.append(
                    self.converter_service.convert_webhook_trigger_to_pydantic(trigger)
                )
            except SecretResolutionError as e:
                logger.error("Error converting webhook trigger {}: {}", trigger.pk, e)

        data = WebhookConfigData(direct_configs=direct_configs)

        redis_client = self.redis_service.redis_client
        delivered_n = redis_client.publish(
            channel=settings.REDIS_TUNNEL_CONFIG_CHANNEL, message=data.model_dump_json()
        )
        return delivered_n > 0

    def invalidate_realtime_channels_after_commit(self, webhook_trigger: WebhookTrigger) -> None:
        """Have the realtime service drop its cached config of every channel on the trigger.

        For a trigger switched Online or Offline: the realtime service refuses a call when
        the channel's trigger is Offline, reading the switch from the channel lookup it
        caches for 60 seconds. Published once the transaction is saved, one message per
        channel (binned and disabled ones included: dropping an entry is harmless). A
        failed publish is logged, not raised, as the switch is committed by then; that
        channel's cached config then expires on its own.
        """
        channel_tokens = RealtimeChannel.all_objects.filter(
            twilio__webhook_trigger_id=webhook_trigger.pk
        ).values_list("token", flat=True)
        for token in channel_tokens:
            transaction.on_commit(
                partial(self.redis_service.publish_channel_invalidation, token), robust=True
            )

    def get_public_base_url(self, webhook_trigger: WebhookTrigger) -> str | None:
        """Return the address senders reach the trigger on, or None while it is binned.

        The one place that decides whether a trigger has an address to show: the API's
        `live_url`, Twilio's configure-webhook and Telegram's expected callback URL all
        read it here. A binned trigger has none; an offline trigger keeps its address,
        only its routes stop answering. The caller appends the route (/webhooks/...,
        /voice/...).
        """
        # A forward FK reads binned rows too.
        if not webhook_trigger.active:
            return None
        return webhook_trigger.get_webhook_url()

    def set_trigger_auth_secret(
        self,
        trigger: WebhookTrigger,
        secret: Secret | None,
        kind: str = WebhookTriggerAuthKind.WEBHOOK,
    ) -> WebhookTriggerAuth:
        """Create/update this trigger's user-settable auth strategy --
        `kind=webhook` (`EPICSTAFF_API_KEY`), `kind=telegram`
        (`X-Telegram-Bot-Api-Secret-Token`), or `kind=twilio`.
        """
        if kind not in USER_SETTABLE_AUTH_KINDS:
            raise ValueError(f"kind='{kind}' auth is not user-settable via this endpoint.")

        needs_public_https = {
            WebhookTriggerAuthKind.TELEGRAM: TELEGRAM_NEEDS_PUBLIC_HTTPS,
            WebhookTriggerAuthKind.TWILIO: TWILIO_NEEDS_PUBLIC_HTTPS,
        }
        if kind in needs_public_https and not trigger_has_public_https_url(trigger):
            raise ValueError(needs_public_https[kind])

        # all_objects: a trigger node in the recycle bin still holds its trigger.
        if (
            kind == WebhookTriggerAuthKind.WEBHOOK
            and trigger.telegram_trigger_nodes(manager="all_objects").exists()
        ):
            raise ValueError(
                "This trigger is attached to a Telegram trigger node and "
                "cannot use kind='webhook' auth; use kind='telegram' instead."
            )
        if (
            kind == WebhookTriggerAuthKind.TELEGRAM
            and trigger.webhook_trigger_nodes(manager="all_objects").exists()
        ):
            raise ValueError(
                "This trigger is attached to a webhook trigger node and "
                "cannot use kind='telegram' auth; use kind='webhook' instead."
            )
        if kind == WebhookTriggerAuthKind.TWILIO and (
            trigger.webhook_trigger_nodes(manager="all_objects").exists()
            or trigger.telegram_trigger_nodes(manager="all_objects").exists()
        ):
            raise ValueError(
                "This trigger already has a webhook or Telegram trigger node "
                "attached and cannot be reserved for kind='twilio' auth."
            )
        if kind == WebhookTriggerAuthKind.TWILIO and secret is not None:
            raise ValueError(
                "kind='twilio' is a bare reservation and does not accept a "
                "secret directly; it is filled in once a TwilioChannel "
                "claims this trigger."
            )

        existing = getattr(trigger, "auth", None)
        if existing is not None and existing.kind != kind:
            raise ValueError(
                "This webhook trigger's auth is already configured for "
                f"kind='{existing.kind}' and cannot be overwritten with a "
                f"kind='{kind}' secret."
            )

        if secret is not None:
            plaintext = secret_resolver.resolve(
                secret_id=secret.pk,
                org_id=trigger.org_id,
                context="Plaintext secret for webhook trigger auth",
            )
            if len(plaintext) < AUTH_SECRET_MIN_LENGTH:
                raise ValueError(
                    f"The provided secret must be at least {AUTH_SECRET_MIN_LENGTH} characters long."
                )

            if kind == WebhookTriggerAuthKind.TELEGRAM:
                validate_telegram_secret_token(plaintext)

        auth, _ = WebhookTriggerAuth.objects.update_or_create(
            trigger=trigger,
            defaults={
                "kind": kind,
                "secret": secret,
            },
        )
        trigger._state.fields_cache.pop("auth", None)
        return auth

    def stop_legacy_url(self, trigger: WebhookTrigger) -> bool:
        """End the trigger's old one-segment URL /webhooks/<path> for good.

        Clears `legacy_path_route` and, once the transaction commits, sends the webhook
        service the configs, after which the old URL answers 404. Nothing sets the flag
        again. The update is conditional, so of two concurrent calls only one stops it.

        Returns:
            Whether the old URL was still served; False makes the call a no-op.
        """
        stopped = (
            WebhookTrigger.objects.filter(pk=trigger.pk, legacy_path_route=True).update(
                legacy_path_route=False
            )
            > 0
        )
        trigger.legacy_path_route = False
        if stopped:
            self.register_webhooks_after_commit(f"WebhookTrigger ID: {trigger.pk} old URL stopped")
        return stopped

    def register_webhooks_after_commit(self, change: str) -> None:
        """Send the webhook service the current triggers once the transaction is saved.

        Called by the signals of every row the webhook service's registry is built from,
        and for a change written with a queryset update, which sends no signal. A failure
        is logged, not raised: by then the change is committed and its request has
        succeeded.

        Args:
            change: What changed, for the log (e.g. "WebhookTrigger ID: 7").
        """

        def register() -> None:
            logger.info("Triggered webhook re-registration for {}", change)
            try:
                if self.register_webhooks():
                    logger.info("Successfully registered webhooks")
                else:
                    logger.error("Register signal was sent but not delivered")
            except Exception:
                logger.exception("Error registering webhooks for {}", change)

        transaction.on_commit(register)

    @transaction.atomic
    def create_trigger(
        self,
        *,
        org_id: int,
        created_by: "User | None",
        path: str,
        source_mode: str,
        allowed_source_cidrs: list[str],
        is_enabled: bool,
        auth: tuple[str, Secret | None] | None,
    ) -> SavedWebhookTrigger:
        """Create a trigger with its auth.

        All or nothing: a refused auth rolls the trigger back. The trigger's own signal
        publishes the config set once the transaction is saved.

        Args:
            auth: The `(kind, secret)` to set, or None to set no auth.

        Raises:
            WebhookTriggerAuthRefusedError: `auth` cannot be set on this trigger.
        """
        trigger = WebhookTrigger.objects.create(
            path=path,
            source_mode=source_mode,
            allowed_source_cidrs=allowed_source_cidrs,
            is_enabled=is_enabled,
            org_id=org_id,
            created_by=created_by,
        )
        _, telegram_registration_warning = self._apply_requested_auth(trigger, auth)
        return SavedWebhookTrigger(trigger, telegram_registration_warning)

    def update_trigger(
        self,
        trigger: WebhookTrigger,
        *,
        path: str,
        source_mode: str,
        allowed_source_cidrs: list[str],
        is_enabled: bool,
        auth: tuple[str, Secret | None] | None,
    ) -> SavedWebhookTrigger:
        """Save the trigger's new settings and bring everything that depends on them in line.

        Every setting is the value the trigger has after the edit; pass the current one
        to leave it unchanged. In order: the save publishes the config set (the trigger's
        own post_save signal); switched either way, the realtime service drops its cached
        channels on the trigger; the requested auth is set; and the attached Telegram
        nodes are registered again on going Online or on a new path, unless setting a
        Telegram secret already did. Each publish waits for the commit.

        Not atomic, like the request it serves: the Telegram calls must come after the
        webhook service has the new config set, so everything before a refused auth
        stays saved and published.

        Args:
            auth: The `(kind, secret)` to set, or None to leave the auth as it is.

        Raises:
            WebhookTriggerAuthRefusedError: `auth` cannot be set on this trigger.
        """
        path_changed = path != trigger.path
        is_enabled_changed = is_enabled != trigger.is_enabled

        trigger.path = path
        if path_changed:
            # The old one-segment URL named the old path; the new path never had one.
            trigger.legacy_path_route = False
        trigger.source_mode = source_mode
        trigger.allowed_source_cidrs = allowed_source_cidrs
        trigger.is_enabled = is_enabled
        trigger.save()

        if is_enabled_changed:
            # Calls to a Twilio channel on the trigger stop or resume with the switch.
            self.invalidate_realtime_channels_after_commit(trigger)

        telegram_nodes_reregistered, telegram_registration_warning = self._apply_requested_auth(
            trigger, auth
        )

        went_online = is_enabled_changed and is_enabled
        if went_online and not telegram_nodes_reregistered:
            # Registration is skipped while offline, so a secret, path or node saved then
            # has not reached Telegram yet. Runs after the save above has published the
            # config set: the update is not atomic, so on_commit has already sent it.
            telegram_registration_warning = self._reregister_telegram_nodes(
                trigger, saved_change="Switching it Online"
            )
        elif path_changed and not telegram_nodes_reregistered:
            # Telegram keeps calling the old path, which the webhook service no longer serves.
            telegram_registration_warning = self._reregister_telegram_nodes(
                trigger, saved_change="The new path"
            )

        return SavedWebhookTrigger(trigger, telegram_registration_warning)

    def _apply_requested_auth(
        self, trigger: WebhookTrigger, auth: tuple[str, Secret | None] | None
    ) -> tuple[bool, str | None]:
        """Set the requested auth; a Telegram one is registered with the attached nodes at once.

        A secret change must reach Telegram's `setWebhook` at once, not on the next
        unrelated node save.

        Returns:
            Whether the attached Telegram nodes were re-registered, and the warning naming
            the ones that failed.
        """
        if auth is None:
            return False, None
        kind, secret = auth
        try:
            self.set_trigger_auth_secret(trigger, secret=secret, kind=kind)
        except ValueError as error:
            raise WebhookTriggerAuthRefusedError(str(error)) from error

        if kind != WebhookTriggerAuthKind.TELEGRAM:
            return False, None
        return True, self._reregister_telegram_nodes(trigger, saved_change="The secret")

    @staticmethod
    def _reregister_telegram_nodes(trigger: WebhookTrigger, saved_change: str) -> str | None:
        # Imported here: telegram_trigger_service imports this module at load time.
        from tables.services.telegram_trigger_service import TelegramTriggerService

        return TelegramTriggerService().reregister_trigger_nodes(trigger, saved_change=saved_change)
