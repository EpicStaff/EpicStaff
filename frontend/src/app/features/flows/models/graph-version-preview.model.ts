import {
    AuthorshipFields,
    GraphBasicSearchConfig,
    GraphDriftSearchConfig,
    GraphGlobalSearchConfig,
    GraphLocalSearchConfig,
    GraphSearchMethod,
} from '@shared/models';

import { AgentNode } from '../../../visual-programming/core/models/agent-node.model';
import { GetAudioToTextNodeRequest } from '../../../visual-programming/core/models/audio-to-text.model';
import {
    CDTPythonCodeBlock,
    GetClassificationDecisionTableNodeRequest,
} from '../../../visual-programming/core/models/classification-decision-table-node.model';
import { GetDecisionTableNodeRequest } from '../../../visual-programming/core/models/decision-table-node.model';
import { Edge } from '../../../visual-programming/core/models/edge.model';
import { EndNode } from '../../../visual-programming/core/models/end-node.model';
import { GetFileExtractorNodeRequest } from '../../../visual-programming/core/models/file-extractor.model';
import { FlowFilePermission } from '../../../visual-programming/core/models/flow-files.model';
import { GraphNote } from '../../../visual-programming/core/models/graph-note.model';
import { GetHumanApprovalNodeRequest } from '../../../visual-programming/core/models/human-approval-node.model';
import { GetKeyValueNodeRequest } from '../../../visual-programming/core/models/key-value-node.model';
import { StartNode } from '../../../visual-programming/core/models/start-node.model';
import { SubGraphNode } from '../../../visual-programming/core/models/subgraph-node.model';
import { TaskNode } from '../../../visual-programming/core/models/task-node.model';
import { TelegramTriggerNodeField } from '../../../visual-programming/core/models/telegram-trigger.model';
import { ToolMode } from '../../agent-definitions/models/surface.model';
import { RestoreWarning } from './graph.model';

/**
 * Shape of `GET /graph-versions/{id}/preview/` — the version's stored export snapshot
 * (backend `GraphStrategy.export_entity`, converted to the current import version and
 * filtered of missing dependencies). Node rows come from the per-node import serializers:
 * `graph`, `created_at`, `updated_at` and the authorship fields are never present, nested
 * python code has no `id` and names its venv as `venv`.
 */

/** Every `node_type` the backend export emits (backend `NODE_RELATIONS`). */
export type SnapshotNodeType =
    | 'StartNode'
    | 'EndNode'
    | 'GraphNote'
    | 'PythonNode'
    | 'TaskNode'
    | 'AgentNode'
    | 'FileExtractorNode'
    | 'AudioTranscriptionNode'
    | 'SubgraphNode'
    | 'WebhookTriggerNode'
    | 'TelegramTriggerNode'
    | 'ScheduleTriggerNode'
    | 'DecisionTableNode'
    | 'ClassificationDecisionTableNode'
    | 'KnowledgeNode'
    | 'KeyValueNode'
    | 'HumanApprovalNode';

type ExcludedExportFields = 'graph' | 'created_at' | 'updated_at' | keyof AuthorshipFields;

/** The node's stable uuid. Absent on nodes of versions saved before node uuids that the backend could not stamp. */
interface SnapshotNodeIdentity {
    uuid?: string;
}

/** A node DTO as the export writes it: without the excluded fields, tagged with its `node_type`. */
type SnapshotNodeOf<TNodeType extends SnapshotNodeType, TNodeDto> = Omit<TNodeDto, ExcludedExportFields | 'uuid'> &
    SnapshotNodeIdentity & {
        node_type: TNodeType;
    };

interface SnapshotNodeBase<TNodeType extends SnapshotNodeType> extends SnapshotNodeIdentity {
    id: number;
    node_type: TNodeType;
    node_name: string;
    metadata: Record<string, unknown>;
    /** The node's number in the source graph; the numbers may have gaps. */
    node_number: number | null;
}

export interface SnapshotPythonCode {
    code: string;
    /** Space-separated library list of a version saved before venvs; not read (see `toLivePythonCode`). */
    libraries?: string;
    /** Id of the venv the code runs in; absent in versions saved before venvs. */
    venv?: number | null;
    entrypoint: string;
    global_kwargs?: Record<string, unknown>;
    /** Seconds; absent in versions saved before code had an execution timeout. */
    execution_timeout?: number;
    /** The secret names the code reads; only newer versions carry it, and the diff reads the declarations elsewhere. */
    secret_names?: string[];
}

