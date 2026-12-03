"""One `check_<entity>_write(actor, instance, data)` per entity whose writes can need Use on secrets.

`instance` is the persisted row, or None on create. `data` is the serializer's
validated data, keyed by model attribute names; a key absent from it is unchanged,
so the persisted value stands in for it. Use is asked per secret (`SecretUseService`):
each check raises EntityPermissionDeniedError when the write uses a secret `actor` may
view and lacks Use on, and SecretUseDeniedError when it uses one `actor` may not view,
or when `actor` is a pinned-org principal and the row would reference a secret it may
not reference. Each check is one write (`SecretUseService.one_write`): it looks at every
field before it refuses for lacking Use, so that refusal names the secrets of all the
fields and never comes before the answer for a secret `actor` may not view.

The LLM and embedding config and model checks lock the model rows they read
(`select_for_update`), so they must run inside the transaction that saves the write.
"""

from collections.abc import Callable
from functools import wraps

from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from ai_models.repository import CatalogRepository
from django.db import models
from src.shared.litellm_model_names import litellm_call_model, litellm_routed_provider
from tables.models.base_models import without_internal_rows
from tables.models.secret_models import Secret
from tables.services.secrets.exceptions import ModelEndpointNotSettableError
from tables.services.secrets.linked_ids import linked_ids
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from tables.services.secrets.secret_use_service import (
    SecretActor,
    principal_of,
    secret_use_service,
)

SecretUseCheck = Callable[[SecretActor | None, object, dict], None]


def _one_write(check):
    """Make a `check_<entity>_write` one write of its actor; see `SecretUseService.one_write`."""

    @wraps(check)
    def check_as_one_write(actor: SecretActor | None, *args, **kwargs):
        with secret_use_service.one_write(actor):
            return check(actor, *args, **kwargs)

    return check_as_one_write


@_one_write
def check_llm_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an LLMConfig write: its secrets and the connection fields and model that decide where they go.

    See `_check_model_config_write`.
    """
    _check_model_config_write(
        actor, instance, data, model_class=LLMModel, provider_field="llm_provider"
    )


@_one_write
def check_embedding_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an EmbeddingConfig write: its secrets and the connection fields and model that decide where they go.

    See `_check_model_config_write`.
    """
    _check_model_config_write(
        actor, instance, data, model_class=EmbeddingModel, provider_field="embedding_provider"
    )


@_one_write
def check_llm_model_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of an LLMModel's name or provider that moves where its configs send requests.

    See `_check_model_destination`.
    """
    _check_model_destination(
        actor,
        instance,
        data,
        model_class=LLMModel,
        provider_field="llm_provider",
        config_class=LLMConfig,
    )


@_one_write
def check_embedding_model_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of an EmbeddingModel's name or provider that moves where its configs send requests.

    See `_check_model_destination`.
    """
    _check_model_destination(
        actor,
        instance,
        data,
        model_class=EmbeddingModel,
        provider_field="embedding_provider",
        config_class=EmbeddingConfig,
    )


@_one_write
def check_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a RealtimeConfig's API-key secret."""
    _check_secret_reference(actor, instance, data, attribute="api_key_secret")


@_one_write
def check_realtime_transcription_config_write(
    actor: SecretActor | None, instance, data: dict
) -> None:
    """Gate a change of a RealtimeTranscriptionConfig's API-key secret."""
    _check_secret_reference(actor, instance, data, attribute="api_key_secret")


#: The secret fields of an OpenAIRealtimeConfig. Both keys are sent to the config's one
#: `base_url`, so a key moved from one field to the other reaches nothing new.
_OPENAI_REALTIME_SECRET_ATTRIBUTES = ("api_key_secret", "transcription_api_key_secret")


@_one_write
def check_openai_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an OpenAIRealtimeConfig write: its two API-key secrets and its `base_url`.

    The realtime service sends the realtime key and the transcription key to the
    config's `base_url` alike, so either one makes the `base_url` a destination
    of a secret.
    """
    for attribute in _OPENAI_REALTIME_SECRET_ATTRIBUTES:
        _check_secret_reference(
            actor,
            instance,
            data,
            attribute=attribute,
            same_destination_attributes=_OPENAI_REALTIME_SECRET_ATTRIBUTES,
        )
    current_base_url = _persisted_value(instance, "base_url")
    secret_use_service.check_destination(
        actor,
        field_path=("base_url",),
        secret_ids=_referenced_secret_ids_after_write(
            instance, data, *_OPENAI_REALTIME_SECRET_ATTRIBUTES
        ),
        current=current_base_url,
        incoming=data.get("base_url", current_base_url),
    )


@_one_write
def check_elevenlabs_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of an ElevenLabsRealtimeConfig's API-key secret.

    The config has no destination field: the realtime service always calls ElevenLabs.
    """
    _check_secret_reference(actor, instance, data, attribute="api_key_secret")


