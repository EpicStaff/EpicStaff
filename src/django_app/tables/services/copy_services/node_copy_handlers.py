import copy
import uuid
from collections.abc import Callable

from agents.models.surface_models import AgentInlineSurface, InlineSurface
from agents.services.surface_content_service import (
    AGENT_INLINE_SURFACE_CONTENT,
    INLINE_SURFACE_CONTENT,
)
from rbac.authorship import resolve_author
from tables.models import Graph
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES
from tables.models.graph_models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Condition,
    ConditionGroup,
    DecisionTableNode,
    EndNode,
    FileExtractorNode,
    GraphNote,
    HumanApprovalNode,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    TelegramTriggerNodeField,
    WebhookTriggerNode,
)
from tables.models.knowledge_node_search_config_models import KNOWLEDGE_NODE_SEARCH_CONFIG_MODELS
from tables.node_types import NodeType
from tables.services.copy_services.helpers import (
    copy_python_code,
    get_base_node_fields,
    live_link,
)
from tables.services.copy_services.inline_surface_copy_helpers import (
    copy_agent_node_tasks,
    copy_node_inline_surface,
)
from tables.services.key_value_table_service import KeyValueTableService
from tables.services.secrets.secret_use_service import SecretActor
from tables.services.storage_grants.actor import grant_actor_for
from tables.services.storage_grants.capping import copied_grant_fields
from tables.services.storage_grants.write_checks import assert_can_write_file_node


def _assert_can_copy_file_node(user, graph: Graph) -> None:
    """Copying a File Extractor or Audio to Text node creates one, so it needs Files: Read.

    A copy with no acting user is internal and has no one whose permissions could be short.
    """
    if user is not None:
        assert_can_write_file_node(grant_actor_for(user, graph))


def copy_start_node(
    graph: Graph, node: StartNode, user, node_number: int | None, actor: SecretActor | None
) -> StartNode:
    return StartNode.objects.create(
        graph=graph,
        created_by=resolve_author(user),
        variables=node.variables,
        metadata=node.metadata,
    )


def copy_end_node(
    graph: Graph, node: EndNode, user, node_number: int | None, actor: SecretActor | None
) -> EndNode:
    return EndNode.objects.create(
        graph=graph,
        created_by=resolve_author(user),
        output_map=node.output_map,
        metadata=node.metadata,
    )


def copy_graph_note(
    graph: Graph, node: GraphNote, user, node_number: int | None, actor: SecretActor | None
) -> GraphNote:
    return GraphNote.objects.create(
        graph=graph,
        content=node.content,
        metadata=node.metadata,
        created_by=resolve_author(user),
    )


def copy_file_extractor_node(
    graph: Graph, node: FileExtractorNode, user, node_number: int | None, actor: SecretActor | None
) -> FileExtractorNode:
    _assert_can_copy_file_node(user, graph)
    return FileExtractorNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        **get_base_node_fields(node),
    )


def copy_key_value_node(
    graph: Graph, node: KeyValueNode, user, node_number: int | None, actor: SecretActor | None
) -> KeyValueNode:
    # A cross-org copy must re-bind by name in the target org, never keep the source id.
    table = node.key_value_table
    return KeyValueNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        key_value_table=KeyValueTableService().resolve_reference(
            graph.org_id,
            node.key_value_table_id,
            table.name if table else None,
            mode=node.mode,
            user=user,
        ),
        mode=node.mode,
        entries=copy.deepcopy(node.entries),
        **get_base_node_fields(node),
    )


def copy_audio_transcription_node(
    graph: Graph,
    node: AudioTranscriptionNode,
    user,
    node_number: int | None,
    actor: SecretActor | None,
) -> AudioTranscriptionNode:
    _assert_can_copy_file_node(user, graph)
    return AudioTranscriptionNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        **get_base_node_fields(node),
    )


def copy_subgraph_node(
    graph: Graph, node: SubGraphNode, user, node_number: int | None, actor: SecretActor | None
) -> SubGraphNode:
    return SubGraphNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        subgraph=node.subgraph,
        separate_session=node.separate_session,
        **get_base_node_fields(node),
    )


