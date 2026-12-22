export interface ImportResultItem {
    id: number | string;
    name: string;
}

export interface FlowImportResultItem extends ImportResultItem {
    description?: string | null;
    time_to_live?: number | null;
    persistent_variables?: boolean | null;
}

export interface ProjectImportResultItem extends ImportResultItem {
    description?: string | null;
    process?: string | null;
    memory?: boolean | null;
    max_rpm?: number | null;
    planning?: boolean | null;
}

export interface AgentImportResultItem extends ImportResultItem {
    goal?: string | null;
    backstory?: string | null;
    max_iter?: number | null;
    memory?: boolean | null;
    allow_delegation?: boolean | null;
    allow_code_execution?: boolean | null;
}

export interface LLMModelImportResultItem extends ImportResultItem {
    provider_name?: string | null;
    predefined?: boolean | null;
    is_custom?: boolean | null;
    description?: string | null;
}

export interface LLMConfigImportResultItem extends ImportResultItem {
    custom_name?: string | null;
    temperature?: number | null;
    max_tokens?: number | null;
    timeout?: number | null;
}

export interface PythonCodeToolImportResultItem extends ImportResultItem {
    description?: string | null;
}

export interface MCPToolImportResultItem extends ImportResultItem {
    description?: string | null;
    transport?: string | null;
}

export interface EntityTypeResult<T extends ImportResultItem = ImportResultItem> {
    total: number;
    created: {
        count: number;
        items: T[];
    };
    reused: {
        count: number;
        items: T[];
    };
}

/** A file entry the import left out, because its feature is off on this server (voice configs without voice). */
export interface SkippedImportEntry {
    entity_type: string;
    /** The entry's id in the file; the file is untrusted, so it may be missing. */
    entity_id: number | string | null;
    name: string | null;
}

/** Why the import could not bind a secret name the imported code reads. */
export type MissingImportSecretReason = 'not_found' | 'in_recycle_bin' | 'invalid_name' | 'not_referenceable';

/** A secret name the imported code reads that the import left unbound. */
export interface MissingImportSecret {
    entity_type: string;
    /** The name of the node or tool whose code reads the secret; the file is untrusted, so it may be missing. */
    name: string | null;
    field: string;
    secret_name: string;
    reason: MissingImportSecretReason;
}

export interface ImportResult {
    Flow?: EntityTypeResult<FlowImportResultItem>;
    Project?: EntityTypeResult<ProjectImportResultItem>;
    Agent?: EntityTypeResult<AgentImportResultItem>;
    LLMModel?: EntityTypeResult<LLMModelImportResultItem>;
    LLMConfig?: EntityTypeResult<LLMConfigImportResultItem>;
    PythonCodeTool?: EntityTypeResult<PythonCodeToolImportResultItem>;
    MCPTool?: EntityTypeResult<MCPToolImportResultItem>;
    /**
     * The secrets the imported code reads: `created` the ones the import created with a placeholder value, `reused`
     * the live ones it bound. Absent when the import neither created nor bound a secret.
     */
    Secret?: EntityTypeResult;
    /** Not an entity type: read the entity types through {@link importEntityResults} / {@link importEntityResult}. */
    skipped?: SkippedImportEntry[];
    /** Not an entity type, as `skipped`. */
    missing_secrets?: MissingImportSecret[];
    [entityType: string]: EntityTypeResult | SkippedImportEntry[] | MissingImportSecret[] | undefined;
}

function isEntityTypeResult(value: ImportResult[string]): value is EntityTypeResult {
    return value !== undefined && !Array.isArray(value);
}

/**
 * The per-entity-type summaries of an import result, without the keys that are not entity types (`skipped`,
 * `missing_secrets`).
 */
export function importEntityResults(result: ImportResult): [string, EntityTypeResult][] {
    return Object.entries(result).filter((entry): entry is [string, EntityTypeResult] => isEntityTypeResult(entry[1]));
}

/** The summary of one entity type; undefined when the result has none, or the key is not an entity type. */
export function importEntityResult(result: ImportResult, entityType: string): EntityTypeResult | undefined {
    const value = result[entityType];
    return isEntityTypeResult(value) ? value : undefined;
}

export interface ImportFlowRequestOptions {
    preserveUuids: boolean;
    replaceExisting: boolean;
    importLabels: boolean;
}

export interface ImportResultDialogData {
    importResult: ImportResult;
}
