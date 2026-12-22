import { NODE_COLORS, NodeType } from '@shared/models';

import { AgentNodeData } from '../models/agent-node.model';
import { HumanApprovalNodeData } from '../models/human-approval-node.model';
import { KeyValueMode, KeyValueNodeData } from '../models/key-value-node.model';
import { TelegramTriggerNodeModel } from '../models/node.model';
import { ScheduleTriggerNodeData } from '../models/schedule-trigger.model';
import { TaskNodeData } from '../models/task-node.model';

/**
 * The End node output map assumed when a node has none (save payload, save comparable, version diff).
 * Not the map a new End node starts with (see `DEFAULT_NODE_DATA`).
 */
export const MISSING_END_OUTPUT_MAP: Readonly<Record<string, string>> = Object.freeze({ context: 'variables.context' });

/**
 * The Start node variables the Start dialog shows (and writes into the node on close) when a node has none. The version
 * diff counts empty variables as these. A new Start node starts with empty variables (`createStartNode`). Deep-frozen:
 * consumers read it, never change it.
 */
export const DEFAULT_INITIAL_STATE: Readonly<Record<string, unknown>> = Object.freeze({
    variables: Object.freeze({ context: null }),
    persistent_variables: Object.freeze({ user: Object.freeze([]), organization: Object.freeze([]) }),
});

/**
 * Whether Start node variables are set: a plain object with at least one key. Anything else (`{}`, `null`, an array)
 * the Start dialog shows as `DEFAULT_INITIAL_STATE`, and the version diff counts as it.
 */
export function isSetInitialState(state: unknown): state is Readonly<Record<string, unknown>> {
    return state !== null && typeof state === 'object' && !Array.isArray(state) && Object.keys(state).length > 0;
}

/** The Key-Value node mode when none is set. */
export const DEFAULT_KEY_VALUE_MODE: KeyValueMode = 'read';

export const DEFAULT_NODE_DATA: Partial<Record<NodeType, () => unknown>> = {
    [NodeType.AGENT]: (): AgentNodeData => ({
        name: 'Agent Node',
        agent_definition: null,
        surface_list: [],
        inline_surface: null,
        tasks: [],
    }),
    [NodeType.PYTHON]: () => ({
        name: 'Python Node',
        code: 'def main():\n    return\n',
        entrypoint: 'main',
    }),
    [NodeType.TASK]: (): TaskNodeData => ({
        name: 'Task Node',
        instructions: '',
        output_schema: {},
        output_schema_invalid: false,
        remember_output: false,
        agent_definition: null,
        surface_list: [],
        inline_surface: null,
    }),
    [NodeType.TABLE]: () => ({
        name: 'Decision Table',
        table: {
            graph: null,
            condition_groups: [
                {
                    group_name: 'Condition 1',
                    group_type: 'complex',
                    expression: null,
                    conditions: [],
                    manipulation: null,
                    next_node: null,
                    order: 1,
                    valid: false,
                },
            ],
            node_name: '',
            default_next_node: null,
            next_error_node: null,
        },
    }),
    [NodeType.CLASSIFICATION_TABLE]: () => ({
        table: {
            pre_computation_code: '',
            condition_groups: [],
            prompts: {},
            output_variables: [],
            route_variable_name: 'route_code',
            default_next_node: null,
            next_error_node: null,
            // `NodeFactoryService` turns on "Use Default" when the organization has a default.
            default_llm_config: null,
            use_default_llm_config: false,
        },
    }),
    [NodeType.NOTE]: () => ({
        content: 'Add your note here...',
        backgroundColor: NODE_COLORS[NodeType.NOTE],
    }),
    [NodeType.WEBHOOK_TRIGGER]: () => ({
        webhook_trigger: null,
        python_code: {
            name: 'Webhook trigger Node',
            code:
                '# Replace this comment with your implementation.\n' +
                '#\n' +
                '# Purpose   : <describe what this webhook handler should do with the incoming event>\n' +
                '# Inputs    : trigger_payload (dict) - payload from the webhook; **kwargs - additional domain variables\n' +
                '# Output    : <the domain variables this handler should update, and their new values>\n' +
                '# Libraries : list any pip packages this code needs in the Libraries field\n' +
                "# Secrets   : declare secrets in the Secrets field, then read them via get_secret('name')\n" +
                '#\n' +
                '# Required signature:\n' +
                '#   def main(trigger_payload: dict, **kwargs) -> ...:\n' +
                '#       ...\n' +
                "#       return ...  # updated values applied to the flow's domain variables\n",
            entrypoint: 'main',
        },
        test_payload: {},
    }),
    [NodeType.TELEGRAM_TRIGGER]: (): TelegramTriggerNodeModel['data'] => ({
        telegram_bot_api_key_secret_id: null,
        webhook_trigger: null,
        fields: [],
        test_payload: {},
    }),
    [NodeType.SCHEDULE_TRIGGER]: (): ScheduleTriggerNodeData => {
        const rawTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        return {
            isActive: false,
            runMode: 'once',
            startDateTime: '',
            intervalEvery: null,
            intervalUnit: null,
            weekdays: [],
            endType: 'never',
            endDateTime: null,
            maxRuns: null,
            currentRuns: 0,
            timezone: rawTz === 'Europe/Kiev' ? 'Europe/Kyiv' : rawTz,
        };
    },
    [NodeType.END]: () => ({
        output_map: { context: 'variables' },
    }),
    [NodeType.KNOWLEDGE_RETRIEVER]: () => ({
        source_collection: null,
        rag_type: null,
        query: '',
        search_method: null,
        search_configs: null,
        continue_on_search_error: false,
    }),
    [NodeType.KEY_VALUE]: (): KeyValueNodeData => ({
        key_value_table: null,
        mode: DEFAULT_KEY_VALUE_MODE,
        entries: [],
    }),
    [NodeType.HUMAN_APPROVAL]: (): HumanApprovalNodeData => ({
        message: '',
        approver_user_ids: [],
        approvers: [],
        response_type: 'boolean',
        choices: [],
        allow_multiple_choices: false,
        allow_other_answer: false,
        timeout_enabled: false,
        timeout_seconds: null,
    }),
};
