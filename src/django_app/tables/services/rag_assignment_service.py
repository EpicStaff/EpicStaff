from tables.models.knowledge_models.graphrag_models import (
    KnowledgeNodeGraphRagBasicSearchConfig,
    KnowledgeNodeGraphRagDriftSearchConfig,
    KnowledgeNodeGraphRagGlobalSearchConfig,
    KnowledgeNodeGraphRagLocalSearchConfig,
)
from tables.models.knowledge_models.naive_rag_models import (
    KnowledgeNodeNaiveRagSearchConfig,
)
from tables.validators.search_config_validator import validate_proportion_sum


class SearchConfigService:
    """
    Service for managing the search configurations of knowledge nodes for different RAG types.
    Handles both read (get) and write (update/apply) operations.
    """

    # Column sets of the node-bound configs, one per search config model.
    _NAIVE_FIELDS = ("search_limit", "similarity_threshold", "is_suggested")
    _BASIC_FIELDS = ("prompt", "k", "max_context_tokens", "is_suggested")
    _LOCAL_FIELDS = (
        "prompt",
        "text_unit_prop",
        "community_prop",
        "conversation_history_max_turns",
        "top_k_entities",
        "top_k_relationships",
        "max_context_tokens",
        "is_suggested",
    )
    _GLOBAL_FIELDS = (
        "map_prompt",
        "reduce_prompt",
        "knowledge_prompt",
        "max_context_tokens",
        "data_max_tokens",
        "map_max_length",
        "reduce_max_length",
        "dynamic_community_selection",
        "dynamic_search_threshold",
        "dynamic_search_keep_parent",
        "dynamic_search_num_repeats",
        "dynamic_search_use_summary",
        "dynamic_search_max_level",
        "is_suggested",
    )
    _DRIFT_FIELDS = (
        "prompt",
        "reduce_prompt",
        "data_max_tokens",
        "reduce_max_tokens",
        "reduce_temperature",
        "reduce_max_completion_tokens",
        "concurrency",
        "drift_k_followups",
        "primer_folds",
        "primer_llm_max_tokens",
        "n_depth",
        "community_level",
        "local_search_text_unit_prop",
        "local_search_community_prop",
        "local_search_top_k_mapped_entities",
        "local_search_top_k_relationships",
        "local_search_max_data_tokens",
        "local_search_temperature",
        "local_search_top_p",
        "local_search_n",
        "local_search_llm_max_gen_tokens",
        "local_search_llm_max_gen_completion_tokens",
        "is_suggested",
    )

    _NODE_GRAPH_METHOD_FIELDS = {
        "basic": ("graph_basic_search_config", _BASIC_FIELDS),
        "local": ("graph_local_search_config", _LOCAL_FIELDS),
        "global": ("graph_global_search_config", _GLOBAL_FIELDS),
        "drift": ("graph_drift_search_config", _DRIFT_FIELDS),
    }

    @staticmethod
    def get_node_search_configs(node) -> dict | None:
        """
        Search configs of a node in the nested format build_rag_search_config expects.
        search_method comes from node.search_method.

        Graph methods are driven by _NODE_GRAPH_METHOD_FIELDS, so a new method is
        picked up without touching this assembly. getattr(..., None) relies on
        Django's reverse-OneToOne accessor raising an AttributeError subclass when
        no config row exists.
        """
        configs: dict = {}

        naive = getattr(node, "naive_search_config", None)
        if naive is not None:
            configs["naive"] = {
                "search_limit": naive.search_limit,
                "similarity_threshold": round(float(naive.similarity_threshold), 2),
                "is_suggested": naive.is_suggested,
            }

        graph_cfg: dict = {}
        for method, (
            related_name,
            fields,
        ) in SearchConfigService._NODE_GRAPH_METHOD_FIELDS.items():
            row = getattr(node, related_name, None)
            graph_cfg[method] = None if row is None else {f: getattr(row, f) for f in fields}

        if any(graph_cfg[method] is not None for method in graph_cfg):
            graph_cfg["search_method"] = node.search_method or "basic"
            configs["graph"] = graph_cfg

        return configs or None

    @staticmethod
    def apply_node_search_configs(node, search_configs_data: dict):
        """Partial-merge node search configs from validated nested data.

        Only provided rag types / fields are touched — omitted blocks keep their
        stored values (unlike the bulk-save replace-on-write path).
        """
        for rag_type, config in search_configs_data.items():
            if rag_type == "naive":
                SearchConfigService.update_node_naive_search_config(node, **config)
            elif rag_type == "graph":
                SearchConfigService.apply_node_graph_search_configs(node, config)

    @staticmethod
    def apply_node_graph_search_configs(node, config: dict):
        """Apply graph search config to a node: search_method lives on the node,
        basic/local params on their own node-bound rows."""
        search_method = config.get("search_method")
        if search_method:
            node.search_method = search_method
            node.save(update_fields=["search_method"])
        basic = config.get("basic")
        if basic:
            SearchConfigService.update_node_graph_basic_search_config(node, **basic)
        local = config.get("local")
        if local:
            SearchConfigService.update_node_graph_local_search_config(node, **local)
        global_ = config.get("global")
        if global_:
            SearchConfigService.update_node_graph_global_search_config(node, **global_)
        drift = config.get("drift")
        if drift:
            SearchConfigService.update_node_graph_drift_search_config(node, **drift)

    @staticmethod
    def _update_node_config(model, node, valid_fields, kwargs, proportion_fields=None):
        """get_or_create the node-bound row and set only provided non-None fields.

        When one of ``proportion_fields`` is written, their sum is validated on the merged
        row (stored + incoming): the input serializer only sees the fields sent in a
        partial update. Raises ``serializers.ValidationError``; callers must run inside a
        transaction so the rejected write leaves nothing behind.
        """
        config, _ = model.objects.get_or_create(knowledge_node=node)
        updated = False
        for field, value in kwargs.items():
            if field in valid_fields and value is not None:
                setattr(config, field, value)
                updated = True
        if proportion_fields and any(kwargs.get(field) is not None for field in proportion_fields):
            merged_values = {field: getattr(config, field) for field in proportion_fields}
            validate_proportion_sum(merged_values, *proportion_fields)
        if updated:
            config.save()
        return config

    @staticmethod
    def update_node_naive_search_config(node, **kwargs):
        return SearchConfigService._update_node_config(
            KnowledgeNodeNaiveRagSearchConfig,
            node,
            SearchConfigService._NAIVE_FIELDS,
            kwargs,
        )

    @staticmethod
    def update_node_graph_basic_search_config(node, **kwargs):
        return SearchConfigService._update_node_config(
            KnowledgeNodeGraphRagBasicSearchConfig,
            node,
            SearchConfigService._BASIC_FIELDS,
            kwargs,
        )

    @staticmethod
    def update_node_graph_local_search_config(node, **kwargs):
        return SearchConfigService._update_node_config(
            KnowledgeNodeGraphRagLocalSearchConfig,
            node,
            SearchConfigService._LOCAL_FIELDS,
            kwargs,
            proportion_fields=("text_unit_prop", "community_prop"),
        )

    @staticmethod
    def update_node_graph_global_search_config(node, **kwargs):
        return SearchConfigService._update_node_config(
            KnowledgeNodeGraphRagGlobalSearchConfig,
            node,
            SearchConfigService._GLOBAL_FIELDS,
            kwargs,
        )

    @staticmethod
    def update_node_graph_drift_search_config(node, **kwargs):
        return SearchConfigService._update_node_config(
            KnowledgeNodeGraphRagDriftSearchConfig,
            node,
            SearchConfigService._DRIFT_FIELDS,
            kwargs,
            proportion_fields=("local_search_text_unit_prop", "local_search_community_prop"),
        )
