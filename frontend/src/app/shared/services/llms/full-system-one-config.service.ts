import { computed, inject, Injectable, Signal } from '@angular/core';
import { GetLlmModelRequest, LLMProvider, SystemOneConfig } from '@shared/models';
import { forkJoin, Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { FullLLMConfigService } from './full-llm-config.service';
import { NO_MODEL } from './llm-library.service';
import { SystemOneConfigStorageService } from './system-one-config-storage.service';

export interface FullSystemOneConfig extends SystemOneConfig {
    modelDetails: Pick<GetLlmModelRequest, 'name'> | null;
    providerDetails: Pick<LLMProvider, 'name'> | null;
}

@Injectable({
    providedIn: 'root',
})
export class FullSystemOneConfigService {
    private readonly systemOneConfigStorage = inject(SystemOneConfigStorageService);
    private readonly fullLLMConfigService = inject(FullLLMConfigService);

    /**
     * Reactive view over System One configs with their model and provider names. A config of the `llm` provider names
     * the model of the LLM config it answers with; an empty provider (an import did not know it) gives no provider.
     * A config without a known model says "No model", as the AI models page does.
     */
    public readonly fullSystemOneConfigs: Signal<FullSystemOneConfig[]> = computed(() => {
        const llmModelNames = new Map(
            this.fullLLMConfigService.fullLLMConfigs().map((config) => [config.id, config.modelDetails?.name])
        );
        const linkedModelName = (llmConfigId: number | null) =>
            llmConfigId === null ? undefined : llmModelNames.get(llmConfigId);
        return this.systemOneConfigStorage.configs().map((config) => {
            const modelName = config.provider === 'llm' ? linkedModelName(config.llm_config) : config.model_name;
            return {
                ...config,
                modelDetails: { name: modelName || NO_MODEL },
                providerDetails: config.provider ? { name: config.provider } : null,
            };
        });
    });

    /** Loads the System One configs and the LLM configs they can link to, then returns the combined list. */
    getFullSystemOneConfigs(): Observable<FullSystemOneConfig[]> {
        return forkJoin([
            this.systemOneConfigStorage.getAllConfigs(),
            this.fullLLMConfigService.getFullLLMConfigs(),
        ]).pipe(map(() => this.fullSystemOneConfigs()));
    }
}