def copy_python_node(
    graph: Graph, node: PythonNode, user, node_number: int | None, actor: SecretActor | None
) -> PythonNode:
    new_code = copy_python_code(node.python_code, actor=actor)
    return PythonNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        python_code=new_code,
        **copied_grant_fields(node, grant_actor_for(user, graph)),
        **get_base_node_fields(node),
    )


def copy_webhook_trigger_node(
    graph: Graph, node: WebhookTriggerNode, user, node_number: int | None, actor: SecretActor | None
) -> WebhookTriggerNode:
    new_code = copy_python_code(node.python_code, actor=actor)
    return WebhookTriggerNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        node_name=node.node_name,
        webhook_trigger=node.webhook_trigger,
        python_code=new_code,
        **copied_grant_fields(node, grant_actor_for(user, graph)),
        metadata=node.metadata,
        test_payload=node.test_payload,
    )


def copy_telegram_trigger_node(
    graph: Graph,
    node: TelegramTriggerNode,
    user,
    node_number: int | None,
    actor: SecretActor | None,
) -> TelegramTriggerNode:
    new_node = TelegramTriggerNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        node_name=node.node_name,
        telegram_bot_api_key_secret=node.telegram_bot_api_key_secret,
        webhook_trigger=node.webhook_trigger,
        metadata=node.metadata,
        test_payload=node.test_payload,
    )
    for field in node.fields.all():
        TelegramTriggerNodeField.objects.create(
            telegram_trigger_node=new_node,
            parent=field.parent,
            field_name=field.field_name,
            variable_path=field.variable_path,
        )
    return new_node


def copy_knowledge_node(
    graph: Graph, node: KnowledgeNode, user, node_number: int | None, actor: SecretActor | None
) -> KnowledgeNode:
    new_node = KnowledgeNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        source_collection=node.source_collection,
        rag_type=node.rag_type,
        rag_id=node.rag_id,
        query=node.query,
        search_method=node.search_method,
        continue_on_search_error=node.continue_on_search_error,
        **get_base_node_fields(node),
    )
    for relation in KNOWLEDGE_NODE_SEARCH_CONFIG_MODELS:
        # Reverse OneToOne raises RelatedObjectDoesNotExist (a subclass of
        # AttributeError) when absent, so getattr default returns None.
        config = getattr(node, relation, None)
        if config is None:
            continue
        field_values = {
            f.name: getattr(config, f.name)
            for f in config._meta.fields
            if f.name not in ("id", "knowledge_node", *SOFT_DELETE_FIELD_NAMES)
        }
        type(config).objects.create(knowledge_node=new_node, **field_values)
    return new_node


def copy_schedule_trigger_node(
    graph: Graph,
    node: ScheduleTriggerNode,
    user,
    node_number: int | None,
    actor: SecretActor | None,
) -> ScheduleTriggerNode:
    # Schedule config is preserved verbatim; activation state is reset so the
    # copy does not start firing on its own — user must enable it explicitly.
    return ScheduleTriggerNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        node_name=node.node_name,
        timezone=node.timezone,
        run_mode=node.run_mode,
        start_date_time=node.start_date_time,
        every=node.every,
        unit=node.unit,
        weekdays=node.weekdays,
        end_type=node.end_type,
        end_date_time=node.end_date_time,
        max_runs=node.max_runs,
        metadata=node.metadata,
        is_active=False,
        current_runs=0,
        next_run_date_time=None,
        missed_run_at=None,
    )


def copy_decision_table_node(
    graph: Graph, node: DecisionTableNode, user, node_number: int | None, actor: SecretActor | None
) -> DecisionTableNode:
    new_node = DecisionTableNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        node_name=node.node_name,
        default_next_node_id=node.default_next_node_id,
        next_error_node_id=node.next_error_node_id,
        metadata=node.metadata,
    )
    for group in node.condition_groups.all():
        new_group = ConditionGroup.objects.create(
            decision_table_node=new_node,
            group_name=group.group_name,
            group_type=group.group_type,
            order=group.order,
            expression=group.expression,
            manipulation=group.manipulation,
            next_node_id=group.next_node_id,
        )
        for condition in group.conditions.all():
            Condition.objects.create(
                condition_group=new_group,
                condition_name=condition.condition_name,
                order=condition.order,
                condition=condition.condition,
            )
    return new_node


