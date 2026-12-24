from __future__ import annotations  # the `list` method shadows the builtin in annotations

import secrets
import unicodedata
from collections.abc import Callable
from uuid import UUID

from common.utils import new_id, utcnow
from domain.allowed_senders import allowed_senders_to_store
from domain.enums import (
    BindingStyle,
    BotSourceMode,
    IdentityMode,
    OnBudgetExhausted,
    OnResponseTimeout,
)
from domain.errors import (
    AliasReservedError,
    BotNameTakenError,
    ContractFailedError,
    DeskNameUnusableAsBotNameError,
    FlowNotFoundError,
    NotFoundError,
    NullFieldsError,
    TelegramConnectedError,
    UnknownFlowError,
    UpstreamUnavailableError,
)
from domain.models import Binding
from domain.public_name import (
    PUBLIC_NAME_MAX_LENGTH,
    normalize_public_name,
    public_name_key,
    same_public_name,
)
from loguru import logger
from src.shared.models import UserAction

from application.delivery_url import check_delivery_url
from application.orchestrators.budgets import BindingLimits
from application.orchestrators.telegram import TelegramConnector
from application.ports import (
    AbstractCipher,
    AbstractFlowRunner,
    AbstractHostResolver,
    AbstractUnitOfWork,
    AbstractUserActionRecorder,
    CallerCredentials,
    DeskAction,
    GraphContract,
)

DEFAULT_OPERATOR_DISPLAY_NAME = "Support"
# The request carries these as plain strings; the binding holds the enum members.
_ENUM_FIELDS = {
    "identity_mode": IdentityMode,
    "on_budget_exhausted": OnBudgetExhausted,
    "style": BindingStyle,
    "on_response_timeout": OnResponseTimeout,
    "bot_source_mode": BotSourceMode,
}
# What a bot key starts with, so a leaked one is recognizable in a secret scan.
BOT_KEY_PREFIX = "cbk_"
MESSAGES_ENDPOINT = "{base}/chat/server/v1/bindings/{binding_id}/messages"

# The widget (EpicChat) is served from its CDN, not by EpicStaff: `widget_url` is CHAT_WIDGET_URL.
SNIPPET = '<script src="{widget_url}"{integrity} data-public-key="{public_key}" data-chat-url="{base}/chat/" async></script>'
# Filled from CHAT_WIDGET_INTEGRITY, which settings accept as SRI hashes only. The CDN script is
# cross-origin: without crossorigin the browser cannot check its integrity and refuses to run it.
INTEGRITY_ATTRIBUTES = ' integrity="{integrity}" crossorigin="anonymous"'


CONTRACT_START_VARIABLES = ("chat_history", "user_message")
CONTRACT_END_OUTPUTS = ("reply",)


def contract_missing(contract: GraphContract) -> dict:
    """What this flow lacks to serve chat, by name; no flag set and empty lists mean it can.

    A missing node sets its flag and leaves its list empty. Lists follow the contract's order.
    """
    start, end = contract.start_variables, contract.output_map
    return {
        "missing_start_node": start is None,
        "missing_end_node": end is None,
        "start_variables": [
            name for name in CONTRACT_START_VARIABLES if start is not None and name not in start
        ],
        "end_outputs": [
            name for name in CONTRACT_END_OUTPUTS if end is not None and name not in end
        ],
    }


def contract_errors(missing: dict) -> list[str]:
    """The `contract_missing` result as sentences for the operator; empty means the flow can serve chat."""
    errors = []
    if missing["missing_start_node"]:
        errors.append("The flow has no start node.")
    errors += [
        f"Start node variables must declare `{name}`." for name in missing["start_variables"]
    ]
    if missing["missing_end_node"]:
        errors.append("The flow has no end node.")
    errors += [f"End node output map must contain `{name}`." for name in missing["end_outputs"]]
    return errors


def bot_name_from(desk_name: str) -> str | None:
    """The bot's name when none is given: the desk name, cut to a public name's length.

    Raises:
        DeskNameUnusableAsBotNameError: The desk name has a character a name shown to visitors
            cannot have.
    """
    try:
        return normalize_public_name(
            unicodedata.normalize("NFC", desk_name)[:PUBLIC_NAME_MAX_LENGTH]
        )
    except ValueError as error:
        # The reason is one of public_name's own fixed sentences, never input or library text.
        raise DeskNameUnusableAsBotNameError(str(error)) from error


