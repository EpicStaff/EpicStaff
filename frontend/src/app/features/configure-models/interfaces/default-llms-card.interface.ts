import { GetDefaultModelsResponse, ModelTypes } from '@shared/models';

export interface DefaultLlmsCard {
    id: string;
    field: keyof GetDefaultModelsResponse;
    title: string;
    description: string;
    selectLabel: string;
    icon: string;
    configType: ModelTypes;
}
