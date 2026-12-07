import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import {
    ActionCode,
    ActivePermissions,
    GeneralPreferences,
    GetMeResponse,
    ListPreferences,
    ResourceCode,
} from '@shared/models';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { PREFERENCES_SAVE_DEBOUNCE_MS } from '../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../services/config';
import { AuditDomainName } from '../../../../../../audit/models/audit-domain.models';
import { GeneralSectionComponent } from './general-section.component';

const GENERAL_URL = '/api/profile/preferences/general/';
const LISTS_URL = '/api/profile/preferences/lists/';
const FLOW_PRESETS_URL = '/api/flow-filter-presets/';
const TOOL_PRESETS_URL = '/api/tool-filter-presets/';
const AUDIT_PRESETS_URL = '/api/audit-filter-presets/';

const BROWSER_ZONE = 'Asia/Tokyo';
const BROWSER_OPTION = 'Use browser timezone (Asia/Tokyo)';
const ROWS_PER_PAGE = 'Rows per page';

const NO_GENERAL_PREFERENCES: GeneralPreferences = {
    display_timezone: null,
    default_timezone: null,
    chat_send_key: 'enter',
};

const NO_LIST_PREFERENCES: ListPreferences = {
    page_size: null,
    flow_preset_id: {},
    tool_preset_id: {},
    audit_sessions_preset_id: {},
    audit_user_actions_preset_id: {},
};

interface PresetLists {
    readonly flows: readonly unknown[] | 'fails';
    readonly tools: readonly unknown[] | 'fails';
    readonly auditSessions: readonly unknown[] | 'fails';
    readonly auditActions: readonly unknown[] | 'fails';
}

/** Each preset list: the resource a user must read to have its picker, its row, and the request that loads it. */
const PRESET_LISTS = [
    { list: 'flows', resource: ResourceCode.Flows, label: 'Flows preset', url: FLOW_PRESETS_URL },
    { list: 'tools', resource: ResourceCode.Tools, label: 'Tools preset', url: TOOL_PRESETS_URL },
    {
        list: 'auditSessions',
        resource: ResourceCode.Audit,
        label: 'Audit sessions preset',
        url: AUDIT_PRESETS_URL,
        domain: 'sessions',
    },
    {
        list: 'auditActions',
        resource: ResourceCode.UserAudit,
        label: 'Audit actions preset',
        url: AUDIT_PRESETS_URL,
        domain: 'user_actions',
    },
] as const satisfies readonly {
    list: keyof PresetLists;
    resource: ResourceCode;
    label: string;
    url: string;
    domain?: string;
}[];

/** What `GET /permissions/me/` answers: read on everything but `unreadable`. */
function permissionsWithout(unreadable: readonly ResourceCode[]): ActivePermissions {
    const permissions = {} as Record<ResourceCode, ActionCode[]>;
    for (const resource of Object.values(ResourceCode)) {
        permissions[resource] = unreadable.includes(resource) ? [] : [ActionCode.Read];
    }
    return { org_id: ORGANIZATION_A.id, is_superadmin: false, role: { id: 3, name: 'Member' }, permissions };
}

const PRESETS: PresetLists = {
    flows: [
        { id: 4, name: 'My running flows' },
        { id: 5, name: 'My failed flows' },
    ],
    tools: [{ id: 6, name: 'My MCP tools' }],
    auditSessions: [
        { id: 7, name: 'My sessions', is_owner: true, is_shared: false, created_by_name: 'Jane Doe' },
        { id: 8, name: 'Team sessions', is_owner: false, is_shared: true, created_by_name: 'John Roe' },
    ],
    auditActions: [{ id: 9, name: 'My actions', is_owner: true, is_shared: false, created_by_name: 'Jane Doe' }],
};

