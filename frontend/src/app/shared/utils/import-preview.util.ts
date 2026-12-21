import { importEntityResults, ImportResult, ImportResultItem } from '../../core/models/import-result.model';

export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

export interface ImportFileEntity {
    id?: number | string;
    name?: string;
    role?: string;
    custom_name?: string;
    [field: string]: JsonValue | undefined;
}

export type ImportFileData = Record<string, ImportFileEntity[]>;

/**
 * The file field an entity type is named by, where it is not `name`. Mirrors the field a backend import/export
 * strategy's `get_preview_data` returns as `name` when that name is a single file field, so the review lists such an
 * entity under the name the import result will. Names composed from several fields are not mirrored.
 */
const ENTITY_NAME_KEY: Record<string, string> = {
    DecisionConfig: 'custom_name',
    ElevenLabsRealtimeConfig: 'custom_name',
    EmbeddingConfig: 'custom_name',
    GeminiRealtimeConfig: 'custom_name',
    LLMConfig: 'custom_name',
    OpenAIRealtimeConfig: 'custom_name',
    SourceCollection: 'collection_name',
    // The name older export files give decision model configs.
    SystemOneConfig: 'custom_name',
    WebhookTrigger: 'path',
};

const ENTITY_FILE_FIELDS: Record<string, string[]> = {
    Flow: ['description', 'time_to_live', 'persistent_variables'],
    LLMModel: ['provider_name', 'predefined', 'is_custom', 'description'],
    LLMConfig: ['custom_name', 'temperature', 'max_tokens', 'timeout'],
    PythonCodeTool: ['description'],
    MCPTool: ['description', 'transport'],
};

const SKIPPED_KEYS = new Set(['main_entity', 'version']);

/** The voice config entity types. A server with voice off leaves them out of an import. */
const REALTIME_CONFIG_ENTITY_TYPES: ReadonlySet<string> = new Set([
    'ElevenLabsRealtimeConfig',
    'GeminiRealtimeConfig',
    'OpenAIRealtimeConfig',
]);

/** The legacy CrewAI-era top-level entity types. The server no longer imports them, so the preview never lists them. */
const LEGACY_CREWAI_ENTITY_TYPES: ReadonlySet<string> = new Set(['Agent', 'Project', 'AgentTag', 'CrewTag']);

/** The legacy CrewAI-era flow node types. The server drops them from an import, so the review never lists them. */
export const LEGACY_CREWAI_NODE_TYPES: ReadonlySet<string> = new Set(['CrewNode']);

export interface PreviewImportOptions {
    /** Voice is on (`ConfigService.isRealtimeEnabled`); without it the preview leaves the voice configs out. */
    isRealtimeEnabled: boolean;
}

/**
 * A field of an entity in the file. Export version 6 keeps a config's settings (`temperature`, `max_tokens`, …) under
 * `parameters`; older files keep them flat, and both still import.
 */
function fileFieldValue(entity: ImportFileEntity, field: string): JsonValue | undefined {
    const value = entity[field];
    if (value !== undefined) return value;
    const parameters = entity['parameters'];
    if (parameters === null || typeof parameters !== 'object' || Array.isArray(parameters)) return undefined;
    return parameters[field];
}

/** What the import will create, read from the file before it is sent; lists only what the server will import. */
export function buildPreviewImportResult(fileData: ImportFileData, options: PreviewImportOptions): ImportResult {
    const result: ImportResult = {};

    for (const [entityType, entities] of Object.entries(fileData)) {
        if (SKIPPED_KEYS.has(entityType) || !Array.isArray(entities)) continue;
        if (LEGACY_CREWAI_ENTITY_TYPES.has(entityType)) continue;
        if (!options.isRealtimeEnabled && REALTIME_CONFIG_ENTITY_TYPES.has(entityType)) continue;

        const nameKey = ENTITY_NAME_KEY[entityType] ?? 'name';
        const extraFields = ENTITY_FILE_FIELDS[entityType] ?? [];

        const items: ImportResultItem[] = entities.map((entity, index) => {
            const extra: JsonObject = {};
            for (const field of extraFields) {
                const val = fileFieldValue(entity, field);
                if (val !== undefined) extra[field] = val;
            }
            return {
                id: entity.id ?? index,
                name: String(entity[nameKey] ?? entity['name'] ?? 'Untitled'),
                ...extra,
            };
        });

        result[entityType] = {
            total: items.length,
            created: { count: items.length, items },
            reused: { count: 0, items: [] },
        };
    }

    return result;
}

export function enrichImportResult(result: ImportResult, fileData: ImportFileData): ImportResult {
    // Starts from the whole result, so the keys that are not entity types (`skipped`) pass through unchanged.
    const enriched: ImportResult = { ...result };

    for (const [entityType, entityResult] of importEntityResults(result)) {
        const fields = ENTITY_FILE_FIELDS[entityType];
        const fileEntities: ImportFileEntity[] | undefined = fileData[entityType];

        if (!fields || !fileEntities) continue;

        const nameKey = ENTITY_NAME_KEY[entityType] ?? 'name';
        const lookupById = new Map<number | string, ImportFileEntity>();
        for (const e of fileEntities) {
            if (e.id !== undefined) lookupById.set(e.id, e);
        }
        const lookupByName = new Map<string, ImportFileEntity>(fileEntities.map((e) => [String(e[nameKey] ?? ''), e]));

        const enrichItems = (items: ImportResultItem[]) =>
            items.map((item) => {
                const baseName = item.name.replace(/\s*\(\d+\)$/, '').trim();
                const source = lookupById.get(item.id) ?? lookupByName.get(baseName);
                if (!source) return item;
                const extra: JsonObject = {};
                for (const field of fields) {
                    const val = fileFieldValue(source, field);
                    if (val !== undefined) extra[field] = val;
                }
                return { ...item, ...extra };
            });

        enriched[entityType] = {
            ...entityResult,
            created: { ...entityResult.created, items: enrichItems(entityResult.created.items) },
            reused: { ...entityResult.reused, items: enrichItems(entityResult.reused.items) },
        };
    }

    return enriched;
}
