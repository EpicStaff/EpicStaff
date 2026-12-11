import { GetDefaultModelsResponse, ModelTypes } from '@shared/models';

/** The config kinds a default-model card picks from: the ones the shared model selector and config dialog handle. */
export type DefaultLlmsCardConfigType = ModelTypes.LLM | ModelTypes.EMBEDDING;

export interface DefaultLlmsCard {
    id: string;
    field: keyof GetDefaultModelsResponse;
    title: string;
    description: string;
    selectLabel: string;
    icon: string;
    configType: DefaultLlmsCardConfigType;
}
