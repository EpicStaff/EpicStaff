import { Component, computed, DestroyRef, inject, viewChildren } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ButtonComponent, ConfirmationDialogService } from '@shared/components';
import { AgentDefaults } from '@shared/models';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { NumberPreference, SettingsNumberInputComponent } from '../../settings-section/settings-number-input.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

/** The ranges and app defaults of the agent model's own fields. */
const AGENT_LIMITS: readonly NumberPreference<keyof AgentDefaults>[] = [
    {
        key: 'max_iter',
        label: 'Max iterations',
        hint: 'Reasoning steps a run takes before the agent must give its answer',
        appDefault: 15,
        min: 1,
        max: 90,
    },
    {
        key: 'max_execution_time',
        label: 'Max execution time (seconds)',
        hint: 'How long one run of the agent may take',
        appDefault: 600,
        min: 60,
        max: 1800,
        stepSize: 60,
    },
    {
        key: 'max_tool_calls',
        label: 'Max tool calls',
        hint: 'Tool calls the agent may make in one run',
        appDefault: 15,
        min: 1,
        max: 300,
    },
    {
        key: 'tool_timeout',
        label: 'Tool timeout (seconds)',
        hint: 'How long the agent waits for one tool call to answer',
        appDefault: 300,
        min: 10,
        max: 1800,
        stepSize: 10,
    },
    {
        key: 'max_retry_limit',
        label: 'Max retries',
        hint: 'Times the agent retries a failed LLM or tool request',
        appDefault: 3,
        min: 0,
        max: 10,
    },
];

/**
 * Settings → Agents: the limits new agents start with. They can be changed per agent in its settings. "Reset to
 * defaults" in the header clears them all at once.
 */
@Component({
    selector: 'app-agents-section',
    templateUrl: './agents-section.component.html',
    styleUrls: ['./agents-section.component.scss'],
    imports: [ButtonComponent, SettingsNumberInputComponent, SettingsSectionComponent, SettingsRowComponent],
})
export class AgentsSectionComponent {
    private readonly fields = viewChildren(SettingsNumberInputComponent);

    // Declared first: the fields below read it as they are created.
    private readonly preferencesService = inject(UserPreferencesService);

    protected readonly agents = this.preferencesService.section('agents');
    protected readonly hasOverrides = computed(() => AGENT_LIMITS.some(({ key }) => this.agents()[key] !== null));

    protected readonly limits = AGENT_LIMITS;

    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    protected save(key: keyof AgentDefaults, value: number | null): void {
        this.preferencesService.patchSection('agents', { [key]: value });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(this.confirmationDialog, 'New agents start with the app default limits again.')
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** Clears every limit in one save. */
    private resetToDefaults(): void {
        const change: { -readonly [K in keyof AgentDefaults]?: AgentDefaults[K] } = {};
        for (const { key } of AGENT_LIMITS) change[key] = null;
        this.preferencesService.patchSection('agents', change);
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.fields()[0]?.focus();
    }
}
