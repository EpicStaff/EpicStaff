import { NodeType } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { AgentNodeTaskUi } from '../models/agent-node.model';
import { AgentNodeModel, NodeModel } from '../models/node.model';

/**
 * Task ids belong to the source node's rows: sent with a copy of an agent node (paste, extract to subflow), a
 * task's context would link to the source's tasks, the save would never give the copy's tasks their own ids,
 * and the backend refuses them outright for a node it creates. So each task loses its id and gets a fresh
 * temp id, and context refs point at the new temp ids; a ref that names no task of this node is dropped.
 * Mutates `data`: pass a clone.
 */
export function resetAgentTaskIds(type: NodeType, data: NodeModel['data'] | null): void {
    if (type !== NodeType.AGENT || !data) return;

    const agentData = data as AgentNodeModel['data'];
    if (!Array.isArray(agentData.tasks)) return;

    const newTempIdByOldId = new Map<number, string>();
    const newTempIdByOldTempId = new Map<string, string>();
    const tasks: AgentNodeTaskUi[] = agentData.tasks.map((task) => {
        const tempId = generateUuid();
        if (task.id != null) newTempIdByOldId.set(task.id, tempId);
        newTempIdByOldTempId.set(task.tempId, tempId);
        return { ...task, id: undefined, tempId };
    });

    agentData.tasks = tasks.map((task) => ({
        ...task,
        contextRefs: (task.contextRefs ?? [])
            .map((ref) => ({
                tempId: ref.id != null ? newTempIdByOldId.get(ref.id) : newTempIdByOldTempId.get(ref.tempId ?? ''),
            }))
            .filter((ref) => ref.tempId != null),
    }));
}