// jsdom has no ResizeObserver; the pickers' overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('GeneralSectionComponent', () => {
    let fixture: ComponentFixture<GeneralSectionComponent>;
    let http: HttpTestingController;
    /** What the user answers "Reset to defaults?" with. */
    let confirmsReset: boolean;

    beforeEach(() => {
        confirmsReset = true;
        localStorage.clear();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // Timers only: faking Date also swaps in its own Intl.DateTimeFormat, which the browser-zone stub can't reach.
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(confirmsReset) } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        localStorage.clear();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => element.remove());
    });

    function presetList(url: string, domain?: string): (request: HttpRequest<unknown>) => boolean {
        return (request) =>
            request.method === 'GET' &&
            request.url === url &&
            (domain === undefined || request.params.get('domain') === domain);
    }

    function answerPresets(matcher: (request: HttpRequest<unknown>) => boolean, list: readonly unknown[] | 'fails') {
        const request = http.expectOne(matcher);
        if (list === 'fails') request.flush(null, { status: 500, statusText: 'Server Error' });
        else request.flush({ count: list.length, next: null, previous: null, results: list });
    }

    /**
     * Renders the tab and answers the preset lists it may load: not the ones of the resources in `unreadable`, which the
     * user may not read, nor of the audit domains in `switchedOff`, which the deployment runs without.
     */
    function render(
        stored: { general?: Partial<GeneralPreferences>; lists?: Partial<ListPreferences> } = {},
        presets: Partial<PresetLists> = {},
        unreadable: readonly ResourceCode[] = [],
        switchedOff: readonly AuditDomainName[] = []
    ): void {
        const config = TestBed.inject(ConfigService) as { isSessionAuditEnabled: boolean; isUserAuditEnabled: boolean };
        config.isSessionAuditEnabled = !switchedOff.includes('sessions');
        config.isUserAuditEnabled = !switchedOff.includes('user_actions');
        vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({
            timeZone: BROWSER_ZONE,
        } as Intl.ResolvedDateTimeFormatOptions);
        const user: GetMeResponse = memberOf(ORGANIZATION_A, ORGANIZATION_B);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(PermissionsService).setActivePermissions(permissionsWithout(unreadable));
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: {
                ...user.preferences,
                general: { ...NO_GENERAL_PREFERENCES, ...stored.general },
                lists: { ...NO_LIST_PREFERENCES, ...stored.lists },
            },
        });
        fixture = TestBed.createComponent(GeneralSectionComponent);
        fixture.detectChanges();
        answerPresetLists({ ...PRESETS, ...presets }, unreadable, switchedOff);
    }

    function answerPresetLists(
        lists: PresetLists,
        unreadable: readonly ResourceCode[] = [],
        switchedOff: readonly AuditDomainName[] = []
    ): void {
        for (const { list, resource, url, ...rest } of PRESET_LISTS) {
            if (unreadable.includes(resource)) continue;
            if ('domain' in rest && switchedOff.includes(rest.domain)) continue;
            answerPresets(presetList(url, 'domain' in rest ? rest.domain : undefined), lists[list]);
        }
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function referencedText(ids: string | null): string | undefined {
        return ids === null ? undefined : element().querySelector(`#${ids}`)?.textContent?.trim();
    }

    /** The group the visible label names, found the way assistive tech finds it. */
    function group(label: string): HTMLElement {
        return Array.from(element().querySelectorAll<HTMLElement>('[role="group"][aria-labelledby]')).find(
            (candidate) => referencedText(candidate.getAttribute('aria-labelledby')) === label
        )!;
    }

    /** The row labelled `label`. */
    function row(label: string): HTMLElement {
        return Array.from(element().querySelectorAll<HTMLElement>('app-settings-row')).find(
            (candidate) => candidate.querySelector('.settings-row__label')?.textContent?.trim() === label
        )!;
    }

    function zonePicker(label: string): HTMLElement {
        return group(label).querySelector('app-timezone-selector')!;
    }

    function pickZone(label: string, zone: string): void {
        zonePicker(label).querySelector<HTMLButtonElement>('.tz-selector__btn')!.click();
        fixture.detectChanges();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.tz-selector__option')).find(
            (candidate) => candidate.querySelector('.tz-selector__iana')?.textContent?.trim() === zone
        )!;
        option.click();
        fixture.detectChanges();
    }

    function numberInput(label: string): HTMLInputElement {
        return element().querySelector<HTMLInputElement>(`app-settings-number-input input[aria-label="${label}"]`)!;
    }

    function typeNumber(label: string, text: string): void {
        const input = numberInput(label);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function hasRow(label: string): boolean {
        return Array.from(element().querySelectorAll('app-settings-row .settings-row__label')).some(
            (rowLabel) => rowLabel.textContent?.trim() === label
        );
    }

    function presetTrigger(label: string): HTMLButtonElement | null {
        return row(label).querySelector<HTMLButtonElement>('app-select .selector__btn');
    }

    function openPresetPicker(label: string): string[] {
        presetTrigger(label)!.click();
        fixture.detectChanges();
        // The name and the tip are sibling spans laid out by CSS, so read them apart rather than through textContent,
        // which runs them together.
        return Array.from(document.querySelectorAll<HTMLElement>('.selector__option')).map((option) =>
            Array.from(option.querySelectorAll<HTMLElement>('.selector__text, .selector__tip'))
                .map((part) => part.textContent?.trim() ?? '')
                .join(' ')
        );
    }

    function pickPreset(label: string, option: string): void {
        presetTrigger(label)!.click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
            .find((candidate) => candidate.textContent?.includes(option))!
            .click();
        fixture.detectChanges();
    }

    /** "Clear" under the open list: the picker offers no "None" option of its own. */
    function clearPreset(label: string): void {
        presetTrigger(label)!.click();
        fixture.detectChanges();
        document.querySelector<HTMLButtonElement>('.selector__footer button')!.click();
        fixture.detectChanges();
    }

    function resetButton(label: string): HTMLButtonElement {
        return row(label).querySelector<HTMLButtonElement>(`button[aria-label="Reset ${label} to default"]`)!;
    }

    function headerReset(): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.settings-section__actions button')).find(
            (button) => button.textContent?.includes('Reset to defaults')
        )!;
    }

    function savedBody(url: string): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url });
        const stored = url === LISTS_URL ? NO_LIST_PREFERENCES : NO_GENERAL_PREFERENCES;
        save.flush({ ...stored, ...(save.request.body as object) });
        fixture.detectChanges();
        return save.request.body;
    }

    function expectNoSave(): void {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectNone({ method: 'PATCH', url: GENERAL_URL });
        http.expectNone({ method: 'PATCH', url: LISTS_URL });
    }

    describe('timezones', () => {
        it.each([
            { label: 'Display timezone', option: 'America/New_York', saved: { display_timezone: 'America/New_York' } },
            { label: 'Default timezone', option: 'America/New_York', saved: { default_timezone: 'America/New_York' } },
            // "Use browser timezone" is stored as no zone of its own.
            { label: 'Display timezone', option: BROWSER_OPTION, saved: { display_timezone: null } },
            { label: 'Default timezone', option: BROWSER_OPTION, saved: { default_timezone: null } },
        ])('saves "$option" picked as $label', ({ label, option, saved }) => {
            render({ general: { display_timezone: 'Europe/Kyiv', default_timezone: 'Europe/Kyiv' } });

            pickZone(label, option);

            expect(savedBody(GENERAL_URL)).toEqual(saved);
        });

        it('saves nothing when the stored zone is picked again', () => {
            render({ general: { display_timezone: 'Europe/Kyiv' } });

            pickZone('Display timezone', 'Europe/Kyiv');

            expectNoSave();
        });
    });

    describe('lists', () => {
        it.each(['10', '100'])('rows per page %s is saved in the lists section', (text) => {
            render();

            typeNumber(ROWS_PER_PAGE, text);

            expect(savedBody(LISTS_URL)).toEqual({ page_size: Number(text) });
        });

        it.each(['5', '110', '15'])('rows per page %s is not saved', (text) => {
            render();

            typeNumber(ROWS_PER_PAGE, text);

            expectNoSave();
        });

        it('clearing a stored page size saves the table default', () => {
            render({ lists: { page_size: 50 } });

            typeNumber(ROWS_PER_PAGE, '');

            expect(savedBody(LISTS_URL)).toEqual({ page_size: null });
        });

        it('the page size reset saves the table default', () => {
            render({ lists: { page_size: 50 } });

            resetButton(ROWS_PER_PAGE).click();
            fixture.detectChanges();

            expect(savedBody(LISTS_URL)).toEqual({ page_size: null });
        });

        it.each([
            { label: 'Flows preset', option: 'My failed flows', saved: { flow_preset_id: { [ORGANIZATION_A.id]: 5 } } },
            { label: 'Tools preset', option: 'My MCP tools', saved: { tool_preset_id: { [ORGANIZATION_A.id]: 6 } } },
            {
                label: 'Audit sessions preset',
                option: 'Team sessions',
                saved: { audit_sessions_preset_id: { [ORGANIZATION_A.id]: 8 } },
            },
            {
                label: 'Audit actions preset',
                option: 'My actions',
                saved: { audit_user_actions_preset_id: { [ORGANIZATION_A.id]: 9 } },
            },
        ])('picking $option as the $label saves it for the active org only: $saved', ({ label, option, saved }) => {
            render({ lists: { flow_preset_id: { [ORGANIZATION_B.id]: 40 } } });

            pickPreset(label, option);

            expect(savedBody(LISTS_URL)).toEqual(saved);
        });

        it("Clear clears the active org's preset only", () => {
            render({ lists: { flow_preset_id: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 40 } } });

            clearPreset('Flows preset');

            expect(savedBody(LISTS_URL)).toEqual({ flow_preset_id: { [ORGANIZATION_A.id]: null } });
        });

        it.each(PRESET_LISTS)(
            'offers no $label and loads no presets for it to a user who may not read $resource',
            ({ resource, label, url, ...rest }) => {
                render({}, {}, [resource]);

                http.expectNone(presetList(url, 'domain' in rest ? rest.domain : undefined));
                expect(hasRow(label)).toBe(false);
                for (const other of PRESET_LISTS.filter((candidate) => candidate.label !== label)) {
                    expect(hasRow(other.label)).toBe(true);
                }
            }
        );

        it.each([
            { domain: 'sessions', label: 'Audit sessions preset', other: 'Audit actions preset' },
            { domain: 'user_actions', label: 'Audit actions preset', other: 'Audit sessions preset' },
        ] as const)(
            'offers no $label and loads no presets for it when the deployment runs without $domain audit',
            ({ domain, label, other }) => {
                render({}, {}, [], [domain]);

                http.expectNone(presetList(AUDIT_PRESETS_URL, domain));
                expect(hasRow(label)).toBe(false);
                expect(hasRow(other)).toBe(true);
            }
        );

        // A reload of the signed-in user can move them to another org while the page stays open.
        it("offers and saves the new org's presets only, after an org switch", () => {
            render();

            TestBed.inject(ActiveOrgService).set(ORGANIZATION_B.id);
            fixture.detectChanges();

            // Org A's presets are gone while org B's load: a pick now would be stored under org B.
            expect(openPresetPicker('Flows preset')).toEqual([]);
            document.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
            fixture.detectChanges();

            answerPresetLists({ ...PRESETS, flows: [{ id: 40, name: 'Org B flows' }] });
            pickPreset('Flows preset', 'Org B flows');

            expect(savedBody(LISTS_URL)).toEqual({ flow_preset_id: { [ORGANIZATION_B.id]: 40 } });
        });
    });

    describe('"Reset to defaults"', () => {
        it('clears the timezones and the lists, the presets of the active org only', () => {
            render({
                general: { display_timezone: 'Europe/Kyiv', default_timezone: 'America/New_York' },
                lists: {
                    page_size: 50,
                    flow_preset_id: { [ORGANIZATION_A.id]: 4, [ORGANIZATION_B.id]: 40 },
                    audit_sessions_preset_id: { [ORGANIZATION_A.id]: 8 },
                },
            });

            headerReset().click();
            fixture.detectChanges();

            vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
            const generalSave = http.expectOne({ method: 'PATCH', url: GENERAL_URL });
            const listsSave = http.expectOne({ method: 'PATCH', url: LISTS_URL });
            expect(generalSave.request.body).toEqual({ display_timezone: null, default_timezone: null });
            expect(listsSave.request.body).toEqual({
                page_size: null,
                flow_preset_id: { [ORGANIZATION_A.id]: null },
                tool_preset_id: { [ORGANIZATION_A.id]: null },
                audit_sessions_preset_id: { [ORGANIZATION_A.id]: null },
                audit_user_actions_preset_id: { [ORGANIZATION_A.id]: null },
            });
            generalSave.flush(NO_GENERAL_PREFERENCES);
            listsSave.flush({ ...NO_LIST_PREFERENCES, flow_preset_id: { [ORGANIZATION_B.id]: 40 } });
        });

        it('keeps the preset of a list the user may not read', () => {
            render({ lists: { page_size: 50, audit_sessions_preset_id: { [ORGANIZATION_A.id]: 7 } } }, {}, [
                ResourceCode.Audit,
                ResourceCode.UserAudit,
            ]);

            headerReset().click();
            fixture.detectChanges();

            expect(savedBody(LISTS_URL)).toEqual({
                page_size: null,
                flow_preset_id: { [ORGANIZATION_A.id]: null },
                tool_preset_id: { [ORGANIZATION_A.id]: null },
            });
        });

        it('leaves the chat send key alone: the Shortcuts tab sets it', () => {
            render({ general: { display_timezone: 'Europe/Kyiv', chat_send_key: 'ctrl_enter' } });

            headerReset().click();
            fixture.detectChanges();

            expect(savedBody(GENERAL_URL)).toEqual({ display_timezone: null, default_timezone: null });
            http.expectOne({ method: 'PATCH', url: LISTS_URL }).flush(NO_LIST_PREFERENCES);
        });

        it('changes nothing when the user cancels', () => {
            render({ general: { display_timezone: 'Europe/Kyiv' }, lists: { page_size: 50 } });
            confirmsReset = false;

            headerReset().click();
            fixture.detectChanges();

            expectNoSave();
        });
    });
});
