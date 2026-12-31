import { AuthorshipFields } from '../authorship.model';

export interface OpenAIRealtimeConfig extends AuthorshipFields {
    id: number;
    custom_name: string;
    api_key_secret_id: number | null;
    model_name: string;
    base_url: string | null;
    transcription_model_name: string | null;
    transcription_api_key_secret_id: number | null;
    voice_recognition_prompt: string | null;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { api_key_secret_id?: string | null; transcription_api_key_secret_id?: string | null };
    /** Read-only ISO 8601 creation time; null for configs created before it was recorded. Never sent back. */
    created_at: string | null;
    /** Read-only: a model of the config is not available any more. Never sent back. */
    needs_review: boolean;
    /** Read-only: why `needs_review` is set. Never sent back. */
    review_reasons: string[];
}

export interface CreateOpenAIRealtimeConfigRequest {
    custom_name: string;
    api_key_secret_id?: number | null;
    model_name?: string;
    base_url?: string | null;
    transcription_model_name?: string | null;
    transcription_api_key_secret_id?: number | null;
    voice_recognition_prompt?: string | null;
}

export interface UpdateOpenAIRealtimeConfigRequest extends CreateOpenAIRealtimeConfigRequest {
    id: number;
}
