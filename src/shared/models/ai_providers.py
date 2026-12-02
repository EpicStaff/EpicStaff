from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, IPvAnyNetwork

# Every level litellm knows, weakest first; the order is the one the UI lists them in.
# Which levels a given model accepts is decided per model in django_app
# (ai_models.utils.litellm_model_info.reasoning_support).
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
REASONING_EFFORT_VALUES: tuple[str, ...] = get_args(ReasoningEffort)

# Only Anthropic's own API is covered. Claude reached through bedrock, vertex_ai or
# azure_ai shares a litellm provider prefix with non-Claude models, so the rules below
# cannot be keyed on the provider there.
_ANTHROPIC_PROVIDER = "anthropic"
_AZURE_DEPLOYMENT_ARGUMENT = "deployment_id"


class LLMConfigData(BaseModel):
    """LLM settings a run sends to the agent and crew services.

    The token prices are cost-only and are never forwarded to litellm's completion
    call, which would treat them as custom pricing and register them in its
    process-wide price map.
    """

    model: str
    custom_name: str | None = None
    """Display name of the LLMConfig this was built from. Used to label which
    config served a run; never sent to litellm."""
    timeout: float | int | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    """The model's settings as litellm keyword arguments (`temperature`, `max_tokens`...),
    already limited by django_app to the ones the model catalog allows."""
    connection: dict[str, str] = Field(default_factory=dict, repr=False)
    """Provider connection arguments under their litellm names (`api_base`,
    `aws_region_name`...). SecretResolver fills its `epicstaff_secret(<name>)` markers,
    so a resolved copy holds secrets: never log it."""
    main_secret_argument: str = "api_key"
    """The litellm argument `api_key` is sent as for this provider."""
    api_key: str | None = Field(default=None, repr=False)
    api_key_secret_id: int | None = Field(default=None, exclude=True)
    """In-memory carrier for SecretResolver; excluded from every dump so no
    Secret id reaches the Redis payload or anything persisted from this model."""
    extra_headers: dict[str, str] | None = None
    input_cost_per_token: float | None = None
    """USD per prompt token. Used for cost, together with output_cost_per_token,
    instead of litellm's price map; null means litellm's price map."""
    output_cost_per_token: float | None = None
    """USD per completion token. Used for cost, together with input_cost_per_token,
    instead of litellm's price map; null means litellm's price map."""

    model_config = ConfigDict(from_attributes=True)

    def to_litellm_kwargs(self, *, provider: str, exclude: set[str] | None = None) -> dict:
        """Return the generation parameters to pass to litellm, omitting unset ones.

        Generation params only: `parameters` plus `timeout`. The model string,
        `connection_kwargs()`, extra_headers, store, response_format and tools stay
        with each caller.

        On Anthropic, sampling params its API would reject are left out, because litellm
        forwards them unchanged: current Claude models answer 400 to temperature together
        with top_p, and to any temperature but 1 while thinking is on. So top_p is dropped
        whenever temperature is sent or thinking is on, and temperature is dropped while
        thinking is on unless it is 1. Other providers get every set param.

        Args:
            provider: The litellm provider the call is routed to (``"anthropic"`` for
                ``"anthropic/claude-sonnet-4-6"`` and for a bare ``"claude-sonnet-4-6"``).
            exclude: Generation fields the caller must not send (e.g. a client
                that sets its own stop sequences or timeout).
        """
        excluded = exclude or set()
        kwargs = {
            name: value
            for name, value in {**self.parameters, "timeout": self.timeout}.items()
            if name not in excluded and value is not None
        }
        if provider == _ANTHROPIC_PROVIDER:
            _drop_sampling_params_anthropic_rejects(kwargs)
        return kwargs

    def connection_kwargs(self) -> dict[str, str]:
        """Return the connection arguments and the main secret for a litellm call.

        `deployment_id` is left out: it only names the model of an Azure config
        (`litellm_call_model`), and litellm sends any call carrying it to Azure.
        Holds the resolved secrets: never log it or put it in an error message.
        """
        return _connection_kwargs(self.connection, self.main_secret_argument, self.api_key)


