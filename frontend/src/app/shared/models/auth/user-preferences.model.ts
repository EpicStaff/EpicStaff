/** The personal settings of the signed-in user, grouped in sections. Each section is saved on its own. */

export type ChatSendKey = 'enter' | 'ctrl_enter';

export interface GeneralPreferences {
    /** IANA zone dates are shown in; `null` follows the browser. */
    readonly display_timezone: string | null;
    /** IANA zone new schedule triggers open with; `null` follows the browser. */
    readonly default_timezone: string | null;
    /** `enter`: Enter sends, Shift+Enter adds a line. `ctrl_enter`: Ctrl+Enter sends, Enter adds a line. */
    readonly chat_send_key: ChatSendKey;
}

export type FlowEdgeStyle = 'orthogonal' | 'adaptive-curve';

/** What the flow editor shows when a flow opens: the whole flow, or the viewport the user left. */
export type FlowOnOpen = 'fit' | 'restore';

export interface FlowEditorPreferences {
    readonly arrow_colors: boolean;
    readonly show_inputs_outputs: boolean;
    readonly edge_style: FlowEdgeStyle;
    readonly always_show_node_numbers: boolean;
    readonly highlight_unused_nodes: boolean;
    readonly show_minimap: boolean;
    readonly on_open: FlowOnOpen;
}

/** Org-scoped object ids, one per org: `{"<org_id>": <object_id>}`. A `null` entry clears that org's id in a PATCH. */
export type OrgKeyedId = Readonly<Record<string, number | null>>;

/** What new agents and new LLM configs start with. `null` means "use the app default". */
export interface AiDefaults {
    /** The LLM config a new agent starts with, per org. */
    readonly agent_llm_config_id: OrgKeyedId;
    /** The fallback LLM config a new agent starts with, per org. */
    readonly agent_fallback_llm_config_id: OrgKeyedId;
    readonly temperature: number | null;
    readonly max_tokens: number | null;
    readonly top_p: number | null;
    /** Seconds a new LLM config waits for an answer. */
    readonly timeout: number | null;
}

/** The limits a new agent starts with. `null` means "use the app default". */
export interface AgentDefaults {
    readonly max_iter: number | null;
    /** Seconds. */
    readonly max_execution_time: number | null;
    readonly max_tool_calls: number | null;
    /** Seconds. */
    readonly tool_timeout: number | null;
    readonly max_retry_limit: number | null;
}

/** The chunking strategies every file type can be split with, so only these can be a default. */
export type ChunkStrategyPreference = 'token' | 'character';

/** What new naive RAGs and knowledge searches start with. `null` means "use the app default". */
export interface KnowledgeDefaults {
    readonly chunk_strategy: ChunkStrategyPreference | null;
    readonly chunk_size: number | null;
    /** At most half of the chunk size in effect; the server checks it only when document configs are created. */
    readonly chunk_overlap: number | null;
    /** The most chunks a naive RAG search returns. */
    readonly search_limit: number | null;
    /** From 0 to 1. */
    readonly similarity_threshold: number | null;
    /** The embedder a new RAG is created with, per org. */
    readonly embedder_id: OrgKeyedId;
}

/**
 * The chunk settings document configs are created with: a new RAG's, or those "Re-include Files" adds. A missing one
 * takes the server default; the overlap must be at most half of the size in effect.
 */
export interface NewChunkSettings {
    chunk_strategy?: ChunkStrategyPreference;
    chunk_size?: number;
    chunk_overlap?: number;
}

/** The providers an agent can speak through. */
export type VoiceProvider = 'openai' | 'elevenlabs' | 'gemini';

/** What an agent's new voice (realtime) settings start with. `null` means "use the app default". */
export interface VoiceDefaults {
    readonly provider: VoiceProvider | null;
    /**
     * A voice per provider; a provider left out takes the app default. A save replaces the whole object, so a change
     * sends every voice the user keeps.
     */
    readonly voice_by_provider: Readonly<Partial<Record<VoiceProvider, string>>>;
    /** A lowercase ISO-639-1 code. */
    readonly language: string | null;
    /** The phrase that stops the agent speaking. */
    readonly stop_prompt: string | null;
}

/**
 * What new Python nodes and new MCP tools start with, and how code editors show code. `null` means "use the app
 * default".
 */
export interface CodeDefaults {
    /** The code a new Python node starts with; it calls the template's `main` function. */
    readonly python_template: string | null;
    /** Seconds a new MCP tool waits for the answer to a request. */
    readonly mcp_timeout: number | null;
    /** Seconds a new MCP tool waits for its server session to start. */
    readonly mcp_init_timeout: number | null;
    /** Font size of code editors (12–18); `null` keeps the editor's default. */
    readonly editor_font_size: number | null;
    readonly editor_word_wrap: boolean;
    readonly editor_minimap: boolean;
}

/** How lists open for the user. `null` means "use the app default". */
export interface ListPreferences {
    /** Rows per page of the audit and session tables (10–100, step 10); `null` keeps each table's own default. */
    readonly page_size: number | null;
    /** The filter preset each list opens with, per organization. Only the user's own presets (and shared audit ones). */
    readonly flow_preset_id: OrgKeyedId;
    readonly tool_preset_id: OrgKeyedId;
    readonly audit_sessions_preset_id: OrgKeyedId;
    readonly audit_user_actions_preset_id: OrgKeyedId;
}

/** The effective preferences: the server's defaults merged with what the user stored. */
export interface UserPreferences {
    readonly general: GeneralPreferences;
    readonly flow_editor: FlowEditorPreferences;
    readonly ai: AiDefaults;
    readonly agents: AgentDefaults;
    readonly knowledge: KnowledgeDefaults;
    readonly voice: VoiceDefaults;
    readonly code: CodeDefaults;
    readonly lists: ListPreferences;
}

export type PreferenceSection = keyof UserPreferences;

/** The same defaults the server applies; used until the profile arrives and for keys it does not send. */
export const DEFAULT_USER_PREFERENCES: UserPreferences = {
    general: {
        display_timezone: null,
        default_timezone: null,
        chat_send_key: 'enter',
    },
    flow_editor: {
        arrow_colors: true,
        show_inputs_outputs: false,
        edge_style: 'orthogonal',
        always_show_node_numbers: false,
        highlight_unused_nodes: false,
        show_minimap: true,
        on_open: 'fit',
    },
    ai: {
        agent_llm_config_id: {},
        agent_fallback_llm_config_id: {},
        temperature: null,
        max_tokens: null,
        top_p: null,
        timeout: null,
    },
    agents: {
        max_iter: null,
        max_execution_time: null,
        max_tool_calls: null,
        tool_timeout: null,
        max_retry_limit: null,
    },
    knowledge: {
        chunk_strategy: null,
        chunk_size: null,
        chunk_overlap: null,
        search_limit: null,
        similarity_threshold: null,
        embedder_id: {},
    },
    voice: {
        provider: null,
        voice_by_provider: {},
        language: null,
        stop_prompt: null,
    },
    code: {
        python_template: null,
        mcp_timeout: null,
        mcp_init_timeout: null,
        editor_font_size: null,
        editor_word_wrap: true,
        editor_minimap: false,
    },
    lists: {
        page_size: null,
        flow_preset_id: {},
        tool_preset_id: {},
        audit_sessions_preset_id: {},
        audit_user_actions_preset_id: {},
    },
};

/** The id `ids` holds for `orgId`: `null` when it holds none, or when no org is active. */
export function idInOrg(ids: OrgKeyedId, orgId: number | null): number | null {
    return orgId === null ? null : (ids[String(orgId)] ?? null);
}
