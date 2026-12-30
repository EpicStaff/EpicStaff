import csv
import io

from ai_models.models import LLMConfig
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from import_export.export_tabular_projections._csv_helpers import _neutralize_formula
from src.shared.models.decision_models import DECISION_PROMPT_KIND
from utils.graph_utils import node_label

from tables.import_export.export_tabular_projections._csv_helpers import (
    _format_mapping,
    _llm_config_label,
    _node_label,
    _node_labels,
    _yes_no,
)
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationDecisionTableNode,
)

RULE_COLUMNS = [
    "#",
    "Rule Name",
    "Section",
    "Route Code",
    "Condition",
    "AI Prompt",
    "AI Model",
    "Saves Result To",
    "Action",
    "Field Conditions",
    "Field Actions",
    "Continue After Match",
    "Next Step",
]

LLM_CONFIG_COLUMNS = ["Configuration Name", "Model", "Temperature", "Max Tokens"]
# Mirrors the editor's "Use Default" option, so the report names the model a run uses.
USE_DEFAULT_LABEL = "Use Default"
USE_DEFAULT_DETAIL_SEPARATOR = " · "
USE_DEFAULT_NONE_SET_LABEL = f"{USE_DEFAULT_LABEL} (none set)"


def _resolve_default_llm_config(node: ClassificationDecisionTableNode) -> LLMConfig | None:
    """Return the config the node's prompts without an own LLM run on.

    While the node follows the default, that is the current Classification Decision Table
    default of the flow's organization (never the caller's), read in one query.
    """
    org_id = node.graph.org_id
    return node.resolve_llm_config(
        OrgDefaultModelResolver(org_id, roles=(node.default_model_role,)), org_id=org_id
    )


def _default_llm_label(
    node: ClassificationDecisionTableNode, default_llm_config: LLMConfig | None
) -> str:
    if not node.use_default_llm_config:
        return _llm_config_label(default_llm_config)
    if default_llm_config is None:
        return USE_DEFAULT_NONE_SET_LABEL
    # Model first, like the editor's option, unlike `_llm_config_label` for a pinned config.
    model_name = default_llm_config.model.name if default_llm_config.model else ""
    config_name = default_llm_config.custom_name
    detail = (
        f"{model_name} ({config_name})" if model_name and config_name else model_name or config_name
    )
    if not detail:
        return USE_DEFAULT_LABEL
    return f"{USE_DEFAULT_LABEL}{USE_DEFAULT_DETAIL_SEPARATOR}{detail}"


def _collect_llm_configs(
    node: ClassificationDecisionTableNode,
    groups: list[ClassificationConditionGroup],
    default_llm_config: LLMConfig | None,
) -> list:
    configs = {}
    if default_llm_config:
        configs[default_llm_config.pk] = default_llm_config
    if node.fallback_llm_config:
        configs[node.fallback_llm_config_id] = node.fallback_llm_config
    for group in groups:
        if group.prompt and group.prompt.llm_config:
            configs[group.prompt.llm_config_id] = group.prompt.llm_config
    return list(configs.values())


def _prompt_columns(prompt, default_llm_label: str) -> tuple[str, str]:
    if prompt is None:
        return "", ""
    if prompt.kind == DECISION_PROMPT_KIND:
        config = prompt.decision_config
        return ", ".join(
            prompt.questions
        ), f"Decision model: {config.custom_name if config else '(no config)'}"
    # A prompt without an own LLM runs on the table's Default LLM.
    if prompt.llm_config is None:
        return prompt.prompt_text, default_llm_label
    return prompt.prompt_text, _llm_config_label(prompt.llm_config)


def rule_row(
    number: int,
    group: ClassificationConditionGroup,
    node_names: dict[int, str],
    default_llm_label: str,
) -> list:
    prompt = group.prompt
    prompt_text, model_label = _prompt_columns(prompt, default_llm_label)
    return [
        number,
        group.group_name,
        group.section.name if group.section else "",
        group.route_code or "",
        group.expression or "",
        prompt_text,
        model_label,
        prompt.result_variable if prompt else "",
        group.manipulation or "",
        _format_mapping(group.field_expressions),
        _format_mapping(group.field_manipulations),
        _yes_no(group.continue_flag),
        _node_label(group.next_node_id, node_names),
    ]


def export_condition_groups_csv(node: ClassificationDecisionTableNode) -> io.StringIO:
    groups = list(
        node.condition_groups.select_related(
            "prompt__llm_config__model", "prompt__decision_config"
        ).order_by("order")
    )
    node_names = _node_labels(
        [
            node.default_next_node_id,
            node.next_error_node_id,
            *(group.next_node_id for group in groups),
        ],
        node.graph_id,
    )

    default_llm_config = _resolve_default_llm_config(node)
    default_llm_label = _default_llm_label(node, default_llm_config)

    buf = io.StringIO()
    writer = csv.writer(buf)

    def write(row: list) -> None:
        writer.writerow([_neutralize_formula(value) for value in row])

    write(["CLASSIFICATION DECISION TABLE"])
    write(["Node Name", node_label(node_name=node.node_name, node_number=node.node_number)])
    write(["Default AI Model", default_llm_label])
    write(["Fallback AI Model", _llm_config_label(node.fallback_llm_config)])
    write(["Pre-processing Script", _yes_no(node.pre_python_code_id)])
    write(["Post-processing Script", _yes_no(node.post_python_code_id)])
    write(["Default Next Step", _node_label(node.default_next_node_id, node_names)])
    write(["On Error Go To", _node_label(node.next_error_node_id, node_names)])
    write(["Number of Rules", len(groups)])
    write([])

    llm_configs = _collect_llm_configs(node, groups, default_llm_config)
    if llm_configs:
        write(["AI MODELS USED"])
        write(LLM_CONFIG_COLUMNS)
        for config in llm_configs:
            write(
                [
                    config.custom_name,
                    config.model.name if config.model else "",
                    config.parameters.get("temperature"),
                    config.parameters.get("max_tokens"),
                ]
            )
        write([])

    write(["DECISION RULES"])
    write(RULE_COLUMNS)
    for number, group in enumerate(groups, start=1):
        write(rule_row(number, group, node_names, default_llm_label))

    return buf
