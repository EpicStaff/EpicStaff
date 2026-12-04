// transcription.model.ts

export interface GetTranscriptionConfigRequest {
    id: number;
    custom_name: string;
    api_key_secret_id: number | null;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { api_key_secret_id?: string | null };
    realtime_transcription_model: number;
}

export interface CreateTranscriptionConfigRequest {
    custom_name: string;
    api_key_secret_id: number | null;
    realtime_transcription_model: number;
}

export interface UpdateTranscriptionConfigRequest {
    id: number;
    custom_name?: string;
    api_key_secret_id?: number | null;
    realtime_transcription_model?: number;
}

export interface EnhancedTranscriptionConfig extends GetTranscriptionConfigRequest {
    model_name: string;
}

export interface GetRealtimeTranscriptionModelRequest {
    id: number;
    name: string;
    provider: number;
    is_custom: boolean;
}

export interface CreateRealtimeTranscriptionModelRequest {
    name: string;
    provider: number;
}
