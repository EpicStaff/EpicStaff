import { ActionCode, AuthorshipFields } from '@shared/models';

export type AgentSurfacePlace = 'all' | 'flow' | 'chat' | 'realtime';

export const FLOW_CONTEXT_PLACES: readonly AgentSurfacePlace[] = ['all', 'flow'];

export interface AgentDefaultSurface {
    surface: number;
    place: AgentSurfacePlace;
}

export type AgentMetadata = Record<string, unknown>;

/** One named instruction document. List order = the order the agent reads them in. */
export interface AgentInstruction {
    name: string;
    content: string;
}

export interface AgentDefinition extends AuthorshipFields {
    id: number;
    /** The caller's actions on this item; absent on an item built or created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    org: number;
    name: string;
    description: string;
    /** Read-only: every `instruction_list` content joined by a blank line, compiled by the backend. */
    instructions: string;
    instruction_list: AgentInstruction[];
    /** Null while `use_default_llm_config` is set. */
    llm_config: number | null;
    /** The agent follows the organization's current default agent model instead of its own `llm_config`. */
    use_default_llm_config: boolean;
    /** Used only when the primary LLM is unavailable; never equal to `llm_config`, and null while there is no primary. */
    fallback_llm_config: number | null;
    agent_definition_realtime_config_id: number | null;
    has_realtime_definition: boolean;
    default_surfaces: AgentDefaultSurface[];
    /** Ids of the agent's labels (`agent-labels/`). */
    labels: number[];
    metadata: AgentMetadata;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
    default_temperature: number | null;
    max_tool_calls: number;
    tool_timeout: number;
    max_consecutive_failures: number;
    schema_max_retries: number;
    /** Read-only ISO 8601 creation time; null for agents created before it was recorded. Never sent back. */
    created_at: string | null;
}

export interface CreateAgentDefinitionRequest {
    name: string;
    instruction_list?: AgentInstruction[];
    description?: string;
    llm_config?: number | null;
    /** Set together with `llm_config: null`; the server rejects it while the organization has no default agent model. */
    use_default_llm_config?: boolean;
    fallback_llm_config?: number | null;
    default_surfaces?: AgentDefaultSurface[];
    /** Omitted: the labels stay as they are. */
    labels?: number[];
    metadata?: AgentMetadata;
    max_iter?: number;
    max_rpm?: number;
    max_execution_time?: number;
    max_retry_limit?: number;
    default_temperature?: number | null;
    max_tool_calls?: number;
    tool_timeout?: number;
    max_consecutive_failures?: number;
    schema_max_retries?: number;
}

export type PartialUpdateAgentDefinitionRequest = Partial<CreateAgentDefinitionRequest>;
