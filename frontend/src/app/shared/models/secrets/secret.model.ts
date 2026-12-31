import { AuthorFields } from '../authorship.model';
import { ActionCode } from '../role-based-access/permissions.model';

/** `readable` counts every flow and tool using the secret (one the user cannot view is still named); `hidden` the rest. */
export interface SecretUsageCount {
    readable: number;
    hidden: number;
}

export interface Secret extends AuthorFields {
    id: number;
    /** The caller's actions on this item; absent on an item built or created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    name: string;
    tail: string;
    metadata: Record<string, unknown> | null;
    org: number;
    created_at: string;
    updated_at: string;
    usage_count: SecretUsageCount;
    /** An import created the secret with a placeholder value, and nobody has changed the value since. */
    is_placeholder: boolean;
}

/** A secret in the recycle bin, as its bin list names it. Its links stay until it's purged. */
export interface BinnedSecret {
    id: number;
    name: string;
}

/** A secret picker option; fits the shared selects' `SelectItem`. */
export interface SecretSelectItem {
    name: string;
    value: number;
    tip?: string;
    /** `lock` on a selected secret the user may not use: shown, but not offered for picking. */
    icon?: string;
    disabled?: boolean;
}

export interface CreateSecretRequest {
    name: string;
    value: string;
    metadata?: Record<string, unknown>;
}

export interface SecretUsageNodeDto {
    /** The node's backend id; a node using the secret in two code fields arrives once per field, with the same id. */
    id: number;
    /** Display-only number that tells same-named nodes apart ("Name #N"); null for unnumbered node types. */
    node_number: number | null;
    name: string;
    node_type: string;
    code_field: string | null;
}

/** A flow the user cannot view comes by name only: `id` is null and `nodes` empty. */
export interface SecretUsageFlowItemDto {
    id: number | null;
    name: string;
    nodes: SecretUsageNodeDto[];
}

export type SecretUsageResourceType =
    | 'llm_config'
    | 'embedding_config'
    | 'decision_config'
    | 'mcp_tool'
    | 'python_code_tool'
    | 'twilio_channel'
    | 'webhook_trigger_auth'
    | 'openai_realtime_config'
    | 'openai_realtime_transcription_config'
    | 'elevenlabs_realtime_config'
    | 'gemini_realtime_config';

export interface SecretUsageNamedItemDto {
    /** The resource's id; one OpenAI voice config using the secret as both keys arrives twice, once per type. */
    id: number;
    name: string;
    type: SecretUsageResourceType;
}

export interface SecretUsageCategoryDto {
    key: 'flows' | 'tools' | 'llm_configs' | 'channels';
    items: SecretUsageFlowItemDto[] | SecretUsageNamedItemDto[];
}

export interface SecretUsageResponse {
    readable_total: number;
    hidden_total: number;
    categories: SecretUsageCategoryDto[];
}
