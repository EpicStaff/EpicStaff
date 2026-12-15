import { computed, inject, Injectable, Signal } from '@angular/core';
import { idInOrg, ListPreferences, OrgKeyedId } from '@shared/models';

import { ActiveOrgService } from './auth/active-org.service';
import { UserPreferencesService } from './auth/user-preferences.service';

/** A list that can open with a default filter preset. */
export type PresetList = 'flows' | 'tools' | 'audit_sessions' | 'audit_user_actions';

type PresetField = {
    [K in keyof ListPreferences]: ListPreferences[K] extends OrgKeyedId ? K : never;
}[keyof ListPreferences];

const PRESET_FIELD: Record<PresetList, PresetField> = {
    flows: 'flow_preset_id',
    tools: 'tool_preset_id',
    audit_sessions: 'audit_sessions_preset_id',
    audit_user_actions: 'audit_user_actions_preset_id',
};

/** How lists open for the user, from their preferences: the page size and each list's filter preset. */
@Injectable({
    providedIn: 'root',
})
export class ListPreferencesService {
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);

    private readonly lists = this.preferencesService.section('lists');

    /** Rows per page of the audit and session tables; `null` keeps each table's own default. */
    readonly pageSize: Signal<number | null> = computed(() => this.lists().page_size);

    /** The preset `list` opens with in the active organization, or `null` when the user chose none there. */
    defaultPresetId(list: PresetList): number | null {
        return idInOrg(this.lists()[PRESET_FIELD[list]], this.activeOrgService.activeOrgId());
    }
}