@_one_write
def check_gemini_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a GeminiRealtimeConfig's API-key secret.

    The config has no destination field: the realtime service always calls Gemini.
    """
    _check_secret_reference(actor, instance, data, attribute="api_key_secret")


@_one_write
def check_system_one_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a SystemOneConfig's API-key secret.

    The config has no destination field: the TypeSafe and OpenAI endpoints are constants.
    Choosing an LLM config is not a secret use, as for agents.
    """
    _check_secret_reference(actor, instance, data, attribute="api_key_secret")


@_one_write
def check_twilio_channel_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a TwilioChannel's auth-token secret.

    The channel has no destination field: the stored token verifies the signature of
    Twilio's inbound requests and is sent only to Twilio's API (webhook setup and the
    phone-number ownership check, also run when another channel claims its number or
    when it is restored), whose host is a constant.
    """
    _check_secret_reference(actor, instance, data, attribute="auth_token_secret")


@_one_write
def check_mcp_tool_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an McpTool write: its auth secret and its `transport`.

    The agent service opens the MCP client on `transport` and sends the auth
    secret with every request to it, so `transport` is the secret's destination.
    """
    _check_secret_reference(actor, instance, data, attribute="auth_secret")
    current_transport = _persisted_value(instance, "transport")
    secret_use_service.check_destination(
        actor,
        field_path=("transport",),
        secret_ids=_referenced_secret_ids_after_write(instance, data, "auth_secret"),
        current=current_transport,
        incoming=data.get("transport", current_transport),
    )


@_one_write
def check_webhook_trigger_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a WebhookTrigger write: its auth secret and its nested ngrok auth token.

    Both live on one-to-one rows of the trigger (`auth`, `ngrok`), which a trigger
    may not have yet; a missing row links to no secret. An omitted `ngrok_config`,
    or one sent as null, leaves the token as it is. Each field is compared with its
    own secret only: the token goes to the ngrok API and the auth secret to whoever
    calls the trigger, so a secret moved from one field to the other is used anew.
    """
    current_auth = _one_to_one_row(instance, "auth")
    current_auth_secret_id = current_auth.secret_id if current_auth is not None else None
    secret_use_service.check_references(
        actor,
        field_path=("auth_secret_id",),
        current=current_auth_secret_id,
        incoming=data.get("auth_secret_id", current_auth_secret_id),
    )

    ngrok_data = data.get("ngrok_config")
    if not ngrok_data:
        return
    current_ngrok = _one_to_one_row(instance, "ngrok")
    current_token_secret_id = (
        current_ngrok.auth_token_secret_id if current_ngrok is not None else None
    )
    secret_use_service.check_references(
        actor,
        field_path=("ngrok_config", "auth_token_secret_id"),
        current=current_token_secret_id,
        incoming=ngrok_data.get("auth_token_secret", current_token_secret_id),
    )


@_one_write
def check_telegram_trigger_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a TelegramTriggerNode's bot API-key secret.

    The node has no destination field: the bot key is only ever sent to the
    Telegram Bot API at its fixed host.
    """
    _check_secret_reference(actor, instance, data, attribute="telegram_bot_api_key_secret")


@_one_write
def check_python_code_write(
    actor: SecretActor | None, parent, parent_data: dict, *, attribute: str
) -> None:
    """Gate a write of the PythonCode a parent nests at `attribute`: its declared secrets and its code.

    Declaring another secret needs Use on it (reported under `attribute` +
    `secret_ids`). Changing the code, entrypoint, venv or global kwargs of code that
    declares secrets after the write needs Use on each of them (reported under that
    field): the secrets are handed to the code at run time. Values are compared, so the
    bulk save's resend of unchanged code is free. Binned secrets count as declared. A
    pinned-org principal is also checked against the secrets it may reference.

    Args:
        parent: The persisted row nesting the PythonCode, or None when the write creates it.
        parent_data: The parent's validated data. An absent or None `attribute` leaves
            the PythonCode alone or detaches it; data without `secrets` keeps the declaration.
        attribute: The parent's attribute holding the PythonCode, e.g. `"python_code"`.
    """
    _check_python_code_write(actor, parent, parent_data, attribute=attribute)


