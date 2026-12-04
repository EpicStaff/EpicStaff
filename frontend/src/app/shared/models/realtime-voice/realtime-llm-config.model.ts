export interface RealtimeModelConfig {
    id: number;
    custom_name: string;
    api_key_secret_id: number | null;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { api_key_secret_id?: string | null };
    realtime_model: number;
    provider_name?: string;
}

export interface CreateRealtimeModelConfigRequest {
    api_key_secret_id: number | null;
    realtime_model: number;
    custom_name: string;
}

export interface UpdateRealtimeModelConfigRequest {
    id: number;
    custom_name: string;
    api_key_secret_id?: number | null;
    realtime_model: number;
}
