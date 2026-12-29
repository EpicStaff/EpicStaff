import { ExportFormat } from '../../../core/services/import-export.service';
import { AuditFilterNode } from './audit-filter.models';

export type AuditEventKind = 'session' | 'node' | 'event';
export type AuditEventStatus = 'completed' | 'failed';
export type AuditSessionRowStatus = AuditEventStatus | 'running';
export type AuditNodeType =
    | 'AGENT'
    | 'TASK'
    | 'PYTHON'
    | 'KNOWLEDGE'
    | 'FILE_EXTRACTOR'
    | 'AUDIO_TRANSCRIPTION'
    | 'DECISION_TABLE'
    | 'CLASSIFICATION_DECISION_TABLE'
    | 'KEY_VALUE'
    | 'HUMAN_APPROVAL'
    | 'END'
    | 'SCHEDULE_TRIGGER'
    | 'WEBHOOK_TRIGGER'
    | 'TELEGRAM_TRIGGER';

export interface AuditSessionEvent {
    id: string;
    parent_id: string;
    session_id: number;
    session_message_id: string | null;
    kind: AuditEventKind;
    status: AuditEventStatus | null;
    name: string;
    flow_name: string;
    started_by?: string;
    node_type: string;
    input: Record<string, unknown> | null;
    output: Record<string, unknown> | null;
    error: string | null;
    details: Record<string, unknown>;
    event_time: string;
    record_time: string | null;
    ord_id: number;
    filter_matched: boolean;
}

export interface AuditMatchScope {
    full_session_history?: boolean;
    ancestors?: boolean;
    children?: boolean;
    rows_before?: number;
}

export interface AuditSessionInitiator {
    kind: 'user' | 'api_key_user' | 'api_key_system' | 'trigger' | 'plugin' | 'unknown';
    trigger_type: string;
    trigger_node_name?: string;
    trigger_flow_name?: string;
    user_email?: string;
    api_key_name?: string;
    plugin_identifier?: string;
}

export interface SessionSearchRequest {
    query?: string;
    filters?: AuditFilterNode;
    match_scope?: AuditMatchScope;
    cursor?: string | null;
    size: number;
}

export interface SessionSearchResponse {
    items: AuditSessionEvent[];
    next_cursor: string | null;
    partial: boolean;
}

export interface AuditSessionRow {
    sessionId: number;
    identityId: string;
    name: string;
    flowName: string;
    status: AuditSessionRowStatus;
    startTime: string | null;
    endTime: string | null;
    durationMs: number | null;
    output: Record<string, unknown> | null;
    error: string | null;
    details: Record<string, unknown> | null;
    children: AuditSessionEvent[];
}

export interface AuditExportRequest {
    format: ExportFormat;
    filters?: AuditFilterNode;
    query?: string;
    match_scope?: AuditMatchScope;
    /** IANA zone the file writes its dates in, with their offset; `null` writes them as the auditor stores them. */
    time_zone?: string | null;
}