def _check_python_code_write(
    actor: SecretActor | None,
    parent,
    parent_data: dict,
    *,
    attribute: str,
) -> frozenset | None:
    """Run `check_python_code_write`; return the secrets declared after the write if it had to read them, else None.

    The return value lets a caller that gates more fields of the same parent
    (`check_python_code_tool_write`) reuse the read instead of repeating it.

    The declaration is compared with this code's own only. Another code of the same
    parent (a decision table's pre and post code) is another program: a secret that one
    declares is a new reference in the other.
    """
    python_code_data = parent_data.get(attribute)
    if python_code_data is None:
        return None
    persisted_python_code = _persisted_value(parent, attribute)
    # Read at most once: a related manager is read through a query unless the caller
    # prefetched it (the graph bulk save does).
    current_secret_ids = None
    if "secrets" in python_code_data or principal_of(actor) is not None:
        current_secret_ids = _declared_secret_ids(persisted_python_code)
        secret_use_service.check_references(
            actor,
            field_path=(attribute, "secret_ids"),
            current=current_secret_ids,
            incoming=python_code_data.get("secrets", current_secret_ids),
        )
    # New code is gated by the reference check above: declaring any secret changes the set.
    if persisted_python_code is None:
        return None
    changed_field = _changed_code_field(persisted_python_code, python_code_data)
    if changed_field is None:
        return None
    field_name, current_value, incoming_value = changed_field
    secret_ids_after_write = _secret_ids_after_write(
        persisted_python_code, python_code_data, current_secret_ids
    )
    secret_use_service.check_code(
        actor,
        field_path=(attribute, field_name),
        secret_ids=secret_ids_after_write,
        current=current_value,
        incoming=incoming_value,
    )
    return secret_ids_after_write


@_one_write
def check_python_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a PythonNode's code and declared secrets (`check_python_code_write`)."""
    check_python_code_write(actor, instance, data, attribute="python_code")


@_one_write
def check_webhook_trigger_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a WebhookTriggerNode's code and declared secrets (`check_python_code_write`).

    The node's `webhook_trigger` is not gated: attaching a trigger moves none of its
    secrets, whose own changes are checked where the trigger is written.
    """
    check_python_code_write(actor, instance, data, attribute="python_code")


@_one_write
def check_python_code_tool_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a PythonCodeTool's code and `variables` while the code declares a secret.

    The code is gated by `check_python_code_write`. The variables' defaults are merged
    into the code's globals at run time, so changing them is gated the same way
    (reported under `variables`).
    """
    secret_ids = _check_python_code_write(actor, instance, data, attribute="python_code")
    if instance is None or "variables" not in data or data["variables"] == instance.variables:
        return
    if secret_ids is None:
        secret_ids = _secret_ids_after_write(instance.python_code, data.get("python_code") or {})
    secret_use_service.check_code(
        actor,
        field_path=("variables",),
        secret_ids=secret_ids,
        current=instance.variables,
        incoming=data["variables"],
    )


@_one_write
def check_python_code_tool_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a PythonCodeToolConfig's `configuration` while its tool's code declares a secret.

    The configuration is merged over the tool code's globals at run time, so it is gated
    like the code (reported under `configuration`). Every new config counts, since unset
    variables are stored as null and a null overrides the default; moving a config to
    another tool counts too. Deleting a config needs nothing.
    """
    tool = data.get("tool", _persisted_value(instance, "tool"))
    configuration = data.get("configuration", _persisted_value(instance, "configuration"))
    current = (instance.tool_id, instance.configuration) if instance is not None else None
    incoming = (tool.pk, configuration)
    if current == incoming:
        return
    secret_ids = _declared_secret_ids(tool.python_code)
    secret_use_service.check_code(
        actor,
        field_path=("configuration",),
        secret_ids=secret_ids,
        current=current,
        incoming=incoming,
    )


@_one_write
def check_surface_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a Surface write: the settings of its python tool connections.

    See `_check_connection_settings`. A write that leaves `python_tools` out needs nothing.
    """
    if "python_tools" not in data:
        return
    current_rows = list(instance.python_tools.all()) if instance is not None else []
    _check_connection_settings(actor, current_rows, data["python_tools"], ("python_tools",))


