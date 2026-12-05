export interface ToolConfig {
    id: number;
    name: string;
    configuration: Record<string, unknown>;
    tool: number;
    is_completed: boolean;
    toolName?: string;
    toolDescription?: string;
}

export interface GetToolUsage {
    agent_surface: UsageItem[];
    inline_surface: InlineUsageItem[];
    shared_surface: UsageItem[];
}

/** A surface using the tool. In `agent_surface`, an agent the user cannot view comes as its name with a null `id`. */
export interface UsageItem {
    id: number | null;
    name: string;
}

/** A node of a flow using the tool; a flow the user cannot view comes as its name, `id` and `node_id` null. */
export interface InlineUsageItem {
    id: number | null;
    name: string;
    node_id: number | null;
}

export interface GetBulkToolUsageItem {
    id: number;
    agent_surface_count: number;
    inline_surface_count: number;
    is_built_in: boolean;
    shared_surface_count: number;
}

export interface BulkDeleteToolsResponse {
    deleted: number;
    ids: number[];
}
