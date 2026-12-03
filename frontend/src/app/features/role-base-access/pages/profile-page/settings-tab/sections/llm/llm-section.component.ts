import { Component, computed, DestroyRef, effect, inject, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { ButtonComponent, ConfirmationDialogService, LlmModelSelectorComponent } from '@shared/components';
import { DEFAULT_LLM_TIMEOUT_SECONDS } from '@shared/constants';
import { AiDefaults, idInOrg } from '@shared/models';
import { FullLLMConfigService } from '@shared/services';

import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { NewAgentDefaultsService } from '../../../../../../../services/new-agent-defaults.service';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { NumberPreference, SettingsNumberInputComponent } from '../../settings-section/settings-number-input.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

type OrgLlmKey = 'agent_llm_config_id' | 'agent_fallback_llm_config_id';
type LlmNumberKey = Exclude<keyof AiDefaults, OrgLlmKey>;

/** The ranges the server accepts; the app defaults are those of the LLM config dialog. */
const LLM_NUMBER_PREFERENCES: readonly NumberPreference<LlmNumberKey>[] = [
    {
        key: 'temperature',
        label: 'Temperature',
        hint: 'How varied the answers of a new LLM config are. Higher is more creative',
        appDefault: 0.7,
        min: 0,
        max: 2,
        allowDecimal: true,
        stepSize: 0.1,
    },
    {
        key: 'max_tokens',
        label: 'Max tokens',
        hint: 'The longest answer a new LLM config may generate',
        appDefault: 4096,
        min: 500,
        max: null,
        stepSize: 100,
    },
    {
        key: 'top_p',
        label: 'Top P (%)',
        hint: 'The share of the most likely tokens a new LLM config picks from',
        appDefault: 1,
        // The model parameter registry's minimum; the backend rejects anything lower.
        min: 0.01,
        max: 1,
        stepSize: 5,
        percent: true,
    },
    {
        key: 'timeout',
        label: 'Timeout (seconds)',
        hint: 'How long a new LLM config waits for the provider to answer',
        appDefault: DEFAULT_LLM_TIMEOUT_SECONDS,
        min: 1,
        max: 600,
    },
];

/**
 * Settings → LLM: the LLM configs new agents start with in the active org, and the settings new LLM configs start
 * with. Its preferences are stored in the `ai` section; "Reset to defaults" in the header clears them all at once.
 */
@Component({
    selector: 'app-llm-section',
    templateUrl: './llm-section.component.html',
    styleUrls: ['./llm-section.component.scss'],
    imports: [
        ReactiveFormsModule,
        ButtonComponent,
        LlmModelSelectorComponent,
        SettingsNumberInputComponent,
        SettingsSectionComponent,
        SettingsRowComponent,
    ],
})
export class LlmSectionComponent {
    private readonly llmPicker = viewChild.required<LlmModelSelectorComponent>('llmPicker');

    // Declared first: the fields below read them as they are created.
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly newAgentDefaults = inject(NewAgentDefaultsService);
    private readonly fullLlmConfigService = inject(FullLLMConfigService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    protected readonly ai = this.preferencesService.section('ai');
    private readonly agentLlmConfigId = computed(() => this.storedInOrg('agent_llm_config_id'));
    private readonly agentFallbackLlmConfigId = computed(() => this.storedInOrg('agent_fallback_llm_config_id'));

    /** The LLM a new agent gets, mine or the org's: the fallback picker leaves it out, as an agent's form does. */
    protected readonly effectiveLlmConfigId = this.newAgentDefaults.llmConfig;

    /**
     * Whether anything in the section differs from its default, so "Reset to defaults" has something to do. An LLM the
     * org no longer has doesn't count: its picker shows the default.
     */
    protected readonly hasOverrides = computed(
        () =>
            this.newAgentDefaults.ownLlmConfig() !== null ||
            this.newAgentDefaults.ownFallbackLlmConfig() !== null ||
            LLM_NUMBER_PREFERENCES.some(({ key }) => this.ai()[key] !== null)
    );

    /**
     * What a new agent gets with no LLM of mine: the org's default agent LLM, named as the picker names a config; with
     * none, "None", as the fallback picker says it.
     */
    protected readonly orgDefaultLabel = computed(() => {
        const configId = this.newAgentDefaults.orgLlmConfig();
        if (configId === null) return this.noLlmLabel;
        const config = this.fullLlmConfigService.fullLLMConfigs().find((candidate) => candidate.id === configId);
        if (!config) return 'Org default';
        const modelName = config.modelDetails?.name || 'Unknown Model';
        return `Org default · ${config.custom_name ? `${modelName} (${config.custom_name})` : modelName}`;
    });

    /** Shows the active org's stored configs; also brings the pickers back after a failed save. */
    private readonly showStoredLlmConfigs = effect(() => {
        const configId = this.agentLlmConfigId();
        const fallbackConfigId = this.agentFallbackLlmConfigId();
        untracked(() => {
            this.agentLlmConfig.setValue(configId, { emitEvent: false });
            this.agentFallbackLlmConfig.setValue(fallbackConfigId, { emitEvent: false });
        });
    });

    protected readonly agentLlmConfig = new FormControl<number | null>(null);
    protected readonly agentFallbackLlmConfig = new FormControl<number | null>(null);
    protected readonly numberPreferences = LLM_NUMBER_PREFERENCES;
    protected readonly noLlmLabel = 'None';

    constructor() {
        this.agentLlmConfig.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe((configId) => this.saveOrgLlmConfig('agent_llm_config_id', configId));
        this.agentFallbackLlmConfig.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe((configId) => this.saveOrgLlmConfig('agent_fallback_llm_config_id', configId));
        // The org's default models say which config "Org default" stands for.
        this.newAgentDefaults.load().pipe(takeUntilDestroyed()).subscribe();
    }

    protected saveNumber(key: LlmNumberKey, value: number | null): void {
        this.preferencesService.patchSection('ai', { [key]: value });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            'New agents get the org default LLM and no fallback, and new LLM configs start with the app defaults again.'
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** Clears every setting in one save; of the LLMs only the active org's ones, as clearing a picker does. */
    private resetToDefaults(): void {
        const orgId = this.activeOrgService.activeOrgId();
        const change: { -readonly [K in keyof AiDefaults]?: AiDefaults[K] } = {};
        for (const { key } of LLM_NUMBER_PREFERENCES) change[key] = null;
        if (orgId !== null) {
            change.agent_llm_config_id = { [orgId]: null };
            change.agent_fallback_llm_config_id = { [orgId]: null };
        }
        this.preferencesService.patchSection('ai', change);
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.llmPicker().focus();
    }

    private storedInOrg(key: OrgLlmKey): number | null {
        return idInOrg(this.ai()[key], this.activeOrgService.activeOrgId());
    }

    /**
     * Only the active org's entry is sent: the server keeps the other orgs' ones. `null` clears it. An LLM picked as
     * the stored fallback clears the fallback in the same save, as an agent's form does: no agent may have the pair.
     */
    private saveOrgLlmConfig(key: OrgLlmKey, configId: number | null): void {
        const orgId = this.activeOrgService.activeOrgId();
        if (orgId === null || configId === this.storedInOrg(key)) return;
        const change: { -readonly [K in OrgLlmKey]?: AiDefaults[K] } = { [key]: { [orgId]: configId } };
        if (
            key === 'agent_llm_config_id' &&
            configId !== null &&
            configId === this.storedInOrg('agent_fallback_llm_config_id')
        ) {
            change.agent_fallback_llm_config_id = { [orgId]: null };
        }
        this.preferencesService.patchSection('ai', change);
    }
}
