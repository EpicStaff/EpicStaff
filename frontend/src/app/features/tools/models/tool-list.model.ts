import { ActionCode } from '@shared/models';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ToolKind } from './tool-card.model';
import { ToolSortOrder, UsageBucket } from './tool-filter.model';

/** The most rows one `tool-list` page may hold (the server's `max_page_size`). */
export const TOOL_LIST_MAX_LIMIT = 1000;

/** One tool as `GET tool-list/` lists it: no code, MCP connection settings or full variables. */
export interface ToolListRow {
    kind: ToolKind;
    id: number;
    name: string;
    /** Always empty for MCP tools. */
    description: string;
    built_in: boolean;
    /** The active organization's labels on the tool. */
    labels: number[];
    built_in_labels: number[];
    /** A custom tool whose code reads secrets. */
    uses_secrets: boolean;
    /** The user's own actions on the tool; absent when the server sends none (the role decides then). */
    entity_actions_allowed?: ActionCode[];
    /** Why this user cannot copy the tool (a secret it uses they may not use); null when they can. */
    copy_blocked_reason: string | null;
    updated_at: string;
    usage: { agent_surface: number; shared_surface: number; inline_surface: number };
    /** The variables a surface connection sets (Python tools; empty for MCP), in the tool's `variables` shape. */
    setting_variables: unknown[];
}

export interface ToolListPage extends ApiGetRequest<ToolListRow> {
    /** Whether the organization has any tool at all, filters aside. */
    has_tools: boolean;
    /** Whether it has any tool that can be exported (not built-in), filters aside. */
    has_exportable_tools: boolean;
}

export type ToolListType = 'custom' | 'built-in' | 'mcp';

/** The list's filters and sort; empty values are not sent. */
export interface ToolListQuery {
    search: string;
    type: readonly ToolListType[];
    /** Any of these buckets, or `['unused']` alone. */
    usage: readonly (UsageBucket | 'unused')[];
    /** Every one of these labels (or a child of it). Never together with `unlabeled`. */
    labels: readonly number[];
    unlabeled: boolean;
    sort: ToolSortOrder;
}
