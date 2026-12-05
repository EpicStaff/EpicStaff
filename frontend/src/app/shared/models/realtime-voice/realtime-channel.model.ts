import { AuthorshipFields } from '../authorship.model';

export interface TwilioChannel {
    channel: number;
    account_sid: string;
    auth_token_secret_id: number | null;
    phone_number: string | null;
    /** Read-only: the address Twilio calls for this channel; null while the server has no public base URL. */
    readonly voice_url: string | null;
    /** Read-only: why Twilio cannot reach `voice_url` (the same for every channel on this server); null when it can. */
    readonly voice_url_error: string | null;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { auth_token_secret_id?: string | null };
}

export interface RealtimeChannel extends AuthorshipFields {
    id: number;
    name: string;
    channel_type: 'twilio';
    token: string;
    /** Legacy staff destination. Read-only here — the UI writes realtime_agent_definition. */
    realtime_agent: number | null;
    realtime_agent_definition: number | null;
    is_enabled: boolean;
    twilio?: TwilioChannel;
    /** Read-only ISO 8601 creation time; null for channels created before it was recorded. Never sent back. */
    created_at: string | null;
}

export interface CreateRealtimeChannelRequest {
    name: string;
    channel_type: 'twilio';
    realtime_agent_definition?: number | null;
    is_enabled?: boolean;
}

export interface UpdateRealtimeChannelRequest {
    id: number;
    name?: string;
    realtime_agent_definition?: number | null;
    is_enabled?: boolean;
}

export interface CreateTwilioChannelRequest {
    channel: number;
    account_sid: string;
    auth_token_secret_id: number | null;
    phone_number?: string | null;
}

export interface UpdateTwilioChannelRequest {
    channel: number;
    account_sid?: string;
    auth_token_secret_id?: number | null;
    phone_number?: string | null;
}
