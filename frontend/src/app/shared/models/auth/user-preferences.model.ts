/** The personal settings of the signed-in user, grouped in sections. Each section is saved on its own. */

export type ChatSendKey = 'enter' | 'ctrl_enter';

export interface GeneralPreferences {
    /** IANA zone dates are shown in; `null` follows the browser. */
    readonly display_timezone: string | null;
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

/** How code editors show code, and the code new Python nodes start with. `null` means "use the app default". */
export interface CodePreferences {
    /** The code a new Python node starts with; it calls the template's `main` function. */
    readonly python_template: string | null;
    /** Font size of code editors (12–18); `null` keeps the editor's default. */
    readonly editor_font_size: number | null;
    readonly editor_word_wrap: boolean;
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
    readonly code: CodePreferences;
    readonly lists: ListPreferences;
}

export type PreferenceSection = keyof UserPreferences;

/** The same defaults the server applies; used until the profile arrives and for keys it does not send. */
export const DEFAULT_USER_PREFERENCES: UserPreferences = {
    general: {
        display_timezone: null,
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
    code: {
        python_template: null,
        editor_font_size: null,
        editor_word_wrap: true,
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
