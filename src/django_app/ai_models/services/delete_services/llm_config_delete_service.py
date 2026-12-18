from agents.models import AgentDefinition
from rbac.models.enums import ResourceType
from tables.models import ClassificationDecisionTablePrompt
from tables.models.flow_assistant_models import FlowAssistant
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.services.delete_services.base_delete_service import BaseDeleteService
from tables.services.delete_services.usage import (
    BucketCollector,
    UsageReport,
    build_reports,
)

from ai_models.default_model_config import DefaultModelRole
from ai_models.models import DefaultModels, LLMConfig, SystemOneConfig

# The organization's LLM defaults that something runs on at run time.
_RUNTIME_DEFAULT_ROLES = (
    AgentDefinition.default_model_role,
    ClassificationDecisionTableNode.default_model_role,
    # An assistant without its own `llm_config` runs on this default.
    DefaultModelRole.FLOW_ASSISTANT,
)


class LLMConfigDeleteService(BaseDeleteService):
    """Delete service for LLMConfig entities.

    Four buckets over seven FK columns in six models, plus the organization's
    LLM defaults (below). Several paths routinely
    reach the same parent -- a Flow reaching a config through both a
    decision-table node and an assistant -- and BucketCollector folds each such
    parent into one reference.

    A config that fills one of the organization's LLM defaults is also used by
    everything that runs on that default, and deleting it empties the default
    (`SET_NULL`), so those lose their model. They are counted in the existing
    buckets: agents with `use_default_llm_config` (agent default) in AGENTS, and
    in FLOWS the flows holding a Classification Decision Table node with the
    flag (Classification Decision Table default) or a Flow Assistant without its
    own `llm_config` (Flow Assistant default).

    LLM_CONFIGS holds the System One configs linked to the config: deleting it clears
    their link. A flow that reaches the config only through one of them is not in FLOWS.

    Deliberately not counted: `TemplateAgent.*`, the `DefaultModels` row itself
    and the global `DefaultCrewConfig` / `DefaultAgentConfig` singleton fields --
    they have no ViewSet or resource type to check the caller's visibility
    against.

    Flow nodes that run an agent (`AgentNode` / `TaskNode`) need no FLOWS source
    of their own: they reach an LLM config through `AgentDefinition.llm_config`,
    already in AGENTS.
    """

    model = LLMConfig

    def collect_usage(self, ids: list[int]) -> dict[int, UsageReport]:
        """What uses each config: agents, flows and collections, also through a default, and System One configs."""
        agents = BucketCollector.for_resource(ResourceType.AGENTS, self.effective)
        flows = BucketCollector.for_resource(ResourceType.FLOWS, self.effective)
        collections = BucketCollector.for_resource(ResourceType.KNOWLEDGE_SOURCES, self.effective)
        system_one_configs = BucketCollector.for_resource(ResourceType.LLM_CONFIGS, self.effective)

        if ids:
            self._collect_agents(agents, ids, self.org_id)
            self._collect_flows(flows, ids, self.org_id)
            self._collect_collections(collections, ids, self.org_id)
            self._collect_system_one_configs(system_one_configs, ids, self.org_id)
            self._collect_default_users(
                agents, flows, self._defaults_filled_by(ids, self.org_id), self.org_id
            )

        return build_reports(ids, [agents, flows, collections, system_one_configs])

    @staticmethod
    def _collect_agents(bucket: BucketCollector, ids: list[int], org_id: int) -> None:
        """`AgentDefinition`, via its `llm_config`."""
        bucket.add_rows(
            AgentDefinition.objects.filter(org_id=org_id, llm_config_id__in=ids).values_list(
                "llm_config_id", "id", "name"
            ),
        )

    @staticmethod
    def _collect_flows(bucket: BucketCollector, ids: list[int], org_id: int) -> None:
        """The containing Flow, reached through four sources.

        The sample names the Flow, not the node, prompt or assistant row -- the
        Flow is the unit a caller recognises and holds permissions on.
        """
        bucket.add_rows(
            ClassificationDecisionTableNode.objects.filter(
                graph__org_id=org_id, default_llm_config_id__in=ids
            )
            .values_list("default_llm_config_id", "graph_id", "graph__name")
            .distinct(),
        )
        bucket.add_rows(
            ClassificationDecisionTableNode.objects.filter(
                graph__org_id=org_id, fallback_llm_config_id__in=ids
            )
            .values_list("fallback_llm_config_id", "graph_id", "graph__name")
            .distinct(),
        )
        bucket.add_rows(
            ClassificationDecisionTablePrompt.objects.filter(
                cdt_node__graph__org_id=org_id, llm_config_id__in=ids
            )
            .values_list("llm_config_id", "cdt_node__graph_id", "cdt_node__graph__name")
            .distinct(),
        )
        bucket.add_rows(
            FlowAssistant.objects.filter(graph__org_id=org_id, llm_config_id__in=ids)
            .values_list("llm_config_id", "graph_id", "graph__name")
            .distinct(),
        )

    @staticmethod
    def _defaults_filled_by(ids: list[int], org_id: int) -> dict[str, int]:
        """The organization's run-time LLM defaults one of `ids` fills, as `{role: config id}`."""
        defaults = (
            DefaultModels.objects.filter(org_id=org_id).values(*_RUNTIME_DEFAULT_ROLES).first()
        )
        if defaults is None:
            return {}
        requested = set(ids)
        return {role: config_id for role, config_id in defaults.items() if config_id in requested}

    @staticmethod
    def _collect_default_users(
        agents: BucketCollector,
        flows: BucketCollector,
        filled_defaults: dict[str, int],
        org_id: int,
    ) -> None:
        """What runs on an organization default the deleted config fills.

        Queried only for the defaults one of the deleted configs fills: a config
        that is no default costs no query here.
        """
        agent_default = filled_defaults.get(AgentDefinition.default_model_role)
        if agent_default is not None:
            agents.add_rows(
                (agent_default, agent_id, name)
                for agent_id, name in AgentDefinition.objects.filter(
                    org_id=org_id, use_default_llm_config=True
                ).values_list("id", "name")
            )

        cdt_default = filled_defaults.get(ClassificationDecisionTableNode.default_model_role)
        if cdt_default is not None:
            flows.add_rows(
                (cdt_default, graph_id, graph_name)
                for graph_id, graph_name in ClassificationDecisionTableNode.objects.filter(
                    graph__org_id=org_id, use_default_llm_config=True
                )
                .values_list("graph_id", "graph__name")
                .distinct()
            )

        # A flow whose assistant was never opened has no FlowAssistant row and is not
        # listed: it has no assistant yet to lose a model.
        flow_assistant_default = filled_defaults.get(DefaultModelRole.FLOW_ASSISTANT)
        if flow_assistant_default is not None:
            flows.add_rows(
                (flow_assistant_default, graph_id, graph_name)
                for graph_id, graph_name in FlowAssistant.objects.filter(
                    graph__org_id=org_id, llm_config__isnull=True
                )
                .values_list("graph_id", "graph__name")
                .distinct()
            )

    @staticmethod
    def _collect_collections(bucket: BucketCollector, ids: list[int], org_id: int) -> None:
        """The containing SourceCollection of each GraphRag using the config.

        The collection, not the internal GraphRag row, is the unit a caller
        recognises and holds permissions on.
        """
        bucket.add_rows(
            GraphRag.objects.filter(base_rag_type__source_collection__org_id=org_id, llm_id__in=ids)
            .values_list(
                "llm_id",
                "base_rag_type__source_collection__collection_id",
                "base_rag_type__source_collection__collection_name",
            )
            .distinct(),
        )

    @staticmethod
    def _collect_system_one_configs(bucket: BucketCollector, ids: list[int], org_id: int) -> None:
        """`SystemOneConfig`, via its `llm_config`."""
        bucket.add_rows(
            SystemOneConfig.objects.filter(org_id=org_id, llm_config_id__in=ids).values_list(
                "llm_config_id", "id", "custom_name"
            ),
        )
