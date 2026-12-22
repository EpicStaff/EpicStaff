import { inject, Injectable } from '@angular/core';
import { Observable, of } from 'rxjs';

import { importEntityResult, ImportResult } from '../../core/models/import-result.model';
import { AppStorageService } from './app-storage.service';
import { EmbeddingConfigStorageService } from './embeddings/embedding-config-storage.service';
import { EmbeddingModelsStorageService } from './embeddings/embedding-models-storage.service';
import { LlmConfigStorageService } from './llms/llm-config-storage.service';
import { LlmModelsStorageService } from './llms/llm-models-storage.service';
import { LlmProvidersStorageService } from './llms/llm-providers-storage.service';
import { SecretsStorageService } from './secrets/secrets-storage.service';
import { StorageService } from './storage-service.interface';

/**
 * Drops the cached model and config lists an import brought new rows into, so the pages showing them
 * reload. An import of flows or of knowledge collections can bring the models and configs they use.
 * An import whose code reads secrets the org lacked creates them with a placeholder value (its `Secret` entry lists
 * them as created): the cached secrets list is reloaded then, so a secrets field of an imported node or tool shows
 * them selected. Secrets it only reused are in the list already.
 */
@Injectable({ providedIn: 'root' })
export class ImportedEntityStoragesService {
    private readonly appStorage = inject(AppStorageService);
    private readonly secretsStorage = inject(SecretsStorageService);
    private readonly storagesByEntityType: Record<string, StorageService[]> = {
        LLMModel: [inject(LlmModelsStorageService), inject(LlmProvidersStorageService)],
        LLMConfig: [inject(LlmConfigStorageService)],
        EmbeddingModel: [inject(EmbeddingModelsStorageService), inject(LlmProvidersStorageService)],
        EmbeddingConfig: [inject(EmbeddingConfigStorageService)],
    };

    /**
     * Drops the stale lists at once and starts the secrets reload; emits once that reload is done, so a caller that
     * waits for it lets the user open an imported node only with the created secrets in the list. Leaving it
     * unsubscribed still reloads.
     */
    invalidateImported(result: ImportResult): Observable<void> {
        const storages = Object.entries(this.storagesByEntityType)
            .filter(([entityType]) => (importEntityResult(result, entityType)?.total ?? 0) > 0)
            .flatMap(([, entityStorages]) => entityStorages);
        this.appStorage.invalidate(storages);
        const createdSecretsCount = result.Secret?.created.count ?? 0;
        return createdSecretsCount > 0 ? this.secretsStorage.reloadIfLoaded() : of(undefined);
    }
}