def new_public_key() -> str:
    return secrets.token_urlsafe(24)


def new_identity_secret() -> str:
    return secrets.token_urlsafe(32)


def new_bot_key() -> str:
    return BOT_KEY_PREFIX + secrets.token_urlsafe(32)


class BindingOrchestrator:
    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        flows: AbstractFlowRunner,
        user_actions: AbstractUserActionRecorder,
        public_base_url: str,
        widget_url: str,
        widget_integrity: str | None,
        limits: BindingLimits,
        cipher: AbstractCipher,
        host_resolver: AbstractHostResolver,
        allow_private_delivery_urls: bool,
        telegram: TelegramConnector,
    ):
        self._uow = uow_factory
        self._telegram = telegram
        self._flows = flows
        self._user_actions = user_actions
        self._limits = limits
        self._cipher = cipher
        self._host_resolver = host_resolver
        self._allow_private_delivery_urls = allow_private_delivery_urls
        self._base_url = public_base_url.rstrip("/")
        self._widget_url = widget_url
        self._integrity_attributes = (
            INTEGRITY_ATTRIBUTES.format(integrity=widget_integrity) if widget_integrity else ""
        )

    def limits(self) -> BindingLimits:
        """The deployment's budget and duration defaults and caps; the same for every organization."""
        return self._limits

    def messages_endpoint(self, binding_id: UUID) -> str:
        """Where the desk's bot posts its users' messages."""
        return MESSAGES_ENDPOINT.format(base=self._base_url, binding_id=binding_id)

    def telegram_webhook_url(self, binding_id: UUID) -> str:
        """Where Telegram posts the updates of the desk's bot, once one is connected."""
        return self._telegram.webhook_url(binding_id)

    async def _check_delivery_url(self, url: str) -> None:
        """Refuse a delivery URL the service must not push to; empty (no pushes) passes."""
        if url:
            await check_delivery_url(
                url,
                resolver=self._host_resolver,
                allow_private=self._allow_private_delivery_urls,
            )

    async def list(self, org_id: int) -> list[Binding]:
        async with self._uow() as uow:
            return await uow.bindings.list(org_id)

    async def get(self, binding_id: UUID, org_id: int) -> Binding:
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id)
        if binding is None:
            raise NotFoundError()
        return binding

    async def _record(
        self,
        action: UserAction,
        org_id: int,
        user_id: int,
        binding_id: UUID,
        name: str,
        previous_name: str | None = None,
    ) -> None:
        """Record a committed desk change in EpicStaff's audit trail, as done by `user_id`.

        Best effort: the change stands either way, so a record EpicStaff did not take is logged,
        never raised. Awaited, so an unreachable EpicStaff delays the answer by at most
        CHAT_DJANGO_TIMEOUT.
        """
        desk_action = DeskAction(
            action=action,
            org_id=org_id,
            actor_user_id=user_id,
            desk_id=binding_id,
            desk_name=name,
            previous_name=previous_name,
        )
        try:
            await self._user_actions.record_desk_action(desk_action)
        except UpstreamUnavailableError as error:
            logger.warning("Could not record {} of desk {}: {}", action, binding_id, error)

    async def _check(self, caller: CallerCredentials, graph_id: int) -> dict:
        # By design, the flow is read as the caller and needs only flows:read, not flows:use.
        # Binding a flow to a desk is a publishing decision that chats:create owns: the desk
        # owner picks which flow the desk answers with. Visitors are anonymous, so desk runs
        # carry no user's permissions and always start with the system key (`start_run`).
        # flows:use governs a member who starts a run, not a desk that answers its visitors.
        # Trigger nodes differ: they start runs with no desk owner, so they need flows:use.
        # A custom role with chats:create and flows:read is the designed set, not an
        # escalation. Do not report it as a defect: a change here is a product decision.
        try:
            contract = await self._flows.graph_contract(caller, graph_id)
        except FlowNotFoundError as error:
            raise UnknownFlowError() from error
        return contract_missing(contract)

    async def _check_stored(
        self, caller: CallerCredentials, graph_id: int
    ) -> tuple[list[str], dict | None, str | None]:
        """(contract_errors, contract_missing, broken_reason) for a graph the binding already
        points at: a deleted flow is recorded on the binding instead of refusing the call, and has
        no contract to report."""
        try:
            missing = await self._check(caller, graph_id)
        except UnknownFlowError as error:
            return [], None, error.message
        return contract_errors(missing), missing, None

    async def check_contract(
        self, caller: CallerCredentials, graph_id: int
    ) -> tuple[list[str], dict]:
        """What stops `graph_id` from serving chat, read as `caller`, as (`contract_errors`,
        `contract_missing`); nothing in either means it can.

        Raises:
            UnknownFlowError: The graph is not in the caller's org (or does not exist).
            FlowForbiddenError: The caller lacks flows:read.
        """
        missing = await self._check(caller, graph_id)
        return contract_errors(missing), missing

    async def create(self, caller: CallerCredentials, values: dict) -> Binding:
        """`values` are the request fields; the graph is read as `caller`, in the caller's org.

        An omitted (None) budget, inactivity duration, style, response action or hand-back
        notice takes its default from `BindingLimits`. The binding is created active when the
        flow passes the contract, and paused with its errors stored when it does not.

        The desk starts without a bot key (`create_bot_key` makes one).

        Raises:
            BudgetAboveCapError: A budget is above the configured cap.
            DurationAboveCapError: An inactivity duration is above the configured cap.
            InvalidFieldError: The delivery URL or the allowed senders are refused.
            UnknownFlowError: The graph is not in this org (or does not exist).
            FlowForbiddenError: The caller lacks flows:read.
            DeskNameUnusableAsBotNameError: No bot name is given and the desk name can't be shown
                to visitors.
        """
        values = self._limits.with_defaults(values)
        self._limits.check(values)
        source_mode = BotSourceMode(values["bot_source_mode"])
        allowed_sources = allowed_senders_to_store(
            source_mode, values["bot_allowed_source_cidrs"], []
        )
        await self._check_delivery_url(values["delivery_url"])
        org_id = caller.org_id
        errors = contract_errors(await self._check(caller, values["graph_id"]))
        now = utcnow()
        signed = values["identity_mode"] == IdentityMode.SIGNED
        binding = Binding(
            id=new_id(),
            org_id=org_id,
            graph_id=values["graph_id"],
            name=values["name"],
            bot_display_name=values.get("bot_display_name") or bot_name_from(values["name"]),
            operator_display_name=values.get("operator_display_name")
            or DEFAULT_OPERATOR_DISPLAY_NAME,
            public_key=new_public_key(),
            allowed_origins=values["allowed_origins"],
            identity_mode=IdentityMode(values["identity_mode"]),
            identity_secret=new_identity_secret() if signed else None,
            is_active=True,
            history_window=values["history_window"],
            max_message_length=values["max_message_length"],
            max_turns=values["max_turns"],
            token_budget_per_conversation=values["token_budget_per_conversation"],
            daily_token_budget=values["daily_token_budget"],
            messages_per_minute=values["messages_per_minute"],
            on_budget_exhausted=OnBudgetExhausted(values["on_budget_exhausted"]),
            budget_exhausted_message=values["budget_exhausted_message"],
            handoff_enabled=values["handoff_enabled"],
            broken_reason=None,
            contract_errors=[],
            created_at=now,
            updated_at=now,
            style=BindingStyle(values["style"]),
            response_time_seconds=values["response_time_seconds"],
            on_response_timeout=OnResponseTimeout(values["on_response_timeout"]),
            handback_message=values["handback_message"],
            close_after_seconds=values["close_after_seconds"],
            bot_key_encrypted=None,
            delivery_url=values["delivery_url"],
            bot_source_mode=source_mode,
            bot_allowed_source_cidrs=allowed_sources,
            delivery_failing_since=None,
            delivery_last_error="",
            # A desk starts without Telegram; its owner connects a bot later.
            telegram_token_encrypted=None,
            telegram_secret_hash=None,
            telegram_bot_id=None,
            telegram_bot_username="",
            telegram_connected_at=None,
            telegram_pending_secret_hash=None,
            telegram_pending_secret_encrypted=None,
        )
        binding.record_contract(errors, None)
        async with self._uow() as uow:
            await uow.bindings.add(binding)
            await uow.commit()
        await self._record(UserAction.CREATED, org_id, caller.user_id, binding.id, binding.name)
        return binding

    async def update(
        self, binding_id: UUID, caller: CallerCredentials, changes: dict
    ) -> tuple[Binding, bool]:
        """Apply the given fields. Returns (binding, secret_rotated): the secret is shown only when it was just made.

        Every save re-checks the binding's flow (the new one when `graph_id` changes), read as
        `caller`. A failing contract is saved and pauses the binding; a passing one clears the
        stored errors but never resumes. A stored flow that was deleted is marked broken and
        paused. Changing `identity_mode` revokes every visitor token of the binding. A changed
        delivery URL is checked (`check_delivery_url`); clearing it drops the desk's pending
        pushes and clears its push status, unless the desk pushes to Telegram, which does not
        use the URL. The allowed senders are stored normalized (`allowed_senders_to_store`). Recorded
        as `renamed` when the name changed, as `updated` when another field did, and not at all
        when no value differs.

        Raises:
            NullFieldsError: A field is set to null; nothing is stored.
            BudgetAboveCapError: A budget is above the configured cap.
            DurationAboveCapError: An inactivity duration is above the configured cap.
            InvalidFieldError: The delivery URL or the allowed senders are refused; nothing is
                stored.
            UnknownFlowError: `graph_id` changes to a graph not in this org; nothing is stored.
            FlowForbiddenError: The caller lacks flows:read; nothing is stored.
            BotNameTakenError: `bot_display_name` is an operator's alias on this desk, in any
                case; nothing is stored.
        """
        org_id = caller.org_id
        nulled = sorted(name for name, value in changes.items() if value is None)
        if nulled:
            raise NullFieldsError(nulled)
        self._limits.check(changes)
        current = await self.get(binding_id, org_id)
        # Only a new URL is looked up: the stored one passed when it was saved.
        if changes.get("delivery_url", current.delivery_url) != current.delivery_url:
            await self._check_delivery_url(changes["delivery_url"])
        checked_graph_id = changes.get("graph_id", current.graph_id)
        # Checked before the row lock: no Django call inside the transaction.
        if checked_graph_id != current.graph_id:
            errors, broken_reason = (
                contract_errors(await self._check(caller, checked_graph_id)),
                None,
            )
        else:
            errors, _, broken_reason = await self._check_stored(caller, checked_graph_id)
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            # Read under the row lock, which an alias claim's shared lock excludes: a claim that
            # committed first is seen here, and one still to come waits and then sees the new name.
            if "bot_display_name" in changes and await uow.operator_aliases.is_taken(
                binding.id, public_name_key(changes["bot_display_name"])
            ):
                raise BotNameTakenError()
            previous_name = binding.name
            secret_rotated = False
            if "identity_mode" in changes and changes["identity_mode"] != binding.identity_mode:
                # Tokens were issued under the old identity rules; every visitor starts over.
                await uow.visitor_tokens.delete_for_binding(binding.id)
                if changes["identity_mode"] == IdentityMode.SIGNED:
                    binding.identity_secret = new_identity_secret()
                    secret_rotated = True
            values = {
                name: _ENUM_FIELDS[name](value) if name in _ENUM_FIELDS else value
                for name, value in changes.items()
            }
            if {"bot_source_mode", "bot_allowed_source_cidrs"} & changes.keys():
                # Under the row lock: the mode and the list must describe one desk state.
                values["bot_allowed_source_cidrs"] = allowed_senders_to_store(
                    values.get("bot_source_mode", binding.bot_source_mode),
                    changes.get("bot_allowed_source_cidrs"),
                    binding.bot_allowed_source_cidrs,
                )
            if (
                binding.delivery_url
                and values.get("delivery_url") == ""
                and not binding.telegram_connected
            ):
                # No URL, no pushes: what was owed to the old one is dropped, and its failure
                # would read as the next URL's.
                await uow.deliveries.delete_for_binding(binding.id)
                binding.clear_delivery_status()
            changed = any(getattr(binding, name) != value for name, value in values.items())
            for name, value in values.items():
                setattr(binding, name, value)
            # shortcut: a concurrent save moved the row to another graph between the check and the
            # lock, so the check describes neither graph and the stored contract fields are kept; the
            # CHECK constraint still refuses an active row with errors. Re-check under the lock if this
            # ever matters.
            if binding.graph_id == checked_graph_id:
                binding.record_contract(errors, broken_reason)
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        if binding.name != previous_name:
            await self._record(
                UserAction.RENAMED, org_id, caller.user_id, binding.id, binding.name, previous_name
            )
        elif changed:
            await self._record(UserAction.UPDATED, org_id, caller.user_id, binding.id, binding.name)
        return binding, secret_rotated

    async def pause(self, binding_id: UUID, org_id: int, user_id: int) -> Binding:
        """Stop the widget answering; test conversations keep working. Pausing a paused binding is a
        no-op, and records nothing."""
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            was_active = binding.is_active
            binding.is_active = False
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        if was_active:
            await self._record(UserAction.PAUSED, org_id, user_id, binding.id, binding.name)
        return binding

    async def resume(self, binding_id: UUID, caller: CallerCredentials) -> Binding:
        """Re-check the flow as `caller` and activate when it passes.

        A failing check is stored on the binding (and committed) before the error is raised, so
        the operator sees the fresh errors; the binding stays paused.

        Raises:
            ContractFailedError: The flow cannot serve chat.
            UnknownFlowError: The flow was deleted; `broken_reason` is stored.
            FlowForbiddenError: The caller lacks flows:read; nothing is stored.
        """
        current = await self.get(binding_id, caller.org_id)
        errors, missing, broken_reason = await self._check_stored(caller, current.graph_id)
        failure = None
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=caller.org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            was_active = binding.is_active
            # shortcut: as in update, a graph changed since the check keeps its stored contract fields.
            checked = binding.graph_id == current.graph_id
            if checked:
                binding.record_contract(errors, broken_reason)
            if binding.broken_reason:
                failure = UnknownFlowError()
            elif binding.contract_errors:
                # shortcut: the stored errors of a graph changed since the check come without their
                # structured form (it is not stored), so `contract_missing` is None; store it if this matters.
                failure = ContractFailedError(binding.contract_errors, missing if checked else None)
            else:
                binding.resume()
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        if failure:
            raise failure
        if not was_active:
            await self._record(
                UserAction.RESUMED, caller.org_id, caller.user_id, binding.id, binding.name
            )
        return binding

    async def delete(self, binding_id: UUID, org_id: int, user_id: int) -> None:
        """Delete the desk with its conversations.

        A desk connected to Telegram has its bot's webhook removed before the delete commits,
        when it still points at the desk (best effort, `TelegramConnector.release_webhook`).
        Runs under the desk's Telegram lock, so the token read is the one whose webhook is set.
        The bot's lock is not taken: until the delete commits the desk still holds the bot in
        the database, so no other desk's connect gets past its bot check and sets a webhook
        the removal would take away.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramChangeInProgressError: A Telegram connect or disconnect of the desk, or
                another delete of it, is running; nothing is deleted.
        """
        async with self._uow() as uow:
            binding = await self._telegram.lock_desk(uow, binding_id, org_id)
            if binding.telegram_connected:
                await self._telegram.release_webhook(binding.telegram_token_encrypted, binding.id)
            # Read again under the row lock: a rename since is what the record names.
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            await uow.bindings.delete(binding_id, org_id)
            await uow.commit()
        await self._record(UserAction.DELETED, org_id, user_id, binding_id, binding.name)

    async def rotate_key(self, binding_id: UUID, org_id: int, user_id: int) -> Binding:
        """New public key; every visitor token of the binding is revoked with the old key.

        Streams already open, and stream tickets issued in the last CHAT_TICKET_TTL, keep working
        until CHAT_STREAM_MAX_LIFETIME; a reconnect is then refused.
        """
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            binding.public_key = new_public_key()
            # A rotation is how an operator cuts off a leaked key, so its visitor tokens go too.
            await uow.visitor_tokens.delete_for_binding(binding.id)
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        await self._record(UserAction.KEY_ROTATED, org_id, user_id, binding.id, binding.name)
        return binding

    async def create_bot_key(self, binding_id: UUID, org_id: int, user_id: int) -> str:
        """Give the desk a new bot key, replacing any it had, and return it.

        The only time the key is seen: only its encryption is stored. The old key stops working
        at once; pushes still pending are signed with the new one when they go. Recorded as
        `updated`, never with the key.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramConnectedError: The desk is connected to Telegram: a desk uses the bot API
                or Telegram, not both.
        """
        bot_key = new_bot_key()
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            if binding.telegram_connected:
                raise TelegramConnectedError()
            binding.bot_key_encrypted = self._cipher.encrypt(bot_key)
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        await self._record(UserAction.UPDATED, org_id, user_id, binding.id, binding.name)
        return bot_key

    async def remove_bot_key(self, binding_id: UUID, org_id: int, user_id: int) -> None:
        """Turn the desk's bot API off: its bot's calls are refused, its pending pushes dropped
        and its push status cleared.

        Removing a key the desk does not have changes nothing and records nothing; otherwise
        recorded as `updated`.

        Raises:
            NotFoundError: No such desk in `org_id`.
        """
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            if not binding.bot_api_enabled:
                return
            binding.bot_key_encrypted = None
            await uow.deliveries.delete_for_binding(binding.id)
            binding.clear_delivery_status()
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        await self._record(UserAction.UPDATED, org_id, user_id, binding.id, binding.name)

    async def my_aliases(self, org_id: int, user_id: int) -> list[tuple[UUID, str]]:
        """The caller's names on the org's desks, as `(desk id, alias)`."""
        async with self._uow() as uow:
            return await uow.operator_aliases.mine(org_id, user_id)

    async def set_my_alias(
        self, binding_id: UUID, org_id: int, user_id: int, alias: str | None
    ) -> tuple[str | None, str]:
        """Set or clear the caller's name on a desk, which visitors see on their later replies.

        Messages already sent keep the name they were sent with.

        Args:
            alias: Normalized by `normalize_public_name`; None clears it, and visitors see the
                desk's operator name again.

        Returns:
            The alias, and the name visitors now see on the caller's replies there.

        Raises:
            NotFoundError: No such desk in `org_id`.
            AliasReservedError: The desk's bot name, in any case: visitors could not tell the
                operator from the bot.
            AliasTakenError: Another operator's alias on the desk, in any case.
        """
        async with self._uow() as uow:
            # Shared lock, as a create takes, held to commit: a bot rename (FOR UPDATE) waits and
            # then sees this alias, and a rename that locked first makes this read wait and return
            # the new bot name. A desk delete waits rather than deadlocks.
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_share=True)
            if binding is None:
                raise NotFoundError()
            previous_alias = await uow.operator_aliases.get(binding.id, user_id)
            if alias is None:
                await uow.operator_aliases.clear(binding.id, user_id)
            elif same_public_name(alias, binding.bot_display_name):
                raise AliasReservedError()
            else:
                await uow.operator_aliases.set(binding.id, user_id, alias, utcnow())
            await uow.commit()
        # A change of case is a change: visitors see the new spelling.
        if alias != previous_alias:
            await self._record(UserAction.UPDATED, org_id, user_id, binding.id, binding.name)
        return alias, binding.operator_visible_name(alias)

    async def snippet(self, binding_id: UUID, org_id: int) -> dict:
        binding = await self.get(binding_id, org_id)
        return {
            "public_key": binding.public_key,
            "chat_base_url": f"{self._base_url}/chat/",
            "snippet": SNIPPET.format(
                widget_url=self._widget_url,
                integrity=self._integrity_attributes,
                base=self._base_url,
                public_key=binding.public_key,
            ),
        }
