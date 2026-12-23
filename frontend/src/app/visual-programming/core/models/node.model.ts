import { CustomPythonCode, NodeType } from '@shared/models';

import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import { ToolConfig } from '../../../features/tools/models/tool-config.model';
import { AgentNodeData } from './agent-node.model';
import { CdtExplanations, ClassificationDecisionTableData } from './classification-decision-table.model';
import { DecisionTableNode } from './decision-table.model';
import { HumanApprovalNodeData } from './human-approval-node.model';
import { KeyValueNodeData } from './key-value-node.model';
import { GetKnowledgeRetrieverNodeRequest } from './knowledge-retriever-node.model';
import { ViewPort } from './port.model';
import { ScheduleTriggerNodeData } from './schedule-trigger.model';
import { StorageGrants } from './storage-grants.model';
import { TaskNodeData } from './task-node.model';
import { TelegramTriggerNodeField } from './telegram-trigger.model';

export interface BaseNodeModel {
    id: string;
    /** Backend primary key — set on load, null for newly created nodes. */
    backendId: number | null;
    /**
     * Stable node identity, kept across save, reload, restore and replace-import.
     * Generated on the canvas for new, pasted and converted nodes and sent on create only.
     * Null only for nodes from old version snapshots that predate node uuids.
     */
    nodeUuid: string | null;
    position: { x: number; y: number };
    ports: ViewPort[] | null;
    node_name: string;
    size: {
        width: number;
        height: number;
    };
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    /** Unique incrementing number per graph, displayed as the #N badge. */
    nodeNumber?: number;
    isBlocked?: boolean;
    /**
     * What this node's code may do with the flow's attached files. At the root and not in `data` on purpose: python
     * and webhook `data` is sent as the code block, and panels rebuild `data` on every edit. `undefined` for a node
     * the server has not stored yet and for a type that has no granted code.
     */
    storageGrants?: StorageGrants;
}
export interface StartNodeData {
    initialState: Record<string, unknown>;
}

export interface StartNodeModel extends BaseNodeModel {
    type: NodeType.START;
    data: StartNodeData;
}
export interface PythonNodeModel extends BaseNodeModel {
    type: NodeType.PYTHON;
    data: CustomPythonCode;
    test_input: Record<string, string | number | boolean>;
}

export interface TaskNodeModel extends BaseNodeModel {
    type: NodeType.TASK;
    data: TaskNodeData;
}

export interface AgentNodeModel extends BaseNodeModel {
    type: NodeType.AGENT;
    data: AgentNodeData;
}
export interface ToolNodeModel extends BaseNodeModel {
    type: NodeType.TOOL;
    data: ToolConfig;
}

export interface DecisionTableNodeModel extends BaseNodeModel {
    type: NodeType.TABLE;
    data: {
        name: string;
        table: DecisionTableNode;
    };
}

export interface NoteLinkedRegion {
    x: number;
    y: number;
    width: number;
    height: number;
}

export interface GraphNoteModel extends BaseNodeModel {
    type: NodeType.NOTE;
    data: {
        content: string;
        backgroundColor?: string;
        fontSize?: number;
        linkedRegion?: NoteLinkedRegion;
    };
}

export interface FileExtractorNodeModel extends BaseNodeModel {
    type: NodeType.FILE_EXTRACTOR;
    data: unknown;
}

export interface AudioToTextNodeModel extends BaseNodeModel {
    type: NodeType.AUDIO_TO_TEXT;
    data: unknown;
}

export interface WebhookTriggerNodeModel extends BaseNodeModel {
    type: NodeType.WEBHOOK_TRIGGER;
    data: {
        /** Id of an existing webhook trigger (the panel's trigger select only ever yields an id). */
        webhook_trigger: number | null;
        python_code: CustomPythonCode;
        test_payload: Record<string, unknown>;
    };
}

export interface TelegramTriggerNodeModel extends BaseNodeModel {
    type: NodeType.TELEGRAM_TRIGGER;
    data: {
        telegram_bot_api_key_secret_id: number | null;
        /** Id of an existing webhook trigger (the panel's trigger select only ever yields an id). */
        webhook_trigger: number | null;
        fields: TelegramTriggerNodeField[];
        test_payload: Record<string, unknown>;
    };
}

export interface ScheduleTriggerNodeModel extends BaseNodeModel {
    type: NodeType.SCHEDULE_TRIGGER;
    data: ScheduleTriggerNodeData;
}

export interface ClassificationDecisionTableNodeModel extends BaseNodeModel {
    type: NodeType.CLASSIFICATION_TABLE;
    data: {
        name?: string;
        table: ClassificationDecisionTableData;
    };
    /**
     * Generated step explanations, persisted in the node's `metadata`.
     *
     * At the root and not inside `data` on purpose: the panel's `createUpdatedNode`
     * rebuilds `data` from the form on every edit, so anything kept there would be
     * dropped the first time a user touched the grid.
     */
    explanations?: CdtExplanations;
    /** Grants of the pre-code and the post-code slot; they replace `storageGrants`, which this node never uses. */
    preStorageGrants?: StorageGrants;
    postStorageGrants?: StorageGrants;
}

export interface EndNodeData {
    output_map: Record<string, unknown>;
}

export interface EndNodeModel extends BaseNodeModel {
    type: NodeType.END;
    data: EndNodeData;
}

export interface SubGraphNodeModel extends BaseNodeModel {
    type: NodeType.SUBGRAPH;
    data: GetGraphLightRequest;
    /** True: the subflow starts as its own session and the parent flow carries on without waiting for it. */
    separate_session: boolean;
}

export interface KnowledgeRetrieverNodeModel extends BaseNodeModel {
    type: NodeType.KNOWLEDGE_RETRIEVER;
    data: GetKnowledgeRetrieverNodeRequest;
}

export interface KeyValueNodeModel extends BaseNodeModel {
    type: NodeType.KEY_VALUE;
    data: KeyValueNodeData;
}

export interface HumanApprovalNodeModel extends BaseNodeModel {
    type: NodeType.HUMAN_APPROVAL;
    data: HumanApprovalNodeData;
}

export type NodeModel =
    | AgentNodeModel
    | TaskNodeModel
    | ToolNodeModel
    | PythonNodeModel
    | StartNodeModel
    | DecisionTableNodeModel
    | GraphNoteModel
    | FileExtractorNodeModel
    | AudioToTextNodeModel
    | SubGraphNodeModel
    | WebhookTriggerNodeModel
    | TelegramTriggerNodeModel
    | ScheduleTriggerNodeModel
    | ClassificationDecisionTableNodeModel
    | KnowledgeRetrieverNodeModel
    | KeyValueNodeModel
    | HumanApprovalNodeModel
    | EndNodeModel;
