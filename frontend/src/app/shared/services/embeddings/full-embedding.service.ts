import { computed, inject, Injectable, Signal } from '@angular/core';
import { EmbeddingModel, GetEmbeddingConfigRequest, LLMProvider } from '@shared/models';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { EmbeddingConfigStorageService } from './embedding-config-storage.service';

export interface FullEmbeddingConfig extends GetEmbeddingConfigRequest {
    modelDetails: Pick<EmbeddingModel, 'name'> | null;
    providerDetails: Pick<LLMProvider, 'name'> | null;
}

@Injectable({
    providedIn: 'root',
})
export class FullEmbeddingConfigService {
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);

    /**
     * Reactive view over embedding configs with their model and provider names, which every config carries itself (the
     * model list is too long to load for a lookup). Recomputes whenever the stored configs change.
     */
    public readonly fullEmbeddingConfigs: Signal<FullEmbeddingConfig[]> = computed(() =>
        this.embeddingConfigStorage.configs().map((config) => ({
            ...config,
            modelDetails: config.model_name === null ? null : { name: config.model_name },
            providerDetails: config.provider === null ? null : { name: config.provider },
        }))
    );

    /**
     * Ensures the configs are loaded and returns the combined list.
     * After the load completes, the `fullEmbeddingConfigs` signal will reflect the same data
     * and continue to track subsequent storage updates.
     */
    getFullEmbeddingConfigs(): Observable<FullEmbeddingConfig[]> {
        return this.embeddingConfigStorage.getAllConfigs().pipe(map(() => this.fullEmbeddingConfigs()));
    }
}
