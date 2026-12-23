import { computed, inject, Injectable } from '@angular/core';
import { PROVIDER_ICON_PATHS } from '@shared/constants';
import { CatalogConfigFields, LlmLibraryProviderGroup, ModelTypes, Tag } from '@shared/models';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { EmbeddingConfigStorageService } from '../embeddings/embedding-config-storage.service';
import { LlmConfigStorageService } from './llm-config-storage.service';

/** How a library card names its config's provider and model. */
interface ModelNames {
    providerName: string;
    modelName: string;
}

/** Groups the cards of configs that have no model. */
const UNKNOWN_PROVIDER = 'unknown';
/** The model line of a card whose config has no model. */
export const NO_MODEL = 'No model';

/** An LLM or embedding config names its own model; one with no model goes under an "Unknown" provider. */
function ownModelNames(config: CatalogConfigFields): ModelNames {
    return { providerName: config.provider ?? UNKNOWN_PROVIDER, modelName: config.model_name ?? NO_MODEL };
}

/** The config's temperature setting; null when it has none, so its card shows none. */
function temperatureOf(config: { parameters: Record<string, unknown> }): number | null {
    const temperature = config.parameters['temperature'];
    return typeof temperature === 'number' ? temperature : null;
}

@Injectable({
    providedIn: 'root',
})
export class LLMLibraryService {
    private readonly configStorage = inject(LlmConfigStorageService);
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);

    private buildProviderGroups<TConfig extends { id: number; custom_name: string }>(
        configs: TConfig[],
        type: ModelTypes,
        getModelNames: (config: TConfig) => ModelNames | null,
        getTemperature: (config: TConfig) => number | null,
        getTags: (config: TConfig) => Tag[],
        getReview: (config: TConfig) => { needs_review: boolean; review_reasons: string[] } = () => ({
            needs_review: false,
            review_reasons: [],
        })
    ): LlmLibraryProviderGroup[] {
        const groupsMap = new Map<string, LlmLibraryProviderGroup>();

        for (const config of configs) {
            const names = getModelNames(config);
            if (!names) continue;
            const groupKey = `${type}-${names.providerName}`;
            if (!groupsMap.has(groupKey)) {
                const iconKey = names.providerName.toLowerCase();
                groupsMap.set(groupKey, {
                    id: groupKey,
                    providerName: names.providerName,
                    providerIconPath: PROVIDER_ICON_PATHS[iconKey] ?? PROVIDER_ICON_PATHS['default'],
                    models: [],
                    configType: type,
                });
            }
            groupsMap.get(groupKey)!.models.push({
                id: config.id,
                customName: config.custom_name,
                modelName: names.modelName,
                tags: getTags(config),
                temperature: getTemperature(config),
                usedByCount: null,
                configType: type,
                needsReview: getReview(config).needs_review,
                reviewReasons: getReview(config).review_reasons,
            });
        }

        return Array.from(groupsMap.values());
    }

    public readonly providerGroups = computed<LlmLibraryProviderGroup[]>(() => {
        return [
            ...this.buildProviderGroups(
                this.configStorage.configs(),
                ModelTypes.LLM,
                ownModelNames,
                temperatureOf,
                (c) => c.tags,
                (c) => c
            ),
            ...this.buildProviderGroups(
                this.embeddingConfigStorage.configs(),
                ModelTypes.EMBEDDING,
                ownModelNames,
                temperatureOf,
                () => [],
                (c) => c
            ),
        ];
    });

    // Never from the cache: the review reasons also change with the organization's enabled models.
    loadLlmData(): Observable<void> {
        return this.configStorage.getAllConfigs(true).pipe(map(() => void 0));
    }

    loadEmbeddingData(): Observable<void> {
        return this.embeddingConfigStorage.getAllConfigs(true).pipe(map(() => void 0));
    }
}
