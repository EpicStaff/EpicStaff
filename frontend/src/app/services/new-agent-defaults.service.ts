import { computed, inject, Injectable, Signal } from '@angular/core';
import { AgentDefaults, idInOrg, OrgKeyedId } from '@shared/models';
import { FullLLMConfigService } from '@shared/services';
import { catchError, forkJoin, Observable, of } from 'rxjs';

// The org's default agent LLM is kept by the configure-models feature, which loads and caches it for the org.
import { DefaultModelsStorageService } from '../features/configure-models/services/default-models-storage.service';
import { ActiveOrgService } from './auth/active-org.service';
import { UserPreferencesService } from './auth/user-preferences.service';

/** The limits of a new agent the user set a default for; the others are left to the server's defaults. */
export type NewAgentLimits = { -readonly [K in keyof AgentDefaults]?: NonNullable<AgentDefaults[K]> };

/**
 * The fallback an agent with `primary` may keep: none without a primary or when it is the primary itself, as the server
 * rejects both.
 */
export function allowedFallbackLlmConfig(primary: number | null, fallback: number | null): number | null {
    return primary === null || fallback === primary ? null : fallback;
}

/** What a new agent starts with, from the user's preferences and the active org's defaults. */
@Injectable({
    providedIn: 'root',
})
export class NewAgentDefaultsService {
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly fullLlmConfigService = inject(FullLLMConfigService);
    private readonly defaultModelsStorageService = inject(DefaultModelsStorageService);

    private readonly ai = this.preferencesService.section('ai');
    private readonly agents = this.preferencesService.section('agents');

    /** The org's default agent LLM, from its default models; `null` while they load or when the org has none. */
    readonly orgLlmConfig: Signal<number | null> = computed(
        () => this.defaultModelsStorageService.defaultModels()?.agent_llm_config ?? null
    );

    /** The user's own LLM config for the active org while the org still has it; else none. */
    readonly ownLlmConfig: Signal<number | null> = computed(() => this.existingConfigOf(this.ai().agent_llm_config_id));

    /** The user's own fallback LLM config for the active org while the org still has it; else none. */
    readonly ownFallbackLlmConfig: Signal<number | null> = computed(() =>
        this.existingConfigOf(this.ai().agent_fallback_llm_config_id)
    );

    /**
     * The user's own LLM config for the active org while the org still has it; else the org's default agent LLM; else
     * none. Changes as the org's configs and defaults arrive, see `load()`.
     */
    readonly llmConfig: Signal<number | null> = computed(() => this.ownLlmConfig() ?? this.orgLlmConfig());

    /**
     * The user's own fallback LLM config for the active org while the org still has it; else none, as the org's
     * default models have no fallback. Also none with no LLM or when it is the LLM itself: the server rejects such a
     * fallback, so an agent's own form drops it the same way.
     */
    readonly fallbackLlmConfig: Signal<number | null> = computed(() => {
        return allowedFallbackLlmConfig(this.llmConfig(), this.ownFallbackLlmConfig());
    });

    readonly limits: Signal<NewAgentLimits> = computed(
        () => Object.fromEntries(Object.entries(this.agents()).filter(([, value]) => value !== null)) as NewAgentLimits
    );

    /** Loads the org's LLM configs and default models the LLMs above pick from. Neither failing blocks a new agent. */
    load(): Observable<unknown> {
        return forkJoin([
            this.fullLlmConfigService.getFullLLMConfigs().pipe(catchError(() => of(null))),
            this.defaultModelsStorageService.loadDefaultModels().pipe(catchError(() => of(null))),
        ]);
    }

    /** The id `ids` holds for the active org, while the org's configs still have it. */
    private existingConfigOf(ids: OrgKeyedId): number | null {
        const mine = idInOrg(ids, this.activeOrgService.activeOrgId());
        return mine !== null && this.fullLlmConfigService.fullLLMConfigs().some((config) => config.id === mine)
            ? mine
            : null;
    }
}
