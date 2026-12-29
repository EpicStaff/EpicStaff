"""Search settings of a Knowledge Retriever node, one row per RAG search method.

They stay in `tables` with `KnowledgeNode`, not with the collections in `knowledge`: they
are settings of a flow node, and keeping them here leaves the model dependency one way,
from `tables` to `knowledge`.
"""

from django.db import models

from tables.models.base_models import SoftDeleteFields, soft_delete_consistency_constraint


class NaiveRagSearchConfigBase(models.Model):
    search_limit = models.PositiveIntegerField(
        default=3, blank=True, help_text="Integer between 0 and 1000 for knowledge"
    )
    similarity_threshold = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=0.2,
        blank=True,
        help_text="Float between 0.00 and 1.00 for knowledge",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    class Meta:
        abstract = True


class KnowledgeNodeNaiveRagSearchConfig(NaiveRagSearchConfigBase, SoftDeleteFields):
    knowledge_node = models.OneToOneField(
        "KnowledgeNode", on_delete=models.CASCADE, related_name="naive_search_config"
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "knowledge_node_naive_search_config"
        constraints = [soft_delete_consistency_constraint()]


class GraphRagBasicSearchConfigBase(models.Model):
    prompt = models.TextField(
        null=True,
        blank=True,
        help_text="The basic search prompt to use.",
        default=None,
    )
    k = models.IntegerField(
        default=10,
        help_text="The number of text units to include in search context.",
    )
    max_context_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens.",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    class Meta:
        abstract = True


class GraphRagLocalSearchConfigBase(models.Model):
    prompt = models.TextField(
        null=True,
        blank=True,
        help_text="The local search prompt to use.",
        default=None,
    )

    text_unit_prop = models.FloatField(
        default=0.5,
        help_text="The text unit proportion.",
    )

    community_prop = models.FloatField(
        default=0.15,
        help_text="The community proportion.",
    )

    conversation_history_max_turns = models.IntegerField(
        default=5,
        help_text="The conversation history maximum turns.",
    )

    top_k_entities = models.IntegerField(
        default=10,
        help_text="The top k mapped entities.",
    )

    top_k_relationships = models.IntegerField(
        default=10,
        help_text="The top k mapped relations.",
    )

    max_context_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens.",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    class Meta:
        abstract = True


class KnowledgeNodeGraphRagBasicSearchConfig(GraphRagBasicSearchConfigBase, SoftDeleteFields):
    knowledge_node = models.OneToOneField(
        "KnowledgeNode",
        on_delete=models.CASCADE,
        related_name="graph_basic_search_config",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "knowledge_node_graph_basic_search_config"
        constraints = [soft_delete_consistency_constraint()]


class KnowledgeNodeGraphRagLocalSearchConfig(GraphRagLocalSearchConfigBase, SoftDeleteFields):
    knowledge_node = models.OneToOneField(
        "KnowledgeNode",
        on_delete=models.CASCADE,
        related_name="graph_local_search_config",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "knowledge_node_graph_local_search_config"
        constraints = [soft_delete_consistency_constraint()]


class GraphRagGlobalSearchConfigBase(models.Model):
    map_prompt = models.TextField(
        null=True,
        blank=True,
        default=None,
        help_text="The map-step prompt used to answer the query against each community report batch.",
    )
    reduce_prompt = models.TextField(
        null=True,
        blank=True,
        default=None,
        help_text="The reduce-step prompt used to aggregate map answers into the final response.",
    )
    knowledge_prompt = models.TextField(
        null=True,
        blank=True,
        default=None,
        help_text="The general-knowledge prompt supplying background context to the search.",
    )
    max_context_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens for the overall search context window.",
    )
    data_max_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens of community-report data passed into the map step.",
    )
    map_max_length = models.IntegerField(
        default=1000,
        help_text="The maximum length (in words) of each map-step response.",
    )
    reduce_max_length = models.IntegerField(
        default=2000,
        help_text="The maximum length (in words) of the reduce-step response.",
    )
    dynamic_community_selection = models.BooleanField(
        default=False,
        help_text="Whether to let an LLM rate and dynamically select relevant communities instead of using all of them.",
    )
    dynamic_search_threshold = models.IntegerField(
        default=1,
        help_text="The minimum LLM relevance rating a community must reach to be included in dynamic selection.",
    )
    dynamic_search_keep_parent = models.BooleanField(
        default=False,
        help_text="Whether to keep a parent community when any of its child communities are rated relevant.",
    )
    dynamic_search_num_repeats = models.IntegerField(
        default=1,
        help_text="The number of times each community is rated during dynamic selection (ratings are averaged).",
    )
    dynamic_search_use_summary = models.BooleanField(
        default=False,
        help_text="Whether to rate communities using their summary instead of the full report content.",
    )
    dynamic_search_max_level = models.IntegerField(
        default=2,
        help_text="The maximum community hierarchy level to consider during dynamic selection.",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    class Meta:
        abstract = True


class KnowledgeNodeGraphRagGlobalSearchConfig(GraphRagGlobalSearchConfigBase, SoftDeleteFields):
    knowledge_node = models.OneToOneField(
        "KnowledgeNode",
        on_delete=models.CASCADE,
        related_name="graph_global_search_config",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "knowledge_node_graph_global_search_config"
        constraints = [soft_delete_consistency_constraint()]


class GraphRagDriftSearchConfigBase(models.Model):
    prompt = models.TextField(
        null=True,
        blank=True,
        default=None,
        help_text="The primer prompt used to seed the initial answer and follow-up questions.",
    )
    reduce_prompt = models.TextField(
        null=True,
        blank=True,
        default=None,
        help_text="The reduce-step prompt used to aggregate traversal results into the final answer.",
    )
    data_max_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens of context data passed into the search.",
    )
    reduce_max_tokens = models.IntegerField(
        null=True,
        blank=True,
        default=None,
        help_text="The maximum context tokens for the reduce step (None uses the model default).",
    )
    reduce_temperature = models.FloatField(
        default=0.0,
        help_text="The sampling temperature for the reduce-step LLM call.",
    )
    reduce_max_completion_tokens = models.IntegerField(
        null=True,
        blank=True,
        default=None,
        help_text="The maximum completion tokens the reduce step may generate (None uses the model default).",
    )
    concurrency = models.IntegerField(
        default=32,
        help_text="The number of concurrent LLM requests during traversal.",
    )
    drift_k_followups = models.IntegerField(
        default=20,
        help_text="The number of follow-up questions to keep and explore at each step.",
    )
    primer_folds = models.IntegerField(
        default=5,
        help_text="The number of folds the community reports are split into for the primer step.",
    )
    primer_llm_max_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum tokens for each primer LLM call.",
    )
    n_depth = models.IntegerField(
        default=3,
        help_text="The number of traversal iterations (depth) of follow-up exploration.",
    )
    community_level = models.IntegerField(
        default=2,
        help_text="The community hierarchy level whose reports are used for the primer.",
    )
    local_search_text_unit_prop = models.FloatField(
        default=0.9,
        help_text="The text unit proportion for the local searches spawned during traversal.",
    )
    local_search_community_prop = models.FloatField(
        default=0.1,
        help_text="The community proportion for the local searches spawned during traversal.",
    )
    local_search_top_k_mapped_entities = models.IntegerField(
        default=10,
        help_text="The top k mapped entities for the local searches spawned during traversal.",
    )
    local_search_top_k_relationships = models.IntegerField(
        default=10,
        help_text="The top k mapped relations for the local searches spawned during traversal.",
    )
    local_search_max_data_tokens = models.IntegerField(
        default=12000,
        help_text="The maximum context tokens for the local searches spawned during traversal.",
    )
    local_search_temperature = models.FloatField(
        default=0.0,
        help_text="The sampling temperature for the local-search LLM calls.",
    )
    local_search_top_p = models.FloatField(
        default=1.0,
        help_text="The nucleus sampling top-p for the local-search LLM calls.",
    )
    local_search_n = models.IntegerField(
        default=1,
        help_text="The number of completions to generate per local-search LLM call.",
    )
    local_search_llm_max_gen_tokens = models.IntegerField(
        null=True,
        blank=True,
        default=None,
        help_text="The maximum tokens a local-search call may generate (None uses the model default).",
    )
    local_search_llm_max_gen_completion_tokens = models.IntegerField(
        null=True,
        blank=True,
        default=None,
        help_text="The maximum completion tokens a local-search call may generate (None uses the model default).",
    )
    is_suggested = models.BooleanField(
        default=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    class Meta:
        abstract = True


class KnowledgeNodeGraphRagDriftSearchConfig(GraphRagDriftSearchConfigBase, SoftDeleteFields):
    knowledge_node = models.OneToOneField(
        "KnowledgeNode",
        on_delete=models.CASCADE,
        related_name="graph_drift_search_config",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "knowledge_node_graph_drift_search_config"
        constraints = [soft_delete_consistency_constraint()]


KNOWLEDGE_NODE_SEARCH_CONFIG_MODELS = {
    "naive_search_config": KnowledgeNodeNaiveRagSearchConfig,
    "graph_basic_search_config": KnowledgeNodeGraphRagBasicSearchConfig,
    "graph_local_search_config": KnowledgeNodeGraphRagLocalSearchConfig,
    "graph_global_search_config": KnowledgeNodeGraphRagGlobalSearchConfig,
    "graph_drift_search_config": KnowledgeNodeGraphRagDriftSearchConfig,
}
