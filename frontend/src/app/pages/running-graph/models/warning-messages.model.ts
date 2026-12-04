/** A session warning with a structured body. `reason` is the human-readable text to show. */
interface SessionWarningBase {
    type: string;
    reason: string;
}

export interface KnowledgeCollectionWithoutSearchConfigWarning extends SessionWarningBase {
    type: 'knowledge_collection_without_search_config';
    node_id: number;
    node_name: string;
    node_type: string;
    collection_id: number;
    collection_name: string | null;
}

export interface KnowledgeRagOutdatedWarning extends SessionWarningBase {
    type: 'knowledge_rag_outdated';
    node_id: number;
    node_name: string;
    node_type: string;
    flow_id: number;
    flow_name: string | null;
    collection_id: number;
    collection_name: string | null;
    rag_type: 'naive' | 'graph';
    rag_id: number;
    outdated_reasons: Record<string, string>;
}

/** A warning type this client does not know yet: only `type` is guaranteed, `reason` may be missing. */
export interface UnknownSessionWarning {
    type: string;
    reason?: string;
    [key: string]: unknown;
}

// The union does not narrow by `type`: UnknownSessionWarning's index signature accepts any shape.
// The specific interfaces document the API contract; code needing more than `reason` must narrow with its own guard.
export type SessionWarning =
    | KnowledgeCollectionWithoutSearchConfigWarning
    | KnowledgeRagOutdatedWarning
    | UnknownSessionWarning;

/** Older rows and persistent-variable warnings are plain strings; newer warnings are objects. */
export type SessionWarningItem = string | SessionWarning;

export interface WarningMessages {
    /** A session that never stored a warning keeps the column default, an empty object, not a list. */
    messages: SessionWarningItem[] | Record<string, never>;
}
