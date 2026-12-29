import { CustomPythonCode, NodeType } from '@shared/models';

import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import { ToolConfig } from '../../../features/tools/models/tool-config.model';
import { AgentNodeData } from './agent-node.model';
import { CdtExplanations, ClassificationDecisionTableData } from './classification-decision-table.model';
import { DecisionTableNode } from './decision-table.model';
import { FlowFilePickNames } from './flow-files.model';
import { HumanApprovalNodeData } from './human-approval-node.model';
import { KeyValueNodeData } from './key-value-node.model';
import { GetKnowledgeRetrieverNodeRequest } from './knowledge-retriever-node.model';
import { ViewPort } from './port.model';
import { ScheduleTriggerNodeData } from './schedule-trigger.model';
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
     * The node's picks (python, webhook trigger, file extractor, audio to text): ids of the storage files whose Flow
     * files rows it uses. At the root and not in `data` on purpose: python and webhook `data` is sent as the code
     * block, and panels rebuild `data` on every edit. A pick of a file the user can't see is `null` and is sent back as
     * it is. `undefined` for a version without picks (a save then leaves them out) and for a type without them.
     */
    graphStorageFilePermissions?: (number | null)[];
    /**
     * The names of the node's picked files, from the backend's `reference_names` of its pick fields; a hidden pick is
     * shown by its name from here. Read only, never sent. `undefined` for a node not loaded from the backend.
     */
    storageFilePickNames?: FlowFilePickNames;
    /**
     * The backend's `reference_names` of the node: the name of each item a single reference field points at, by
     * field (`agent_definition`, `subgraph`, `source_collection`, `telegram_bot_api_key_secret_id`), also for an item
     * the user can't see; `null` for an item that no longer exists. Read only, never sent: an unchanged reference is
     * saved as its id. `undefined` for a node not loaded from the backend.
     */
    referenceNames?: Readonly<Record<string, string | null>>;
}
export interface StartNodeData {
    initialState: Record<string, unknown>;
}

export interface StartNodeModel extends BaseNodeModel {
    type: NodeType.START;
    data: StartNodeData;
}
/** Python code as a node keeps it: a secret the user can't see stays in `secret_ids` as `null`, so it locks the code. */
export type NodePythonCode = Omit<CustomPythonCode, 'secret_ids'> & { secret_ids?: (number | null)[] };

export interface PythonNodeModel extends BaseNodeModel {
    type: NodeType.PYTHON;
    data: NodePythonCode;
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
        python_code: NodePythonCode;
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
    /** The picks of the pre code and of the post code; this node never uses `graphStorageFilePermissions`. */
    preGraphStorageFilePermissions?: (number | null)[];
    postGraphStorageFilePermissions?: (number | null)[];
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
