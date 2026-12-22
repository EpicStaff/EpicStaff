import { NodeType } from '@shared/models';

import { PromptConfig } from '../../core/models/classification-decision-table.model';
import { NodeModel } from '../../core/models/node.model';
import { isValidOutputSchema } from './output-schema.validator';

export const presentMessages = (messages: (string | false)[]): string[] =>
    messages.filter((message): message is string => !!message);

/** CDT prompt schemas may legitimately be stored as a JSON string (legacy rows,
 *  CSV/JSON import, crew runtime `json.loads`) — parse before applying the object rule. */
function isValidCdtPromptSchema(schema: PromptConfig['output_schema']): boolean {
    if (schema == null) return true;
    if (typeof schema === 'string') {
        const trimmed = schema.trim();
        if (trimmed === '') return true;
        try {
            return isValidOutputSchema(JSON.parse(trimmed));
        } catch {
            return false;
        }
    }
    return isValidOutputSchema(schema);
}

/** What a task, agent or decision table node lacks for the flow save to go through; empty for any other node. */
export function missingNodeFields(node: NodeModel): string[] {
    switch (node.type) {
        case NodeType.TASK:
            return presentMessages([
                !node.node_name?.trim() && 'node name',
                node.data?.agent_definition == null && 'agent',
                !node.data?.instructions?.trim() && 'instructions',
                (node.data?.output_schema_invalid || !isValidOutputSchema(node.data?.output_schema)) &&
                    'a valid output schema',
            ]);
        case NodeType.AGENT: {
            const tasks = node.data?.tasks ?? [];
            const names = tasks.map((task) => (task.name ?? '').trim()).filter(Boolean);
            return presentMessages([
                !node.node_name?.trim() && 'node name',
                node.data?.agent_definition == null && 'agent',
                tasks.length === 0 && 'at least one task',
                names.length < tasks.length && 'a task name',
                new Set(names).size < names.length && 'unique task names',
                tasks.some((task) => !(task.instructions ?? '').trim()) && 'a task description',
                tasks.some((task) => task.output_schema_invalid || !isValidOutputSchema(task.output_schema)) &&
                    'a valid task output schema',
            ]);
        }
        case NodeType.CLASSIFICATION_TABLE: {
            const invalidKeys = Object.entries(node.data?.table?.prompts ?? {})
                .filter(([, cfg]) => cfg.output_schema_invalid || !isValidCdtPromptSchema(cfg.output_schema))
                .map(([key]) => key);
            if (invalidKeys.length === 0) return [];
            const detail = invalidKeys.length <= 3 ? invalidKeys.join(', ') : `${invalidKeys.length} prompts`;
            return [`a valid prompt output schema (${detail})`];
        }
        default:
            return [];
    }
}
