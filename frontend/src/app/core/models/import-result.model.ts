export interface ImportResultItem {
    id: number | string;
    name: string;
}

export interface FlowImportResultItem extends ImportResultItem {
    description?: string | null;
    time_to_live?: number | null;
    persistent_variables?: boolean | null;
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

/** Why the import left a file entry out. */
export type SkippedImportReason = 'disabled' | 'unsupported' | 'provider_unavailable';

/**
 * A file entry the import left out: `disabled` when its feature is off on this server (voice configs without voice),
 * `unsupported` when the server no longer imports that kind of entry (legacy CrewAI-era entities),
 * `provider_unavailable` when the server does not have the provider of the model, or of the config's model.
 */
export interface SkippedImportEntry {
    entity_type: string;
    /** The entry's id in the file; the file is untrusted, so it may be missing. */
    entity_id: number | string | null;
    name: string | null;
    reason: SkippedImportReason;
    /** Only with `provider_unavailable`; null when the file names no provider. */
    provider_name?: string | null;
}

/**
 * Why the import left a name the file holds, in its code or settings, without a secret. `unsuitable_value`: the secret
 * exists, but its value cannot authenticate the webhook trigger naming it.
 */
export type MissingImportSecretReason = 'not_found' | 'invalid_name' | 'not_referenceable' | 'unsuitable_value';

/** A secret name the file holds, in its code or settings, that the import left without a secret. */
export interface MissingImportSecret {
    entity_type: string;
    /**
     * The name of the node, tool, config or surface naming the secret, or the path of the webhook trigger; the file is
     * untrusted, so it may be missing.
     */
    name: string | null;
    field: string;
    secret_name: string;
    reason: MissingImportSecretReason;
}

export interface ImportResult {
    Flow?: EntityTypeResult<FlowImportResultItem>;
    LLMModel?: EntityTypeResult<LLMModelImportResultItem>;
    LLMConfig?: EntityTypeResult<LLMConfigImportResultItem>;
    PythonCodeTool?: EntityTypeResult<PythonCodeToolImportResultItem>;
    MCPTool?: EntityTypeResult<MCPToolImportResultItem>;
    /**
     * The secrets the file names: `created` the ones the import created with a placeholder value, `reused` the live
     * ones it found. Absent when there are neither.
     */
    Secret?: EntityTypeResult;
    /** Not an entity type: read the entity types through {@link importEntityResults} / {@link importEntityResult}. */
    skipped?: SkippedImportEntry[];
    /** Not an entity type, as `skipped`. */
    missing_secrets?: MissingImportSecret[];
    /** Not an entity type: what the import changed or dropped on the way (e.g. an approver who is not a member here), in words. */
    warnings?: string[];
    [entityType: string]: EntityTypeResult | SkippedImportEntry[] | MissingImportSecret[] | string[] | undefined;
}

function isEntityTypeResult(value: ImportResult[string]): value is EntityTypeResult {
    return value !== undefined && !Array.isArray(value);
}

/**
 * The per-entity-type summaries of an import result, without the keys that are not entity types (`skipped`,
 * `missing_secrets`, `warnings`).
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
