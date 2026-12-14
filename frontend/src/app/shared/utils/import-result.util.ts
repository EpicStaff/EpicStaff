import { EntityTypeResult, ImportResult } from '../../core/models/import-result.model';

/** What an import did with one entity type; undefined for a type it did not touch and for the `warnings` list. */
export function getImportEntityResult(result: ImportResult, entityType: string): EntityTypeResult | undefined {
    const entry = result[entityType];
    return Array.isArray(entry) ? undefined : entry;
}

/** Every entity type of an import with what it did with it, without the `warnings` list. */
export function getImportEntityResults(result: ImportResult): [string, EntityTypeResult][] {
    return Object.keys(result).flatMap((entityType): [string, EntityTypeResult][] => {
        const entityResult = getImportEntityResult(result, entityType);
        return entityResult ? [[entityType, entityResult]] : [];
    });
}