def copy_human_approval_node(
    graph: Graph, node: HumanApprovalNode, user, node_number: int | None, actor: SecretActor | None
) -> HumanApprovalNode:
    """Copy the node with its approvers; its routes are remapped by GraphCopyService."""
    new_node = HumanApprovalNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        **get_base_node_fields(node),
        message=node.message,
        response_type=node.response_type,
        choices=node.choices,
        allow_multiple_choices=node.allow_multiple_choices,
        allow_other_answer=node.allow_other_answer,
        timeout_enabled=node.timeout_enabled,
        timeout_seconds=node.timeout_seconds,
        approved_next_node_id=node.approved_next_node_id,
        rejected_next_node_id=node.rejected_next_node_id,
        answered_next_node_id=node.answered_next_node_id,
        timeout_next_node_id=node.timeout_next_node_id,
    )
    new_node.approver_users.set(node.approver_users.all())
    return new_node


def copy_classification_decision_table_node(
    graph: Graph,
    node: ClassificationDecisionTableNode,
    user,
    node_number: int | None,
    actor: SecretActor | None,
) -> ClassificationDecisionTableNode:
    """Copy the node with its code, prompts, sections and groups.

    Links to model configurations in the recycle bin are left empty (`live_link`).
    """
    new_pre_code = (
        copy_python_code(node.pre_python_code, actor=actor) if node.pre_python_code else None
    )
    new_post_code = (
        copy_python_code(node.post_python_code, actor=actor) if node.post_python_code else None
    )

    new_node = ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        node_name=node.node_name,
        pre_python_code=new_pre_code,
        pre_input_map=node.pre_input_map,
        pre_output_variable_path=node.pre_output_variable_path,
        post_python_code=new_post_code,
        post_input_map=node.post_input_map,
        post_output_variable_path=node.post_output_variable_path,
        default_llm_config=live_link(node.default_llm_config),
        use_default_llm_config=node.use_default_llm_config,
        fallback_llm_config=live_link(node.fallback_llm_config),
        default_next_node_id=node.default_next_node_id,
        next_error_node_id=node.next_error_node_id,
        metadata=node.metadata,
        **copied_grant_fields(node, grant_actor_for(user, graph)),
    )

    new_prompts = ClassificationDecisionTablePrompt.objects.bulk_create(
        [
            ClassificationDecisionTablePrompt(
                cdt_node=new_node,
                prompt_key=pc.prompt_key,
                prompt_text=pc.prompt_text,
                llm_config=live_link(pc.llm_config),
                kind=pc.kind,
                decision_config=live_link(pc.decision_config),
                questions=pc.questions,
                input_map=pc.input_map,
                output_schema=pc.output_schema,
                result_variable=pc.result_variable,
                variable_mappings=pc.variable_mappings,
            )
            for pc in node.prompt_configs.select_related("llm_config", "decision_config")
        ]
    )
    new_prompt_map = {p.prompt_key: p for p in new_prompts}

    new_section_map = {}
    for section in node.sections.all():
        new_section = ClassificationConditionGroupSection.objects.create(
            id=uuid.uuid4(),
            classification_decision_table_node=new_node,
            name=section.name,
            metadata=section.metadata,
        )
        new_section_map[section.id] = new_section

    for group in node.condition_groups.all():
        ClassificationConditionGroup.objects.create(
            classification_decision_table_node=new_node,
            group_name=group.group_name,
            order=group.order,
            expression=group.expression,
            prompt=new_prompt_map.get(group.prompt.prompt_key) if group.prompt else None,
            section=new_section_map.get(group.section_id),
            manipulation=group.manipulation,
            continue_flag=group.continue_flag,
            dock_visible=group.dock_visible,
            field_expressions=group.field_expressions,
            field_manipulations=group.field_manipulations,
            next_node_id=group.next_node_id,
            route_code=group.route_code,
            metadata=group.metadata,
        )

    return new_node


