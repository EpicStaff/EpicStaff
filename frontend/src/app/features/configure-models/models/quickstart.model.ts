import {
    EmbeddingConfig,
    GetLlmConfigRequest,
    GetTranscriptionConfigRequest,
    RealtimeModelConfig,
} from '@shared/models';

export interface GetQuickstartResponse {
    supported_providers: string[];
    last_config: QuickstartConfig | null;
    is_synced: boolean;
}

export interface QuickstartConfig {
    config_name: string;
    llm_config: GetLlmConfigRequest;
    embedding_config: EmbeddingConfig;
    realtime_config: RealtimeModelConfig;
    realtime_transcription_config: GetTranscriptionConfigRequest;
}

export interface CreateQuickstartRequest {
    provider: string;
    api_key: string;
}

/**
 * `overwrite: false` fills only the default models that are still empty; `true` replaces every default the quickstart
 * has a model configuration for.
 */
export interface ApplyQuickstartRequest {
    overwrite: boolean;
}

export interface CreateQuickstartResponse {
    config_name: string;
    configs: QuickstartConfig;
    detail: string;
}
