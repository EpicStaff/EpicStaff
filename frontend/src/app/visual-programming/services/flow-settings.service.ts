import { computed, inject, Injectable } from '@angular/core';
import { FlowEdgeStyle, FlowEditorPreferences, FlowOnOpen } from '@shared/models';
import { browserTimeZone, normalizeIana } from '@shared/utils';

import { UserPreferencesService } from '../../services/auth/user-preferences.service';
import { FlowViewOverrideService } from './flow-view-override.service';
import { FlowViewOverride } from './flow-view-settings-api.service';

/** A change to the open flow's settings. A `null` timezone makes the flow follow the browser's zone again. */
export type FlowViewChange = Partial<FlowEditorPreferences> & { readonly default_timezone?: string | null };

/**
 * How the flow editor looks for the signed-in user: their account's flow editor preferences, with their own
 * override for the open flow on top. A change made in the editor goes to that override only, so it changes neither
 * the account nor what anybody else sees. The timezone new schedule triggers open with is the one the user set for
 * the open flow, or the browser's while the flow has none.
 */
@Injectable({ providedIn: 'root' })
export class FlowSettingsService {
    private readonly preferences = inject(UserPreferencesService);
    private readonly account = this.preferences.section('flow_editor');
    private readonly overrides = inject(FlowViewOverrideService);

    private readonly effective = computed<FlowEditorPreferences>(() => ({
        ...this.account(),
        ...this.overrides.override(),
    }));

    readonly arrowColorsEnabled = computed<boolean>(() => this.effective().arrow_colors);
    readonly showInputsOutputs = computed<boolean>(() => this.effective().show_inputs_outputs);
    readonly edgeStyle = computed<FlowEdgeStyle>(() => this.effective().edge_style);
    readonly alwaysShowNodeNumbers = computed<boolean>(() => this.effective().always_show_node_numbers);
    readonly highlightUnusedNodes = computed<boolean>(() => this.effective().highlight_unused_nodes);
    readonly showMinimap = computed<boolean>(() => this.effective().show_minimap);
    readonly onOpen = computed<FlowOnOpen>(() => this.effective().on_open);
    /** The open flow's own zone for new schedule triggers, or `null` while the flow follows the browser's. */
    readonly flowScheduleZone = computed<string | null>(() => this.overrides.override().default_timezone ?? null);
    /** The zone a schedule trigger created in the open flow starts with. */
    readonly newScheduleZone = computed<string>(() => {
        const flowZone = this.flowScheduleZone();
        return flowZone ? normalizeIana(flowZone) : browserTimeZone();
    });
    /** The open flow has settings of its own, so "Reset to my defaults" has something to drop. */
    readonly hasFlowOverride = computed(() => Object.keys(this.overrides.override()).length > 0);

    /**
     * Applies `change` to the open flow, for the signed-in user only. A value equal to the account's, or a `null`,
     * leaves the override, so the flow keeps following the account for it. The account has no timezone, so any
     * zone picked stays in the override, even the browser's own: the flow then keeps it in any browser.
     */
    setForCurrentFlow(change: FlowViewChange): void {
        const account: Readonly<Record<string, unknown>> = { ...this.account() };
        const merged: Record<string, unknown> = { ...this.overrides.override(), ...change };
        const override = Object.fromEntries(
            Object.entries(merged).filter(
                ([key, value]) => value !== undefined && value !== null && value !== account[key]
            )
        ) as FlowViewOverride;
        this.overrides.save(override);
    }

    /** Drops the open flow's own settings: it follows the account's settings, and the browser's zone, again. */
    resetCurrentFlow(): void {
        this.overrides.reset();
    }
}