@_one_write
def check_task_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a TaskNode write: the connection settings of its inline surface."""
    _check_inline_surface_write(actor, instance, data)


@_one_write
def check_agent_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an AgentNode write: the connection settings of its inline surface."""
    _check_inline_surface_write(actor, instance, data)


def _check_inline_surface_write(actor: SecretActor | None, node, data: dict) -> None:
    inline_data = data.get("inline_surface")
    if not inline_data:
        return
    inline_surface = _one_to_one_row(node, "inline_surface")
    current_rows = list(inline_surface.python_tools.all()) if inline_surface is not None else []
    _check_connection_settings(
        actor, current_rows, inline_data.get("python_tools", []), ("inline_surface", "python_tools")
    )


@_one_write
def check_new_connection_settings(
    actor: SecretActor | None, connections: list[dict], field_path: tuple[str, ...]
) -> None:
    """Gate python tool connections created outside a surface write: a copy or an import.

    Each one is new, so it is checked as a connection without a persisted row (see
    `_check_connection_settings`). `connections` hold the tool row under
    `python_tool` and the connection's `settings`.
    """
    _check_connection_settings(actor, [], connections, field_path)


def _check_connection_settings(
    actor: SecretActor | None, current_rows: list, items: list[dict], field_path: tuple[str, ...]
) -> None:
    """Gate the settings of python tool connections, each against its persisted row.

    A connection is matched to its row by `id`; a new one, or an id of another surface,
    starts from empty settings. Two gates apply, as for the headers of a model config and
    the configuration of a tool config:
    - a secret marker a connection's settings gain is a new secret reference;
    - changed settings of a tool whose code declares a secret are gated like that code,
      since they override the code's globals at run time.
    """
    rows_by_id = {row.pk: row for row in current_rows}
    for index, item in enumerate(items):
        item_path = (*field_path, str(index), "settings")
        row = rows_by_id.get(item.get("id"))
        tool = item["python_tool"]
        current_settings = row.settings if row is not None else {}
        incoming_settings = item.get("settings") or {}
        secret_use_service.check_markers(
            actor,
            field_path=item_path,
            current_headers=current_settings,
            incoming_headers=incoming_settings,
        )

        current = (row.python_tool_id, current_settings) if row is not None else (tool.pk, {})
        incoming = (tool.pk, incoming_settings)
        if current == incoming:
            continue
        secret_ids = _declared_secret_ids(tool.python_code)
        secret_use_service.check_code(
            actor,
            field_path=item_path,
            secret_ids=secret_ids,
            current=current,
            incoming=incoming,
        )


@_one_write
def check_venv_write(
    actor: SecretActor | None, binding, data: dict, *, read_current_libs: Callable[[], list]
) -> None:
    """Gate a change of a venv's `libs` while any code that runs in it declares a secret.

    A library runs inside the code's process, which holds its secrets, so installing one
    is gated like changing the code (reported under `libs`). Binned code counts. The
    current libraries live in the sandbox, so `read_current_libs` is called only for a
    venv such code runs in. Libraries are compared by name, specification, version and
    source (`is_custom`), not by description or order.
    """
    if "libs" not in data:
        return
    secret_ids = _secret_ids_declared_in_venv(binding)
    if not secret_ids:
        return
    secret_use_service.check_code(
        actor,
        field_path=("libs",),
        secret_ids=secret_ids,
        current=installed_libraries(read_current_libs()),
        incoming=installed_libraries(data["libs"]),
    )


