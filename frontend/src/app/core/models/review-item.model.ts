import { NodeType } from '@shared/models';
import { Observable } from 'rxjs';

import { ImportResult } from './import-result.model';

export interface RawFlowNode {
    /** The node's id in the import file; `null` when the file has none. */
    id: number | null;
    name: string;
    node_type: string;
}

export type FlowNodesByFile = Record<string, RawFlowNode[]>;

/**
 * A node's id in an import file, as both the file reader and the inspect response must read it: only an
 * integer counts (the backend sends `node_id: null` for anything else), so both sides fall back to the name.
 */
export function toFileNodeId(value: unknown): number | null {
    return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

/**
 * Python code as an import file carries it.
 *
 * `libraries` is what older export files hold. Libraries live only on the venv
 * now; newer exports carry the venv instead (as `venv`, with the venv itself as
 * its own entry). For an older file the import review still shows a library list
 * that importing will not restore.
 */
export interface ReviewPythonCode {
    code: string;
    entrypoint: string;
    libraries: string;
    global_kwargs: Record<string, unknown>;
}

/** A decision-table expression, manipulation or condition; it runs as Python in the sandbox. */
export interface ReviewExpression {
    label: string;
    code: string;
}

export interface PythonCodeToolReviewItem {
    kind: 'python_code_tool';
    name: string;
    description: string | null;
    python_code: ReviewPythonCode;
    variables: unknown[];
    use_storage: boolean;
}

export interface McpToolReviewItem {
    kind: 'mcp_tool';
    name: string;
    transport: string;
}

export interface FlowNodeReviewItem {
    kind: 'flow_node';
    flow_name: string;
    /** The node's id in the import file (backend inspect `_project_flow_nodes`); `null` when the file has none. */
    node_id: number | null;
    node_name: string | null;
    node_type: string;
    python_code?: ReviewPythonCode;
    pre_python_code?: ReviewPythonCode;
    post_python_code?: ReviewPythonCode;
    expressions?: ReviewExpression[];
}

/**
 * An LLM or embedding config that sends its requests, and the org secrets it names, somewhere the file decides.
 * `file_index` is the config's position in the file's list of its entity type; the backend lists only configs with
 * a destination or secrets, so rows are matched by it, never by order.
 */
export interface ModelConfigReviewItem {
    kind: 'llm_config' | 'embedding_config';
    file_index: number;
    name: string | null;
    provider_name: string | null;
    /** `null` when the file does not carry the model the config refers to. */
    model_name: string | null;
    /** The model name is a URL; LiteLLM may send the request there. */
    model_is_url: boolean;
    connection: Record<string, string>;
    secret_names: string[];
}

/** An OpenAI realtime config whose `base_url` gets any API key attached to it after import. */
export interface OpenAIRealtimeConfigReviewItem {
    kind: 'openai_realtime_config';
    file_index: number;
    name: string | null;
    model_name: string | null;
    base_url: string;
}

export type ReviewItem =
    | PythonCodeToolReviewItem
    | McpToolReviewItem
    | FlowNodeReviewItem
    | ModelConfigReviewItem
    | OpenAIRealtimeConfigReviewItem;

export interface InspectResult {
    review_items: ReviewItem[];
}

/** An import after its inspection: imported straight away, or waiting for the user to review the code it carries. */
export type InspectedImport =
    | { kind: 'imported'; result: ImportResult | null }
    | { kind: 'review'; reviewItems: ReviewItem[] };

export function hasReviewableItems(reviewItems: ReviewItem[]): boolean {
    return reviewItems.length > 0;
}

export interface ImportReviewDialogData {
    importResult: ImportResult;
    reviewItems?: ReviewItem[];
    allFlowNodes?: FlowNodesByFile;
    importFn: () => Observable<unknown>;
}

export type ImportReviewDialogCloseResult = { action: 'cancel' } | { action: 'imported'; result: unknown };

const BACKEND_NODE_TYPE_MAP: Record<string, NodeType> = {
    PythonNode: NodeType.PYTHON,
    ClassificationDecisionTableNode: NodeType.CLASSIFICATION_TABLE,
    WebhookTriggerNode: NodeType.WEBHOOK_TRIGGER,
    TelegramTriggerNode: NodeType.TELEGRAM_TRIGGER,
    AgentNode: NodeType.AGENT,
    TaskNode: NodeType.TASK,
    SubgraphNode: NodeType.SUBGRAPH,
    StartNode: NodeType.START,
    EndNode: NodeType.END,
    FileExtractorNode: NodeType.FILE_EXTRACTOR,
    AudioTranscriptionNode: NodeType.AUDIO_TO_TEXT,
    ScheduleTriggerNode: NodeType.SCHEDULE_TRIGGER,
    DecisionTableNode: NodeType.TABLE,
    GraphNote: NodeType.NOTE,
    KeyValueNode: NodeType.KEY_VALUE,
    HumanApprovalNode: NodeType.HUMAN_APPROVAL,
};

export function mapBackendNodeType(backendType: string): NodeType | null {
    return BACKEND_NODE_TYPE_MAP[backendType] ?? null;
}