def _drop_sampling_params_anthropic_rejects(kwargs: dict) -> None:
    # litellm maps reasoning_effort "none" to no thinking block at all.
    thinking_enabled = kwargs.get("reasoning_effort", "none") != "none"
    if thinking_enabled and kwargs.get("temperature", 1) != 1:
        del kwargs["temperature"]
    if thinking_enabled or "temperature" in kwargs:
        kwargs.pop("top_p", None)


def _connection_kwargs(
    connection: dict[str, str], main_secret_argument: str, api_key: str | None
) -> dict[str, str]:
    # An empty field is "not set": litellm then falls back to its own default.
    kwargs = {
        name: value
        for name, value in connection.items()
        if value and name != _AZURE_DEPLOYMENT_ARGUMENT
    }
    if api_key:
        kwargs[main_secret_argument] = api_key
    return kwargs


class EmbedderConfigData(BaseModel):
    """Embedding settings a run sends; `parameters` and `connection` as on LLMConfigData."""

    model: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    connection: dict[str, str] = Field(default_factory=dict, repr=False)
    main_secret_argument: str = "api_key"
    api_key: str | None = Field(default=None, repr=False)
    api_key_secret_id: int | None = Field(default=None, exclude=True)
    extra_headers: dict[str, str] | None = None

    model_config = ConfigDict(from_attributes=True)

    def connection_kwargs(self) -> dict[str, str]:
        """Return the connection arguments and the main secret for a litellm call.

        `deployment_id` is left out: it only names the model of an Azure config
        (`litellm_call_model`), and litellm sends any call carrying it to Azure.
        Holds the resolved secrets: never log it or put it in an error message.
        """
        return _connection_kwargs(self.connection, self.main_secret_argument, self.api_key)


class LLMData(BaseModel):
    provider: str
    config: LLMConfigData

    model_config = ConfigDict(from_attributes=True)


class EmbedderData(BaseModel):
    provider: str
    config: EmbedderConfigData

    model_config = ConfigDict(from_attributes=True)


class WebhookTriggerAuthData(BaseModel):
    kind: Literal["webhook", "telegram"]
    header_name: str
    secret: str | None = None


class BaseTunnelConfigData(BaseModel):
    """One webhook trigger as Django sends it to the webhook service.

    The trigger answers on /webhooks/<public_id>/<name>, and also on /webhooks/<name> while
    `legacy_path_route` is set. Django keeps at most one live trigger per path with that
    flag, so the one-segment URL never names more than one trigger.
    """

    name: str
    """The trigger's path; never contains "/"."""
    org_id: int | None = None
    public_id: str
    """The trigger's public id as 32 lowercase hex characters: public, fixed, unique."""
    legacy_path_route: bool = False
    source_mode: Literal["any", "list"] = "any"
    """Which senders the webhook service accepts: anyone, or only the senders inside
    `allowed_source_cidrs` as named by the trusted proxy. Checked before the secret."""
    allowed_source_cidrs: list[IPvAnyNetwork] = Field(default_factory=list)
    """The networks a `list` trigger accepts, presets already expanded; empty otherwise.
    Strict: an entry with host bits set is refused, so Django sends canonical networks."""

    auth: WebhookTriggerAuthData | None = None

    @classmethod
    def _tunnel_prefix(cls) -> str:
        return "base"

    @property
    def unique_id(self) -> str:
        """`"<provider>:<org_id>:<path-name>"`.

        The `org_id` segment is load-bearing, not cosmetic: it is the only
        thing that keeps two different orgs' tunnel configs from colliding
        on the same registry/Redis key when they happen to choose an
        identical `path`. `org_id=None`
        renders as the literal string `"none"` -- kept distinguishable from
        a real id rather than silently collapsing to the pre-org-aware
        2-part format.
        """
        org_segment = "none" if self.org_id is None else str(self.org_id)
        return f"{self.__class__._tunnel_prefix()}:{org_segment}:{self.name}"


class NgrokConfigData(BaseTunnelConfigData):
    auth_token: str
    domain: str | None = None
    region: Literal["us", "eu", "ap"] | None = None

    @classmethod
    def _tunnel_prefix(cls) -> str:
        return "ngrok"


class DirectConfigData(BaseTunnelConfigData):
    @classmethod
    def _tunnel_prefix(cls) -> str:
        return "direct"


class WebhookConfigData(BaseModel):
    ngrok_configs: list[NgrokConfigData] = []
    direct_configs: list[DirectConfigData] = []
    # other configs