@_one_write
def check_cdt_node_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a ClassificationDecisionTableNode's pre and post code: their declared secrets, and their code while it declares any.

    See `check_python_code_write`. Detaching a PythonCode (sending it as null) drops its
    declaration with it, which needs no Use.
    """
    _check_python_code_write(actor, instance, data, attribute="pre_python_code")
    _check_python_code_write(actor, instance, data, attribute="post_python_code")


@_one_write
def check_quickstart(actor: SecretActor | None, data: dict) -> None:
    """Gate a quickstart that reuses an existing secret as the bundle's API key.

    A quickstart only creates rows, so any `api_key_secret_id` is a new reference.
    A raw `api_key` needs no Use: it becomes a new secret the caller owns.
    The request names no destination: quickstart picks each config's model itself,
    by the provider's fixed model name, and leaves each config's `connection` empty, so
    the key goes to the provider's own endpoint and there is nothing to gate here. An
    organization's own row matched by that name could be renamed to route elsewhere
    while the quickstart runs; `QuickstartService._model` locks it, so the rename either
    waits and then counts the new configs (`check_llm_model_write`), or lands first and
    the row no longer matches.
    """
    secret_use_service.check_references(
        actor,
        field_path=("api_key_secret_id",),
        current=None,
        incoming=data.get("api_key_secret_id"),
    )


#: The config fields whose string values may hold `epicstaff_secret(<name>)` markers.
_MODEL_CONFIG_MARKER_FIELDS = ("extra_headers", "connection")


def _check_model_config_write(
    actor: SecretActor | None,
    instance,
    data: dict,
    *,
    model_class: type[models.Model],
    provider_field: str,
) -> None:
    """Gate a write of an LLM or embedding config.

    A config carries a secret when it references its API-key secret or holds a marker
    in `extra_headers` or `connection`. Choosing the API-key secret, or adding a marker
    to either field, needs Use on that secret; removing one is free. Two things decide
    where the requests, and those secrets, go: the connection fields the catalog marks as
    endpoints (`_endpoint_field_names`), and the model, whose name LiteLLM may route to
    another provider or to a URL (`_routed_destination`). On a config that carries
    secrets after the write, changing an endpoint field needs Use on each, reported under
    `connection` and the field, and so does switching to a model with another routed
    destination, reported under `model`; a switch within one vendor's hosts
    (`gpt-4o` to `gpt-4o-mini`) stays free. A pinned-org principal never sets an
    endpoint field, nor a model whose name routes to another URL, secret or not.
    """
    current_connection = _persisted_value(instance, "connection") or {}
    incoming_connection = data.get("connection", current_connection)
    endpoint_names = _endpoint_field_names(
        instance, data, current_connection, incoming_connection, provider_field=provider_field
    )
    _refuse_endpoint_change_by_principal(
        actor, endpoint_names, current_connection, incoming_connection
    )

    _check_secret_reference(actor, instance, data, attribute="api_key_secret")
    carried_secret_ids = _referenced_secret_ids_after_write(instance, data, "api_key_secret")
    carried_marker_names: set[str] = set()
    for field_name in _MODEL_CONFIG_MARKER_FIELDS:
        current_value = _persisted_value(instance, field_name)
        incoming_value = data.get(field_name, current_value)
        secret_use_service.check_markers(
            actor,
            field_path=(field_name,),
            current_headers=current_value,
            incoming_headers=incoming_value,
        )
        carried_marker_names |= extract_secret_marker_names(incoming_value)

    # Checked one field at a time so the denial names the field the caller changed.
    for name in endpoint_names:
        secret_use_service.check_destination(
            actor,
            field_path=("connection", name),
            secret_ids=carried_secret_ids,
            secret_marker_names=carried_marker_names,
            current=current_connection.get(name),
            incoming=incoming_connection.get(name),
        )

    _check_model_switch(
        actor,
        instance,
        data,
        carried_secret_ids=carried_secret_ids,
        carried_marker_names=carried_marker_names,
        model_class=model_class,
        provider_field=provider_field,
    )


def _check_model_switch(
    actor: SecretActor | None,
    instance,
    data: dict,
    *,
    carried_secret_ids: frozenset,
    carried_marker_names: set[str],
    model_class: type[models.Model],
    provider_field: str,
) -> None:
    """Gate a config's switch to a model with another routed destination.

    `data["model"]` is the row being assigned, whichever way the request named it: an
    id, or `provider` + `model_name` resolved by `CatalogModelResolver`, possibly to a
    custom row not saved yet, read as validated. A saved model is read from its row,
    locked when an organization owns it, not from the validated object: a concurrent
    rename of either model locks the same row (`_check_model_destination`), so whichever
    write runs second sees what the first committed instead of both passing on stale
    reads.
    A config without a model yet, or a new one, has no destination to move: only a URL
    in the incoming model's name counts then.

    An unsaved row is not locked here: the destination it names follows from its
    provider and name alone, and `CatalogModelResolver.save_if_new` stores it before the
    config, returning either a row this transaction created or the existing row of that
    organization, name and provider, locked FOR NO KEY UPDATE and read again under the
    lock. So the config never lands on a row a concurrent rename moved elsewhere
    unchecked: the rename either waits and then counts this config, or committed first,
    and the row no longer matches.

    Every switch locks the models, secret or not, before it updates the config row, so
    two switches take their locks in the same order. Only organization-owned rows are
    locked, FOR NO KEY UPDATE (`_lock_models_and_read_names`): a rename locks the same
    row and so waits, while a config's foreign-key check takes KEY SHARE, which that
    lock does not block. A built-in row is shared by every organization and cannot be
    renamed, so it is read without a lock and no other organization's config write on
    it waits for this transaction.
    """
    incoming_model = data.get("model")
    current_model_id = _persisted_value(instance, "model_id")
    # Clearing the model sends nothing anywhere. A resolved row not saved yet has no pk,
    # so it is always a switch, even on a config without a model.
    if incoming_model is None or (
        incoming_model.pk is not None and incoming_model.pk == current_model_id
    ):
        return
    names_by_model_id = _lock_models_and_read_names(
        model_class, provider_field, (current_model_id, incoming_model.pk)
    )
    carries_secret = bool(carried_secret_ids or carried_marker_names)
    if not carries_secret and principal_of(actor) is None:
        return
    if incoming_model.pk is None:
        incoming_provider = getattr(incoming_model, provider_field)
        incoming_names = (
            incoming_provider.name if incoming_provider else None,
            incoming_model.name,
        )
    else:
        incoming_names = names_by_model_id.get(incoming_model.pk)
        # Deleted meanwhile: the save fails on the foreign key, so nothing is sent.
        if incoming_names is None:
            return
    incoming = _routed_destination(*incoming_names)
    current_names = names_by_model_id.get(current_model_id)
    current = _routed_destination(*current_names) if current_names else (incoming[0], None)
    _refuse_model_url_change_by_principal(actor, "model", current, incoming)
    secret_use_service.check_destination(
        actor,
        field_path=("model",),
        secret_ids=carried_secret_ids,
        secret_marker_names=carried_marker_names,
        current=current,
        incoming=incoming,
    )


def _check_model_destination(
    actor: SecretActor | None,
    instance,
    data: dict,
    *,
    model_class: type[models.Model],
    provider_field: str,
    config_class: type[models.Model],
) -> None:
    """Gate a write of an LLM or embedding model row whose name or provider moves its routed destination.

    Every config of the model sends its requests where the model's name routes
    (`_routed_destination`), so changing that needs Use on each secret any config of it
    carries, reported under the field that moved it. A pinned-org principal
    never sets, changes or clears a URL a model's name routes to, on create or update.
    """
    if instance is None:
        # No config can use a model that is only being created.
        if principal_of(actor) is not None:
            provider = data.get(provider_field)
            incoming = _routed_destination(provider.name if provider else None, data["name"])
            _refuse_model_url_change_by_principal(actor, "name", (incoming[0], None), incoming)
        return
    # What the save writes: the serializer saves every field of `instance`, so a key
    # absent from `data` writes the value read with the request, which a concurrent
    # rename may have changed since. Compared with the locked row below, never with
    # `instance`, or a stale form would revert that rename unchecked.
    incoming_provider = data.get(provider_field, getattr(instance, provider_field))
    incoming_provider_name = incoming_provider.name if incoming_provider else None
    incoming_name = data.get("name", instance.name)
    # Locked before the configs are counted: a config switching to this model in a
    # concurrent request locks this row too, so it has either committed (and is
    # counted) or waits and then reads the new name. Not covered: a config that
    # already uses this model gaining a secret concurrently, as that write locks no model.
    locked_names = _lock_models_and_read_names(model_class, provider_field, (instance.pk,))
    current_provider_name, current_name = locked_names[instance.pk]
    current = _routed_destination(current_provider_name, current_name)
    incoming = _routed_destination(incoming_provider_name, incoming_name)
    if current == incoming:
        return
    field_name = "name" if incoming_name != current_name else provider_field
    _refuse_model_url_change_by_principal(actor, field_name, current, incoming)
    carried_secret_ids, carried_marker_names = _secrets_carried_by_configs_of_model(
        config_class, instance
    )
    secret_use_service.check_destination(
        actor,
        field_path=(field_name,),
        secret_ids=carried_secret_ids,
        secret_marker_names=carried_marker_names,
        current=current,
        incoming=incoming,
    )


def _routed_destination(provider_name: str | None, model_name: str) -> tuple[str, str | None]:
    """Where LiteLLM sends a request for this model: the provider it routes to, and the model string when it holds a URL.

    LiteLLM routes by the model string, not the row's provider: an OpenAI row named
    `anthropic/claude-x` calls Anthropic, and some handlers take a URL in the name as the
    request URL (`huggingface/https://host/v1`). Names of one provider without a URL go
    to that vendor's own hosts, so `gpt-4o` and `gpt-4o-mini` are one destination.
    """
    model = litellm_call_model(provider_name, model_name)
    return litellm_routed_provider(model), (model if "://" in model else None)


def _refuse_model_url_change_by_principal(
    actor: SecretActor | None, field_name: str, current: tuple, incoming: tuple
) -> None:
    """Keep a pinned-org principal from setting, changing or clearing the URL a model name routes to.

    A model name holding a URL acts as an endpoint field, so a plugin is held to
    `_refuse_endpoint_change_by_principal` for it. Picking another vendor stays allowed,
    as picking a provider does.
    """
    if principal_of(actor) is not None and current[1] != incoming[1]:
        raise ModelEndpointNotSettableError(fields=(field_name,))


def _lock_models_and_read_names(
    model_class: type[models.Model], provider_field: str, model_ids: tuple[int | None, ...]
) -> dict[int, tuple[str | None, str]]:
    """Return each model row's (provider name, model name) by pk, locking the organization-owned ones.

    Only a row an organization owns can be renamed, so only those are locked. A built-in
    row (no org) is immutable and shared by every organization: locking it would hold
    up every organization's config writes on it until this transaction ends. The lock
    is FOR NO KEY UPDATE, so a rename, which locks the row too, waits for it, while the
    KEY SHARE lock a config's foreign-key check takes does not. Locked in ascending pk
    order, so two configs switching between the same two models in opposite directions
    take the locks in the same order and cannot deadlock. Only the model rows are
    locked, not their providers.
    """
    names_by_model_id, own_model_ids = {}, []
    for model_id, org_id, provider_name, name in model_class.objects.filter(
        pk__in=[model_id for model_id in model_ids if model_id is not None]
    ).values_list("pk", "org_id", f"{provider_field}__name", "name"):
        if org_id is None:
            names_by_model_id[model_id] = (provider_name, name)
        else:
            own_model_ids.append(model_id)
    if not own_model_ids:
        return names_by_model_id
    # Read again under the lock: a rename committed after the read above is what counts.
    locked_rows = (
        model_class.objects.select_for_update(no_key=True, of=("self",))
        .filter(pk__in=own_model_ids)
        .order_by("pk")
        .values_list("pk", f"{provider_field}__name", "name")
    )
    for model_id, provider_name, name in locked_rows:
        names_by_model_id[model_id] = (provider_name, name)
    return names_by_model_id


def _secrets_carried_by_configs_of_model(
    config_class: type[models.Model], model_row
) -> tuple[frozenset, set[str]]:
    """The secrets the configs of `model_row` carry, in any organization: API-key secrets by id, markers by name.

    Not narrowed to the active org: a custom model belongs to one org only, and
    counting more configs can only deny more.
    """
    rows = config_class.objects.filter(model=model_row).values_list(
        "api_key_secret_id", *_MODEL_CONFIG_MARKER_FIELDS
    )
    secret_ids, marker_names = set(), set()
    for secret_id, *marker_values in rows:
        secret_ids |= linked_ids(secret_id)
        for value in marker_values:
            marker_names |= extract_secret_marker_names(value)
    return frozenset(secret_ids), marker_names


def _endpoint_field_names(
    instance, data: dict, *connections: dict, provider_field: str
) -> list[str]:
    """The keys of `connections` that decide where the config's requests go.

    A key counts when the catalog marks it an endpoint for the config's provider
    before or after the write, or when neither provider declares it at all (a provider
    the catalog no longer knows, or a key a stale config kept): an unknown field is
    treated as an endpoint, since a false positive only asks for a permission.
    """
    repository = CatalogRepository.default()
    declared, endpoints = set(), set()
    for model in (_persisted_value(instance, "model"), data.get("model")):
        provider = getattr(model, provider_field, None) if model is not None else None
        provider_spec = repository.provider(provider.name) if provider is not None else None
        for field in provider_spec.connection_fields if provider_spec else ():
            declared.add(field.name)
            if field.endpoint:
                endpoints.add(field.name)
    keys = set().union(*connections)
    return sorted(name for name in keys if name in endpoints or name not in declared)


def _refuse_endpoint_change_by_principal(
    actor: SecretActor | None, endpoint_names: list[str], current: dict, incoming: dict
) -> None:
    """Keep a pinned-org principal (a plugin's service account) from setting where a config sends requests.

    People in the organization may add their own keys to a config a plugin wrote, so a
    plugin never sets, changes or clears an endpoint field, on create or on update.
    Only a value that differs from the stored one counts; empty and missing are the same.
    """
    if principal_of(actor) is None:
        return
    changed = tuple(
        f"connection.{name}"
        for name in endpoint_names
        if (incoming.get(name) or None) != (current.get(name) or None)
    )
    if changed:
        raise ModelEndpointNotSettableError(fields=changed)


def _check_secret_reference(
    actor: SecretActor | None,
    instance,
    data: dict,
    *,
    attribute: str,
    same_destination_attributes: tuple[str, ...] = (),
) -> None:
    """Gate a change of the secret FK `attribute`, reported under its API field `<attribute>_id`.

    Args:
        same_destination_attributes: The secret FKs of the row, `attribute` among them,
            whose secrets are all sent to one and the same place. A secret one of them
            already references is no new reference in another. Name fields here only
            when that holds: a secret moved to a field with another destination is
            used anew.
    """
    field_name = f"{attribute}_id"
    current_secret_id = _persisted_value(instance, field_name)
    secret_use_service.check_references(
        actor,
        field_path=(field_name,),
        current=frozenset().union(
            *(
                linked_ids(_persisted_value(instance, f"{held}_id"))
                for held in same_destination_attributes or (attribute,)
            )
        ),
        incoming=data.get(attribute, current_secret_id),
    )


def _referenced_secret_ids_after_write(instance, data: dict, *attributes: str) -> frozenset:
    """The secrets the row references through the secret FKs `attributes` once `data` is written."""
    return frozenset().union(
        *(
            linked_ids(
                data[attribute]
                if attribute in data
                else _persisted_value(instance, f"{attribute}_id")
            )
            for attribute in attributes
        )
    )


#: What a PythonCode runs, as (validated-data key, model attribute and API field).
_CODE_FIELDS = (
    ("code", "code"),
    ("entrypoint", "entrypoint"),
    ("venv", "venv_id"),
    ("global_kwargs", "global_kwargs"),
)


def _changed_code_field(python_code, python_code_data: dict):
    """The first of `_CODE_FIELDS` the write changes, as (field, current, incoming), or None."""
    for data_key, field_name in _CODE_FIELDS:
        current = getattr(python_code, field_name)
        incoming = python_code_data.get(data_key, current)
        # `venv` arrives as a row; compare its pk with the persisted `venv_id`.
        incoming = getattr(incoming, "pk", incoming)
        # The serializer trims surrounding whitespace off `code` and `entrypoint`, so a
        # resend of stored text that still carries it (written by another path) is no change.
        if isinstance(current, str) and isinstance(incoming, str):
            current, incoming = current.strip(), incoming.strip()
        if incoming != current:
            return field_name, current, incoming
    return None


def _secret_ids_after_write(
    persisted_python_code, python_code_data: dict, current_secret_ids: frozenset | None = None
) -> frozenset:
    """The secrets a PythonCode declares once `python_code_data` is written.

    Args:
        current_secret_ids: The persisted declaration, when the caller has read it already.
    """
    if "secrets" in python_code_data:
        return linked_ids(python_code_data["secrets"])
    if current_secret_ids is not None:
        return current_secret_ids
    return _declared_secret_ids(persisted_python_code)


def _secret_ids_declared_in_venv(binding) -> frozenset:
    """The secrets any PythonCode running in `binding` declares, binned ones included. One query."""
    rows = without_internal_rows(Secret.all_objects.filter(python_codes__venv=binding))
    return frozenset(rows.values_list("pk", flat=True))


def installed_libraries(libs):
    """Return what a list of libraries installs, comparable whatever their order."""
    if not isinstance(libs, list) or not all(isinstance(lib, dict) for lib in libs):
        # A fresh object equals nothing, so an unreadable value always counts as a change.
        return object()
    return sorted(
        (
            str(lib.get("name")),
            lib.get("specification") or "",
            lib.get("version") or "",
            bool(lib.get("is_custom")),
        )
        for lib in libs
    )


def _declared_secret_ids(python_code) -> frozenset:
    return linked_ids(python_code.secrets) if python_code is not None else frozenset()


def _persisted_value(instance, attribute: str):
    return getattr(instance, attribute) if instance is not None else None


def _one_to_one_row(instance, related_name: str):
    # A missing reverse one-to-one row raises RelatedObjectDoesNotExist, an
    # AttributeError, which the getattr default turns into None, as it does for a
    # None instance on create.
    return getattr(instance, related_name, None)