export type SnapshotStartNode = SnapshotNodeOf<'StartNode', StartNode>;

export type SnapshotEndNode = SnapshotNodeOf<'EndNode', EndNode>;

export type SnapshotGraphNote = SnapshotNodeOf<'GraphNote', GraphNote>;

/** `inline_surface` as the export writes it (backend `serialize_inline_surface`), not the live shape. */
export interface SnapshotInlineSurface {
    instructions: string;
    tools: {
        // A version saved before connections had a name, description and settings has none of them.
        PythonCodeTool?: {
            python_tool_id: number | null;
            mode: ToolMode;
            name?: string;
            description?: string;
            settings?: Record<string, unknown>;
        }[];
        MCPTool?: { mcp_tool_id: number | null; mode: ToolMode }[];
    };
}

export type SnapshotTaskNode = SnapshotNodeOf<'TaskNode', Omit<TaskNode, 'inline_surface'>> & {
    inline_surface: SnapshotInlineSurface | null;
};

export type SnapshotAgentNode = SnapshotNodeOf<'AgentNode', Omit<AgentNode, 'inline_surface'>> & {
    inline_surface: SnapshotInlineSurface | null;
};

export type SnapshotFileExtractorNode = SnapshotNodeOf<'FileExtractorNode', GetFileExtractorNodeRequest>;

export type SnapshotAudioTranscriptionNode = SnapshotNodeOf<'AudioTranscriptionNode', GetAudioToTextNodeRequest>;

export type SnapshotSubgraphNode = SnapshotNodeOf<'SubgraphNode', Omit<SubGraphNode, 'subgraph_detail'>>;

export type SnapshotDecisionTableNode = SnapshotNodeOf<'DecisionTableNode', GetDecisionTableNodeRequest>;

export interface SnapshotPythonNode extends SnapshotNodeBase<'PythonNode'> {
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    test_input: Record<string, string | number | boolean>;
    python_code: SnapshotPythonCode;
    /** Ids of the picked Flow files; `null` for a file the reader can't see. Absent in an older version. */
    graph_storage_file_permissions?: (number | null)[];
}

export interface SnapshotWebhookTriggerNode extends SnapshotNodeBase<'WebhookTriggerNode'> {
    /** The trigger's id (the live API nests the object); null when the backend nulled it. */
    webhook_trigger: number | null;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    python_code: SnapshotPythonCode;
    /** Absent in versions saved before test payloads existed. */
    test_payload?: Record<string, unknown>;
    /** Ids of the picked Flow files; `null` for a file the reader can't see. Absent in an older version. */
    graph_storage_file_permissions?: (number | null)[];
}

export interface SnapshotTelegramTriggerNode extends SnapshotNodeBase<'TelegramTriggerNode'> {
    /** The trigger's id (the live API nests the object); null when the backend nulled it. */
    webhook_trigger: number | null;
    fields: TelegramTriggerNodeField[];
    /** Absent in versions saved before test payloads existed. */
    test_payload?: Record<string, unknown>;
}

export interface SnapshotScheduleTriggerNode extends SnapshotNodeBase<'ScheduleTriggerNode'> {
    is_active: boolean;
    timezone: string;
    run_mode: string | null;
    start_date_time: string | null;
    every: number | null;
    unit: string | null;
    weekdays: string[] | null;
    end_type: string | null;
    end_date_time: string | null;
    max_runs: number | null;
    current_runs: number;
    next_run_date_time: string | null;
}

export type SnapshotClassificationPythonCode = Omit<CDTPythonCodeBlock, 'secret_ids' | 'secrets'> & {
    /** Space-separated library list of a version saved before venvs; not read. */
    libraries?: string;
};

export type SnapshotClassificationDecisionTableNode = SnapshotNodeOf<
    'ClassificationDecisionTableNode',
    Omit<GetClassificationDecisionTableNodeRequest, 'pre_python_code' | 'post_python_code'>
> & {
    pre_python_code: SnapshotClassificationPythonCode | null;
    post_python_code: SnapshotClassificationPythonCode | null;
};

export interface SnapshotNaiveSearchConfig {
    search_limit: number | null;
    /** A Django DecimalField, so the export writes it as a string, e.g. `"0.70"`. */
    similarity_threshold: string | null;
    is_suggested?: boolean;
}

