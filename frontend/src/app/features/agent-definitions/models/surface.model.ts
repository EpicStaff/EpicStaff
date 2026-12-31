import { MachineFileAccessRow } from '@shared/components';
import { AuthorshipFields, GraphDriftSearchConfig, GraphGlobalSearchConfig } from '@shared/models';

export type ToolMode = 'allow' | 'deny';

export interface SurfaceSaveError {
    /** The surface whose save failed; null for a surface being created (the draft card). */
    surfaceId: number | null;
    tick: number;
    /** The backend's refusal of the surface's file access (a file action the saver lacks, too many single files). */
    fileAccessRefusal?: string | null;
}

/**
 * One connection of a python tool to a surface. A surface may connect one tool several times,
 * each with its own name, description and settings; a denied tool has none of them.
 */
export interface SurfacePythonTool {
    /** Absent on a connection that is not saved yet. */
    id?: number;
    python_tool: number;
    mode: ToolMode;
    /** The name the agent sees; empty means the tool's own. */
    name?: string;
    /** The description the agent sees; empty means the tool's own. */
    description?: string;
    /** Values of the tool's user-set variables; a string value may hold `epicstaff_secret(<name>)` markers. */
    settings?: Record<string, unknown>;
    /** Read only: the tool's name, given even when the reader can't see the tool. */
    reference_names?: { python_tool?: string | null };
}

export interface SurfaceMcpTool {
    mcp_tool: number;
    mode: ToolMode;
    /** Read only: the tool's name, given even when the reader can't see the tool. */
    reference_names?: { mcp_tool?: string | null };
}

/** One file access row of a surface; a row of a file the reader can't see has `storage_file: null`. */
export type SurfaceStorageItem = MachineFileAccessRow;

export interface SurfaceNaiveSearchConfig {
    search_limit: number;
    similarity_threshold: string | number;
    is_suggested?: boolean;
}

export interface SurfaceGraphBasicSearchConfig {
    prompt?: string | null;
    k: number;
    max_context_tokens: number;
    is_suggested?: boolean;
}

export interface SurfaceGraphLocalSearchConfig {
    prompt?: string | null;
    text_unit_prop: number;
    community_prop: number;
    conversation_history_max_turns: number;
    top_k_entities: number;
    top_k_relationships: number;
    max_context_tokens: number;
    is_suggested?: boolean;
}

export interface SurfaceKnowledge {
    collection: number;
    naive_search_config?: SurfaceNaiveSearchConfig | null;
    graph_basic_search_config?: SurfaceGraphBasicSearchConfig | null;
    graph_local_search_config?: SurfaceGraphLocalSearchConfig | null;
    graph_global_search_config?: GraphGlobalSearchConfig | null;
    graph_drift_search_config?: GraphDriftSearchConfig | null;
    /** Read only: the collection's name, given even when the reader can't see the collection. */
    reference_names?: { collection?: string | null };
}

export interface Surface extends AuthorshipFields {
    id: number;
    org: number;
    name: string;
    instructions: string;
    owner_agent: number | null;
    /** Ids of the surface's labels (`surface-labels/`). Always empty on an owned surface (the backend rejects them). */
    labels: number[];
    python_tools: SurfacePythonTool[];
    mcp_tools: SurfaceMcpTool[];
    storage_items: SurfaceStorageItem[];
    knowledge: SurfaceKnowledge[];
    created_at: string;
    updated_at: string;
}

export interface CreateSurfaceRequest {
    name: string;
    instructions?: string;
    owner_agent?: number | null;
    /** Omitted: the labels stay as they are. Shared surfaces only. */
    labels?: number[];
    python_tools?: SurfacePythonTool[];
    mcp_tools?: SurfaceMcpTool[];
    storage_items?: SurfaceStorageItem[];
    knowledge?: SurfaceKnowledge[];
}

export type PartialUpdateSurfaceRequest = Partial<CreateSurfaceRequest>;

export interface CombinedSurface {
    instructions: string;
    python_tools: SurfacePythonTool[];
    mcp_tools: SurfaceMcpTool[];
    storage_items: SurfaceStorageItem[];
    knowledge: SurfaceKnowledge[];
}
