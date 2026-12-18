import { AuthorshipFields } from '../authorship.model';
import { ActionCode } from '../role-based-access/permissions.model';

export interface GetMcpToolRequest extends AuthorshipFields {
    id: number;
    /** The caller's actions on this item; absent on an item built or created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    name: string;
    labels: number[];
    transport: string;
    tool_name: string;
    timeout?: number;
    auth_secret_id?: number | null;
    init_timeout?: number;
    org: number;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { auth_secret_id?: string | null };
    is_favorite: boolean;
    created_at: string;
    updated_at: string;
}

export interface CreateMcpToolRequest {
    name: string;
    labels?: number[];
    transport: string;
    tool_name: string;
    timeout?: number;
    auth_secret_id?: number | null;
    init_timeout?: number;
}

export interface UpdateMcpToolRequest {
    name?: string;
    labels?: number[];
    transport?: string;
    tool_name?: string;
    timeout?: number;
    auth_secret_id?: number | null;
    init_timeout?: number;
}
