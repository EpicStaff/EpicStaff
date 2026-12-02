import { Component, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { SelectComponent, SelectItem } from '@shared/components';
import {
    AUDIT_TABLE_DEFAULT_PAGE_SIZE,
    MAX_TABLE_PAGE_SIZE,
    MIN_TABLE_PAGE_SIZE,
    SESSION_LIST_DEFAULT_PAGE_SIZE,
    TABLE_PAGE_SIZE_STEP,
} from '@shared/constants';
import { ActionCode, idInOrg, ListPreferences, ResourceCode } from '@shared/models';
import { catchError, forkJoin, map, Observable, of, startWith, switchMap, tap } from 'rxjs';

import { ActiveOrgService } from '../../../../../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { UserPreferencesService } from '../../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../../services/config';
import { ToastService } from '../../../../../../../../services/notifications';
import { auditTabsFor } from '../../../../../../../audit/guards/audit-domain-enabled.guard';
import { AuditDomainName } from '../../../../../../../audit/models/audit-domain.models';
import { AuditPreset } from '../../../../../../../audit/models/audit-preset.models';
import { AuditPresetsApiService } from '../../../../../../../audit/services/audit-presets-api.service';
import { FlowFilterPresetsApiService } from '../../../../../../../flows/services/flow-filter-presets-api.service';
import { ToolFilterPresetsApiService } from '../../../../../../../tools/services/tool-filter-presets-api.service';
import {
    NumberPreference,
    SettingsNumberInputComponent,
} from '../../../settings-section/settings-number-input.component';
import { SettingsRowComponent } from '../../../settings-section/settings-row.component';

type PresetKey = 'flow_preset_id' | 'tool_preset_id' | 'audit_sessions_preset_id' | 'audit_user_actions_preset_id';

/** A preset a list can open with: the user's own, or (audit only) one a colleague shared. */
interface PresetOption {
    readonly id: number;
    readonly name: string;
    /** Who shared it, for a preset that is not the user's own. */
    readonly sharedBy?: string;
}

/** Each list's presets: missing while they load, `null` when they failed to. */
type LoadedPresets = Partial<Record<PresetKey, readonly PresetOption[] | null>>;

interface PresetPicker {
    readonly key: PresetKey;
    /**
     * Who gets the picker in the active org: a user who may read the list's resource, or, for an audit tab, a user the
     * router lets open that tab (the deployment runs its audit domain and the user may read it).
     */
    readonly access: { readonly resource: ResourceCode } | { readonly auditDomain: AuditDomainName };
    readonly label: string;
    readonly hint: string;
    /** Shown in place of the picker while the user has no preset to pick: where to save one. */
    readonly noPresetsHint: string;
}

/** Each table keeps its own default, so an empty field names it instead of showing a number; the hint gives them. */
const PAGE_SIZE: NumberPreference<'page_size'> = {
    key: 'page_size',
    label: 'Rows per page',
    hint:
        "Audit and session tables open with it. A table's own control still changes it until you reload. " +
        `Empty: audit shows ${AUDIT_TABLE_DEFAULT_PAGE_SIZE} rows, session lists ${SESSION_LIST_DEFAULT_PAGE_SIZE}`,
    appDefault: null,
    emptyLabel: 'Table default',
    min: MIN_TABLE_PAGE_SIZE,
    max: MAX_TABLE_PAGE_SIZE,
    stepSize: TABLE_PAGE_SIZE_STEP,
    multipleOf: TABLE_PAGE_SIZE_STEP,
};

/**
 * The flows and tools lists offer only the user's own presets; the audit tabs also the ones shared in the org. A list the
 * user cannot open in the active org gets no picker, and its presets are not listed.
 */
const PRESET_PICKERS: readonly PresetPicker[] = [
    {
        key: 'flow_preset_id',
        access: { resource: ResourceCode.Flows },
        label: 'Flows preset',
        hint: 'The filter preset the flows list opens with',
        noPresetsHint: 'No saved presets yet. Save a filter as a preset on the Flows page to pick it here',
    },
    {
        key: 'tool_preset_id',
        access: { resource: ResourceCode.Tools },
        label: 'Tools preset',
        hint: 'The filter preset the tools list opens with',
        noPresetsHint: 'No saved presets yet. Save a filter as a preset on the Tools page to pick it here',
    },
    {
        key: 'audit_sessions_preset_id',
        access: { auditDomain: 'sessions' },
        label: 'Audit sessions preset',
        hint: 'The filter preset the audit sessions tab opens with',
        noPresetsHint:
            'No saved presets yet. Save a filter as a preset on the Audit page, Sessions tab, to pick it here',
    },
    {
        key: 'audit_user_actions_preset_id',
        access: { auditDomain: 'user_actions' },
        label: 'Audit actions preset',
        hint: 'The filter preset the audit user actions tab opens with',
        noPresetsHint:
            'No saved presets yet. Save a filter as a preset on the Audit page, User Actions tab, to pick it here',
    },
];

const PRESET_KEYS: readonly PresetKey[] = PRESET_PICKERS.map((picker) => picker.key);

const NOT_LOADED: LoadedPresets = {};

let nextListsId = 0;

/**
 * The "Lists" group of Settings → General: the page size and the filter presets lists open with in the active org.
 * Its preferences are stored in the `lists` section. The section's "Reset to defaults" asks it whether anything differs
 * from the defaults, and has it clear them.
 */
@Component({
    selector: 'app-lists-settings',
    templateUrl: './lists-settings.component.html',
    styleUrls: ['./lists-settings.component.scss'],
    imports: [SelectComponent, SettingsNumberInputComponent, SettingsRowComponent],
})
export class ListsSettingsComponent {
    private readonly pageSizeInput = viewChild.required<SettingsNumberInputComponent>('pageSizeInput');

    // Declared first: the fields below read them as they are created.
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly configService = inject(ConfigService);
    private readonly flowPresetsApi = inject(FlowFilterPresetsApiService);
    private readonly toolPresetsApi = inject(ToolFilterPresetsApiService);
    private readonly auditPresetsApi = inject(AuditPresetsApiService);
    private readonly toastService = inject(ToastService);

    protected readonly lists = this.preferencesService.section('lists');

    /** The pickers of the lists the user may read in the active org; only their presets are loaded. */
    protected readonly presetPickers = computed(
        () => {
            const auditTabs = auditTabsFor(this.configService, this.permissionsService);
            return PRESET_PICKERS.filter(({ access }) =>
                'auditDomain' in access
                    ? auditTabs.includes(access.auditDomain)
                    : this.permissionsService.can(access.resource, ActionCode.Read)
            );
        },
        { equal: sameKeys }
    );

    /** The presets each shown picker offers in the active org. */
    private readonly presets = signal<LoadedPresets>(NOT_LOADED);

    /** What the preset lists are loaded for: they load again when either changes. */
    private readonly presetSource = computed(
        () => ({ orgId: this.activeOrgService.activeOrgId(), pickers: this.presetPickers() }),
        { equal: (previous, next) => previous.orgId === next.orgId && previous.pickers === next.pickers }
    );

    /** "None" first: the list then opens with no preset applied. */
    protected readonly presetItems = computed(() => {
        const items = {} as Record<PresetKey, SelectItem<number | null>[]>;
        for (const key of PRESET_KEYS) {
            items[key] = [
                { name: this.noPresetLabel, value: null },
                ...(this.presets()[key] ?? []).map((preset) => ({
                    name: preset.name,
                    value: preset.id,
                    tip: preset.sharedBy ? `Shared by ${preset.sharedBy}` : undefined,
                })),
            ];
        }
        return items;
    });

    /**
     * The pickers with nothing to offer but "None": their list loaded and holds no preset. A list still loading, or
     * one that failed to load (a toast says so), keeps its picker.
     */
    protected readonly withoutPresets = computed(() => {
        const empty = {} as Record<PresetKey, boolean>;
        for (const key of PRESET_KEYS) empty[key] = this.presets()[key]?.length === 0;
        return empty;
    });

    /** The user's preset per list in the active org while they may still pick it; any other shows as "None". */
    protected readonly shownPresets = computed(() => {
        const orgId = this.activeOrgService.activeOrgId();
        const shown = {} as Record<PresetKey, number | null>;
        for (const key of PRESET_KEYS) {
            const presetId = idInOrg(this.lists()[key], orgId);
            const offered = (this.presets()[key] ?? []).some((preset) => preset.id === presetId);
            shown[key] = offered ? presetId : null;
        }
        return shown;
    });

    /**
     * Whether anything the group shows differs from its default, so "Reset to defaults" has something to do. A preset
     * of a list without a picker is not counted: the user cannot see it, and cannot open that list.
     */
    readonly hasOverrides = computed(
        () =>
            this.lists().page_size !== null ||
            this.presetPickers().some((picker) => this.shownPresets()[picker.key] !== null)
    );

    protected readonly pageSize = PAGE_SIZE;
    protected readonly noPresetLabel = 'None';
    protected readonly titleId = `lists-settings-title-${++nextListsId}`;

    constructor() {
        // The preset lists are the active org's. An org switch does not always remount this page (a reload of the
        // signed-in user can change the org under it), so the previous org's presets are dropped at once: a pick made
        // while the new ones load would be stored under the new org.
        toObservable(this.presetSource)
            .pipe(
                switchMap(({ orgId, pickers }) =>
                    orgId === null || pickers.length === 0
                        ? of(NOT_LOADED)
                        : this.loadPresets(pickers).pipe(startWith(NOT_LOADED))
                ),
                takeUntilDestroyed()
            )
            .subscribe((presets) => this.presets.set(presets));
    }

    /**
     * Clears every setting of the group in one save; of the presets only the active org's ones of the shown pickers, as
     * "None" does. A list the user may not read keeps its preset, for the day they may read it again.
     */
    resetToDefaults(): void {
        const orgId = this.activeOrgService.activeOrgId();
        const change: { -readonly [K in keyof ListPreferences]?: ListPreferences[K] } = { page_size: null };
        if (orgId !== null) {
            for (const picker of this.presetPickers()) change[picker.key] = { [orgId]: null };
        }
        this.preferencesService.patchSection('lists', change);
    }

    focus(): void {
        this.pageSizeInput().focus();
    }

    protected savePageSize(value: number | null): void {
        this.preferencesService.patchSection('lists', { page_size: value });
    }

    /** Only the active org's entry is sent: the server keeps the other orgs' ones. "None" clears it. */
    protected savePreset(key: PresetKey, value: unknown): void {
        const orgId = this.activeOrgService.activeOrgId();
        const presetId = typeof value === 'number' ? value : null;
        if (orgId === null || presetId === idInOrg(this.lists()[key], orgId)) return;
        this.preferencesService.patchSection('lists', { [key]: { [orgId]: presetId } });
    }

    /** The presets of each picker's list; a list that fails to load is marked `null`, and the user hears it once. */
    private loadPresets(pickers: readonly PresetPicker[]): Observable<LoadedPresets> {
        let failed = false;
        const requests: Partial<Record<PresetKey, Observable<readonly PresetOption[] | null>>> = {};
        for (const { key } of pickers) {
            requests[key] = this.requestPresets(key).pipe(
                catchError(() => {
                    failed = true;
                    return of(null);
                })
            );
        }
        return forkJoin(requests).pipe(
            tap(() => {
                if (failed) this.toastService.error('Failed to load filter presets.');
            })
        );
    }

    private requestPresets(key: PresetKey): Observable<readonly PresetOption[]> {
        switch (key) {
            case 'flow_preset_id':
                return this.flowPresetsApi.getPresets();
            case 'tool_preset_id':
                return this.toolPresetsApi.getPresets();
            case 'audit_sessions_preset_id':
                return this.auditPresetsApi.getPresets('sessions').pipe(map(toAuditOptions));
            case 'audit_user_actions_preset_id':
                return this.auditPresetsApi.getPresets('user_actions').pipe(map(toAuditOptions));
        }
    }
}

function sameKeys(previous: readonly PresetPicker[], next: readonly PresetPicker[]): boolean {
    return previous.length === next.length && previous.every((picker, index) => picker.key === next[index].key);
}

/** A colleague's shared audit preset says who shared it; the user's own needs no word. */
function toAuditOptions(presets: AuditPreset[]): PresetOption[] {
    return presets.map((preset) => ({
        id: preset.id,
        name: preset.name,
        sharedBy: preset.is_owner ? undefined : preset.created_by_name,
    }));
}
