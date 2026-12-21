import { computed, inject, Injectable, Signal } from '@angular/core';
import { DecisionConfig, GetLlmModelRequest, LLMProvider } from '@shared/models';
import { forkJoin, Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { DecisionConfigStorageService } from './decision-config-storage.service';
import { FullLLMConfigService } from './full-llm-config.service';
import { NO_MODEL } from './llm-library.service';

export interface FullDecisionConfig extends DecisionConfig {
    modelDetails: Pick<GetLlmModelRequest, 'name'> | null;
    providerDetails: Pick<LLMProvider, 'name'> | null;
}

@Injectable({
    providedIn: 'root',
})
export class FullDecisionConfigService {
    private readonly decisionConfigStorage = inject(DecisionConfigStorageService);
    private readonly fullLLMConfigService = inject(FullLLMConfigService);

    /**
     * Reactive view over decision model configs with their model and provider names. A config of the `llm` provider
     * names the model of the LLM config it answers with; an empty provider (an import did not know it) gives no
     * provider. A config without a known model says "No model", as the AI models page does.
     */
    public readonly fullDecisionConfigs: Signal<FullDecisionConfig[]> = computed(() => {
        const llmModelNames = new Map(
            this.fullLLMConfigService.fullLLMConfigs().map((config) => [config.id, config.modelDetails?.name])
        );
        const linkedModelName = (llmConfigId: number | null) =>
            llmConfigId === null ? undefined : llmModelNames.get(llmConfigId);
        return this.decisionConfigStorage.configs().map((config) => {
            const modelName = config.provider === 'llm' ? linkedModelName(config.llm_config) : config.model_name;
            return {
                ...config,
                modelDetails: { name: modelName || NO_MODEL },
                providerDetails: config.provider ? { name: config.provider } : null,
            };
        });
    });

    /** Loads the decision model configs and the LLM configs they can link to, then returns the combined list. */
    getFullDecisionConfigs(): Observable<FullDecisionConfig[]> {
        return forkJoin([
            this.decisionConfigStorage.getAllConfigs(),
            this.fullLLMConfigService.getFullLLMConfigs(),
        ]).pipe(map(() => this.fullDecisionConfigs()));
    }
}
