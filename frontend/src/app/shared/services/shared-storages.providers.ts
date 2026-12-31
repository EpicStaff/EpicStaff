import { Provider } from '@angular/core';

import { APP_STORAGE } from './app-storage.token';
import { BinnedModelConfigsService } from './binned-model-configs/binned-model-configs.service';
import { EmbeddingConfigStorageService } from './embeddings/embedding-config-storage.service';
import { EmbeddingModelsStorageService } from './embeddings/embedding-models-storage.service';
import { ExecutionTimeoutLimitsStorageService } from './execution-timeout-limits/execution-timeout-limits-storage.service';
import { DecisionConfigStorageService } from './llms/decision-config-storage.service';
import { DefaultModelsStorageService } from './llms/default-models-storage.service';
import { LlmConfigStorageService } from './llms/llm-config-storage.service';
import { LlmModelsStorageService } from './llms/llm-models-storage.service';
import { LlmProvidersStorageService } from './llms/llm-providers-storage.service';
import { SecretsStorageService } from './secrets/secrets-storage.service';

export function provideSharedStorages(): Provider[] {
    return [
        { provide: APP_STORAGE, useExisting: BinnedModelConfigsService, multi: true },
        { provide: APP_STORAGE, useExisting: DecisionConfigStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: DefaultModelsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: EmbeddingConfigStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: EmbeddingModelsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: ExecutionTimeoutLimitsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: LlmConfigStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: LlmModelsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: LlmProvidersStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: SecretsStorageService, multi: true },
    ];
}
