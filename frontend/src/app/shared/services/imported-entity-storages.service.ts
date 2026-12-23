import { inject, Injectable } from '@angular/core';

import { importEntityResult, ImportResult } from '../../core/models/import-result.model';
import { AppStorageService } from './app-storage.service';
import { EmbeddingConfigStorageService } from './embeddings/embedding-config-storage.service';
import { EmbeddingModelsStorageService } from './embeddings/embedding-models-storage.service';
import { LlmConfigStorageService } from './llms/llm-config-storage.service';
import { LlmModelsStorageService } from './llms/llm-models-storage.service';
import { LlmProvidersStorageService } from './llms/llm-providers-storage.service';
import { StorageService } from './storage-service.interface';

/**
 * Drops the cached model and config lists an import brought new rows into, so the pages showing them
 * reload. An import of flows or of knowledge collections can bring the models and configs they use.
 */
@Injectable({ providedIn: 'root' })
export class ImportedEntityStoragesService {
    private readonly appStorage = inject(AppStorageService);
    private readonly storagesByEntityType: Record<string, StorageService[]> = {
        LLMModel: [inject(LlmModelsStorageService), inject(LlmProvidersStorageService)],
        LLMConfig: [inject(LlmConfigStorageService)],
        EmbeddingModel: [inject(EmbeddingModelsStorageService), inject(LlmProvidersStorageService)],
        EmbeddingConfig: [inject(EmbeddingConfigStorageService)],
    };

    invalidateImported(result: ImportResult): void {
        const storages = Object.entries(this.storagesByEntityType)
            .filter(([entityType]) => (importEntityResult(result, entityType)?.total ?? 0) > 0)
            .flatMap(([, entityStorages]) => entityStorages);
        this.appStorage.invalidate(storages);
    }
}