def copy_task_node(
    graph: Graph, node: TaskNode, user, node_number: int | None, actor: SecretActor | None
) -> TaskNode:
    new_node = TaskNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        agent_definition=node.agent_definition,
        instructions=node.instructions,
        output_schema=node.output_schema,
        remember_output=node.remember_output,
        **get_base_node_fields(node),
    )
    new_node.surface_list.set(node.surface_list.all())
    copy_node_inline_surface(
        node, new_node, InlineSurface, "task_node", INLINE_SURFACE_CONTENT, actor
    )
    return new_node


def copy_agent_node(
    graph: Graph, node: AgentNode, user, node_number: int | None, actor: SecretActor | None
) -> AgentNode:
    new_node = AgentNode.objects.create(
        graph=graph,
        node_number=node_number,
        created_by=resolve_author(user),
        agent_definition=node.agent_definition,
        **get_base_node_fields(node),
    )
    new_node.surface_list.set(node.surface_list.all())
    copy_node_inline_surface(
        node, new_node, AgentInlineSurface, "agent_node", AGENT_INLINE_SURFACE_CONTENT, actor
    )
    copy_agent_node_tasks(node, new_node)
    return new_node


# Maps each NodeType to (relation_name, handler_function).
# relation_name is the Graph reverse accessor used to iterate existing nodes.
# Handlers are called as handler(new_graph, node, user=<acting user or None>,
# node_number=<the copy's badge number>, actor=<the SecretActor copying>) and author
# the new node with that user. A handler copying a PythonCode passes the actor to
# copy_python_code, which refuses code that declares secrets without secrets:USE.
# node_number is None for the types that show no badge (start, end, note), and when
# the caller wants the number minted from the target graph's counter.
# To add a new node type: write a copy_<name> function above and add one entry here.
NODE_COPY_HANDLERS: dict[NodeType, tuple[str, Callable]] = {
    NodeType.START_NODE: ("start_node_list", copy_start_node),
    NodeType.END_NODE: ("end_node", copy_end_node),
    NodeType.NOTE_NODE: ("graph_note_list", copy_graph_note),
    NodeType.FILE_EXTRACTOR_NODE: (
        "file_extractor_node_list",
        copy_file_extractor_node,
    ),
    NodeType.KEY_VALUE_NODE: (
        "key_value_node_list",
        copy_key_value_node,
    ),
    NodeType.AUDIO_TRANSCRIPTION_NODE: (
        "audio_transcription_node_list",
        copy_audio_transcription_node,
    ),
    NodeType.SUBGRAPH_NODE: ("subgraph_node_list", copy_subgraph_node),
    NodeType.PYTHON_NODE: ("python_node_list", copy_python_node),
    NodeType.WEBHOOK_TRIGGER_NODE: (
        "webhook_trigger_node_list",
        copy_webhook_trigger_node,
    ),
    NodeType.TELEGRAM_TRIGGER_NODE: (
        "telegram_trigger_node_list",
        copy_telegram_trigger_node,
    ),
    NodeType.SCHEDULE_TRIGGER_NODE: (
        "schedule_trigger_node_list",
        copy_schedule_trigger_node,
    ),
    NodeType.DECISION_TABLE_NODE: (
        "decision_table_node_list",
        copy_decision_table_node,
    ),
    NodeType.CLASSIFICATION_DECISION_TABLE_NODE: (
        "classification_decision_table_node_list",
        copy_classification_decision_table_node,
    ),
    NodeType.TASK_NODE: ("task_node_list", copy_task_node),
    NodeType.HUMAN_APPROVAL_NODE: ("human_approval_node_list", copy_human_approval_node),
    NodeType.AGENT_NODE: ("agent_node_list", copy_agent_node),
    NodeType.KNOWLEDGE_NODE: (
        "knowledge_node_list",
        copy_knowledge_node,
    ),
}