export interface SnapshotKnowledgeNode extends SnapshotNodeBase<'KnowledgeNode'> {
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    source_collection: number | null;
    rag_type: 'naive' | 'graph' | null;
    rag_id: number | null;
    query: string;
    search_method: GraphSearchMethod | null;
    continue_on_search_error?: boolean;
    naive_search_config?: SnapshotNaiveSearchConfig | null;
    graph_basic_search_config?: GraphBasicSearchConfig | null;
    graph_local_search_config?: GraphLocalSearchConfig | null;
    graph_global_search_config?: GraphGlobalSearchConfig | null;
    graph_drift_search_config?: GraphDriftSearchConfig | null;
}

/**
 * The export keeps the table id and adds its name at export time, so a copy, import or restore
 * can re-bind the node to a table of the same name (backend `KeyValueTableService.resolve_reference`).
 */
export type SnapshotKeyValueNode = SnapshotNodeOf<'KeyValueNode', GetKeyValueNodeRequest> & {
    key_value_table_name: string | null;
};

/**
 * The export keeps member approvers as emails, not ids, because user ids differ between organizations (they map
 * back by email on import).
 */
export type SnapshotHumanApprovalNode = SnapshotNodeOf<
    'HumanApprovalNode',
    Omit<GetHumanApprovalNodeRequest, 'approver_user_ids' | 'approvers' | 'has_active_approvers'>
> & {
    /** `null` entries: the caller may not view members, so only the count is sent. */
    approver_member_emails?: (string | null)[];
};

/** One exported node row, discriminated on `node_type`. */
export type SnapshotNode =
    | SnapshotStartNode
    | SnapshotEndNode
    | SnapshotGraphNote
    | SnapshotPythonNode
    | SnapshotTaskNode
    | SnapshotAgentNode
    | SnapshotFileExtractorNode
    | SnapshotAudioTranscriptionNode
    | SnapshotSubgraphNode
    | SnapshotWebhookTriggerNode
    | SnapshotTelegramTriggerNode
    | SnapshotScheduleTriggerNode
    | SnapshotDecisionTableNode
    | SnapshotClassificationDecisionTableNode
    | SnapshotKnowledgeNode
    | SnapshotKeyValueNode
    | SnapshotHumanApprovalNode;

export type SnapshotEdge = Omit<Edge, ExcludedExportFields>;

/** Secret names declared per node, keyed by the snapshot node id, then by the python-code field name. */
export type SnapshotNodeSecretDeclarations = Record<string, Record<string, string[]>>;

export interface SnapshotSecretDeclarations {
    nodes?: SnapshotNodeSecretDeclarations;
    /** Telegram bot API key secret name, keyed by the snapshot node id. */
    telegram?: Record<string, string>;
}

/**
 * Whether the snapshot's node code declares any secret. Telegram bot tokens do not count: restoring them needs no
 * Secrets:Use. Every declared name counts, whether or not its secret still exists, matching the backend.
 */
export function snapshotDeclaresSecrets(snapshot: GraphVersionSnapshot): boolean {
    return Object.values(snapshot.secret_declarations?.nodes ?? {}).some((namesByCodeField) =>
        Object.values(namesByCodeField).some((names) => names.length > 0)
    );
}

export interface GraphVersionSnapshot {
    nodes: SnapshotNode[];
    edge_list?: SnapshotEdge[];
    metadata?: Record<string, unknown>;
    secret_declarations?: SnapshotSecretDeclarations;
    /** The flow's Flow files when the version was saved, as the live flow has them; absent in an older version. */
    storage_file_permissions?: FlowFilePermission[];
}

/**
 * Who created one node and who last edited it, as recorded when the version was saved. A user is null when
 * unknown or no longer a member of the flow's organization; the timestamps are kept either way.
 */
export interface SnapshotNodeAuthorship extends AuthorshipFields {
    created_at: string | null;
}

export interface PreviewGraphVersionResponse {
    snapshot: GraphVersionSnapshot;
    warnings: RestoreWarning[];
    /**
     * Keyed by the snapshot node id (`SnapshotNode.id`, as a string). Empty for versions saved before snapshots
     * recorded node authorship; a node missing from it has no recorded author or editor.
     */
    node_authorship: Record<string, SnapshotNodeAuthorship>;
    /**
     * Secret name → secret id, for the names the previewed nodes declared (`snapshot.secret_declarations`) that
     * still exist in the flow's organisation: what a restore re-links. A declared name missing here gets a
     * `secret_declaration_dropped` warning instead. The backend resolves them, so the preview needs no access
     * to the secrets list.
     */
    resolved_secrets: Record<string, number>;
}
