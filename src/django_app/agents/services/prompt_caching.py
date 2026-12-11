from __future__ import annotations

from ai_models.models import LLMConfig
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from ai_models.utils.litellm_model_info import model_needs_prompt_cache_markers

from agents.models import AgentDefinition


def prompt_caching_available(*llm_configs: LLMConfig | None) -> bool:
    """Return True when an agent running these LLM configs can use prompt caching.

    Pass the agent's primary and fallback configs. The agent service sends cache markers
    only to a model that takes them, so caching needs one config whose model does; a
    config without a model takes none. Reads each config's model and its provider: load
    them together with the configs, or each costs two queries.
    """
    return any(model_needs_prompt_cache_markers(config.model) for config in llm_configs if config)


def agent_prompt_caching_available(
    llm_config: LLMConfig | None,
    fallback_llm_config: LLMConfig | None,
    *,
    use_default_llm_config: bool,
    org_id: int | None,
) -> bool:
    """Return True when an agent saved with these model settings can use prompt caching.

    An agent on the organization default is judged by the organization's current default
    agent config as its primary, the one a run started now would use; while the
    organization has none, only the fallback counts. A later change of the default does
    not re-judge saved agents: the agent service still sends markers only to a model that
    takes them.

    Pass the configs loaded with their model and provider (see `prompt_caching_available`).
    Costs one query, for the default joined to its model and provider, only when
    `use_default_llm_config` is on, `org_id` is set and the fallback takes no markers.

    Args:
        llm_config: The agent's own primary config; ignored while the default is used.
        org_id: The organization the agent belongs to after the save; its default is
            the one a run uses.
    """
    if prompt_caching_available(fallback_llm_config):
        return True
    if not use_default_llm_config:
        return prompt_caching_available(llm_config)
    if org_id is None:
        return False
    role = AgentDefinition.default_model_role
    default_llm_config = OrgDefaultModelResolver(org_id, roles=(role,)).config_for(
        role, org_id=org_id
    )
    return prompt_caching_available(default_llm_config)
