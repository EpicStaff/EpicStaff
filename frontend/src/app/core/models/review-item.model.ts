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
    /** The org secrets the tool's code reads, by name, sorted. */
    secret_names?: string[];
}

/** A flow node's fields that hold Python code which can read org secrets. */
export type FlowNodeCodeField = 'python_code' | 'pre_python_code' | 'post_python_code';

export interface McpToolReviewItem {
    kind: 'mcp_tool';
    name: string;
    transport: string;
    /** The org secrets the import links to the tool, by name, sorted; empty when it names none. */
    secret_names: string[];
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
    /**
     * The org secrets the node's code reads, by name, sorted, per code field the node carries: `python_code` for a
     * Python or Webhook Trigger node, `pre_python_code` and `post_python_code` for a Classification Decision Table.
     * Empty for a node with expressions only.
     */
    secret_names?: Partial<Record<FlowNodeCodeField, string[]>>;
}

/**
 * A config that sends its requests, and the org secrets it names, somewhere the file decides. An ElevenLabs or Gemini
 * realtime config always calls its provider, so it has no connection values and is listed for its secrets only.
 * `file_index` is the config's position in the file's list of its entity type; the backend lists only configs with
 * a destination or secrets, so rows are matched by it, never by order.
 */
export interface ModelConfigReviewItem {
    kind:
        | 'llm_config'
        | 'embedding_config'
        | 'decision_config'
        | 'elevenlabs_realtime_config'
        | 'gemini_realtime_config';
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

/** An OpenAI realtime config whose `base_url` gets the secrets it names and any API key attached to it after import. */
export interface OpenAIRealtimeConfigReviewItem {
    kind: 'openai_realtime_config';
    file_index: number;
    name: string | null;
    model_name: string | null;
    /** `null` when the config calls OpenAI's own service. */
    base_url: string | null;
    secret_names: string[];
}

export type ConfigReviewItem = ModelConfigReviewItem | OpenAIRealtimeConfigReviewItem;

export type ReviewItem = PythonCodeToolReviewItem | McpToolReviewItem | FlowNodeReviewItem | ConfigReviewItem;

/** Keyed by kind, so that a config kind added to the union cannot be left out of the review. */
const CONFIG_REVIEW_KINDS: Record<ConfigReviewItem['kind'], true> = {
    llm_config: true,
    embedding_config: true,
    decision_config: true,
    openai_realtime_config: true,
    elevenlabs_realtime_config: true,
    gemini_realtime_config: true,
};

export function isConfigReviewItem(item: ReviewItem): item is ConfigReviewItem {
    return Object.hasOwn(CONFIG_REVIEW_KINDS, item.kind);
}

/**
 * What an import by the caller would do right now with a secret name the file holds, in its code or its settings: use
 * the live secret, create a placeholder for it, or leave the name without a secret for one of the reasons the import
 * reports. `bound` says only that the secret exists: a webhook trigger may still refuse its value.
 */
export type SecretOutcome = 'bound' | 'created' | 'not_found' | 'invalid_name' | 'not_referenceable';

/**
 * Each secret name the file's code or settings hold, with its {@link SecretOutcome}; a string, as a newer server may
 * send an outcome this frontend does not know yet.
 */
export type SecretOutcomes = Record<string, string>;

export interface InspectResult {
    review_items: ReviewItem[];
    /** Every secret name the file holds, read from the file alone, so it comes whatever the caller may see. */
    secret_names?: string[];
    /**
     * Every secret name the import would decide, from the file's code and settings, with what it would do with it;
     * `null` when the caller may not learn which secrets exist (no Read or no Use on Secrets).
     */
    secret_outcomes?: SecretOutcomes | null;
    /** Whether the import would create a placeholder for a name that has no secret. */
    creates_missing_secrets?: boolean;
}

/** What the inspection told about the secrets the file names, as the review dialog takes it. */
export interface InspectedSecrets {
    secretNames: string[];
    secretOutcomes: SecretOutcomes | null;
    createsMissingSecrets: boolean;
}

/** An inspection without the secrets keys tells nothing: no names, no outcomes, and no placeholders promised. */
export function inspectedSecrets(inspection: InspectResult): InspectedSecrets {
    return {
        secretNames: inspection.secret_names ?? [],
        secretOutcomes: inspection.secret_outcomes ?? null,
        createsMissingSecrets: inspection.creates_missing_secrets ?? false,
    };
}

/** An import after its inspection: imported straight away, or waiting for the user to review the code it carries. */
export type InspectedImport =
    | { kind: 'imported'; result: ImportResult | null }
    | { kind: 'review'; reviewItems: ReviewItem[]; secrets: InspectedSecrets };

export function hasReviewableItems(reviewItems: ReviewItem[]): boolean {
    return reviewItems.length > 0;
}

/** The review dialog's input: the file's preview, the code to review and what the inspection told about its secrets. */
export interface ImportReviewDialogData extends InspectedSecrets {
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
