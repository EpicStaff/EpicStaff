export interface LLMProvider {
    id: number;
    name: string;
    description?: string;
}

export enum ModelTypes {
    EMBEDDING = 'embedding',
    REALTIME = 'realtime',
    LLM = 'llm',
}

/** The model types the provider and model catalog lists; realtime configs name their model themselves. */
export type ProviderModelType = ModelTypes.LLM | ModelTypes.EMBEDDING;
