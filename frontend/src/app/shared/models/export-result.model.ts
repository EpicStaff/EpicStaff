export interface ExcludedExportEntity {
    type: string;
    count: number;
    names: string[];
}

/** One dependency an export job left out, as the job's result lists it. */
export interface ExcludedExportItem {
    entity_type: string;
    /** Null for an item the user cannot open; it is still named. */
    entity_id: number | null;
    name: string;
}
