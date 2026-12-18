import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { LabelSidebarComponent } from '@shared/components';
import { ActionCode, ListPreferences } from '@shared/models';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A, PROFILE_URL } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToolFilterPreset } from '../../models/tool-filter-preset.model';
import { ToolsLabelsStorageService } from '../../services/tools-labels-storage.service';
import { SelectedToolMeta, ToolsViewStorageService } from '../../services/tools-view-storage.service';
import { ToolsBulkActionsMenuComponent } from './components/tools-bulk-actions-menu/tools-bulk-actions-menu.component';
import { ToolsFilterSidebarComponent } from './components/tools-filter-sidebar/tools-filter-sidebar.component';
import { ToolsListPageComponent } from './tools-list-page.component';

const PRESETS_URL = '/api/tool-filter-presets/';
const DEFAULT_PRESET_ID = 9;

// Saved sorted Z to A: the sort the user chose wins, the preset brings only its filter.
const favoritesPreset: ToolFilterPreset = {
    id: DEFAULT_PRESET_ID,
    name: 'Favorites',
    filter_body: { showFavoriteOnly: true, sortOrder: 'name_desc' },
    created_at: '2026-10-30T10:00:00Z',
    updated_at: '2026-10-30T10:00:00Z',
};

// jsdom has no ResizeObserver; the header's overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

@Component({ template: '' })
class ElsewhereComponent {}

describe('ToolsListPageComponent list preferences', () => {
    let harness: RouterTestingHarness;
    let http: HttpTestingController;

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { path: 'tools', component: ToolsListPageComponent },
                    { path: 'elsewhere', component: ElsewhereComponent },
                ]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORGANIZATION_A.id } },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, setSuperadmin: vi.fn() },
                },
                {
                    provide: ToolsLabelsStorageService,
                    useValue: { activeLabelFilter: signal('all'), labels: signal([]), setActiveLabelFilter: vi.fn() },
                },
            ],
        });
        // The labels and the panels load their own data; these tests are about how the page opens.
        TestBed.overrideComponent(ToolsListPageComponent, {
            remove: { imports: [LabelSidebarComponent, ToolsFilterSidebarComponent, ToolsBulkActionsMenuComponent] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        http = TestBed.inject(HttpTestingController);
        harness = await RouterTestingHarness.create();
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    function signInWithLists(lists: Partial<ListPreferences>): void {
        const user = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne(PROFILE_URL).flush({
            ...user,
            preferences: { ...user.preferences, lists: { ...user.preferences.lists, ...lists } },
        });
    }

    function page(): HTMLElement {
        return harness.routeNativeElement!;
    }

    function flushPresets(presets: ToolFilterPreset[]): void {
        http.expectOne((request) => request.url === PRESETS_URL).flush({
            count: presets.length,
            next: null,
            previous: null,
            results: presets,
        });
        harness.detectChanges();
    }

    /** The bulk actions trigger opens a menu too; the sort trigger is the last one. */
    function sortTrigger(): HTMLButtonElement {
        return Array.from(page().querySelectorAll<HTMLButtonElement>('button.menu-trigger[aria-haspopup="menu"]')).at(
            -1
        )!;
    }

    function pickSort(label: string): void {
        sortTrigger().click();
        harness.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.sort-menu .menu-item'))
            .find((item) => item.textContent!.trim() === label)!
            .click();
        harness.detectChanges();
    }

    function filterCount(): string | null {
        return page().querySelector('.filter-count')?.textContent?.trim() ?? null;
    }

    function type(text: string): void {
        const search = page().querySelector<HTMLInputElement>('.search__input')!;
        search.value = text;
        search.dispatchEvent(new Event('input'));
        harness.detectChanges();
    }

    it('applies my default preset', async () => {
        signInWithLists({ tool_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/tools');

        flushPresets([favoritesPreset]);

        expect(filterCount()).toBe('(1)');
    });

    it('my default preset keeps my last sort', async () => {
        signInWithLists({ tool_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/tools');
        flushPresets([favoritesPreset]);
        pickSort('Name A to Z');
        await harness.navigateByUrl('/elsewhere');

        await harness.navigateByUrl('/tools');
        flushPresets([favoritesPreset]);

        expect(sortTrigger().textContent!.trim()).toBe('Name A to Z');
        expect(filterCount()).toBe('(1)');
    });

    it('my default preset keeps a sort I pick while it loads', async () => {
        signInWithLists({ tool_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/tools');

        pickSort('Most Used');
        flushPresets([favoritesPreset]);

        expect(sortTrigger().textContent!.trim()).toBe('Most Used');
        expect(filterCount()).toBe('(1)');
    });

    it('my default preset does not replace a search I type while it loads', async () => {
        signInWithLists({ tool_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/tools');

        type('weather');
        flushPresets([favoritesPreset]);

        expect(filterCount()).toBeNull();
        expect(page().querySelector<HTMLInputElement>('.search__input')!.value).toBe('weather');
    });
});

const ALL: ActionCode[] = [ActionCode.Read, ActionCode.Update, ActionCode.Export, ActionCode.Delete];

/** The page with these tools selected; the role grants everything, so only each tool's own actions can refuse. */
function pageWithSelection(selected: SelectedToolMeta[]): ToolsListPageComponent {
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: ActiveOrgService, useValue: { activeOrgId: () => ORGANIZATION_A.id } },
            { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
        ],
    });
    // The bulk actions the menu offers are under test, not their rendering in the overlay.
    TestBed.overrideComponent(ToolsListPageComponent, {
        set: { template: '', templateUrl: undefined, styleUrls: [], imports: [] },
    });
    const viewState = TestBed.inject(ToolsViewStorageService);
    viewState.selectMany(selected.map((tool) => tool.id));
    viewState.setSelectedToolsMeta(selected);
    return TestBed.createComponent(ToolsListPageComponent).componentInstance;
}

function isOffered(page: ToolsListPageComponent, label: string): boolean {
    const action = page.bulkActions().find((candidate) => candidate.label === label);
    expect(action, `a "${label}" bulk action`).toBeDefined();
    return action!.isPermitted;
}

describe('ToolsListPageComponent bulk actions on tools with their own actions', () => {
    afterEach(() => TestBed.inject(ToolsViewStorageService).clear());

    it.each([
        {
            case: 'every selected tool allows everything',
            second: ALL,
            exportOffered: true,
            deleteOffered: true,
            labelsOffered: true,
        },
        {
            case: 'one selected tool the user may only view',
            second: [ActionCode.Read],
            exportOffered: false,
            deleteOffered: false,
            labelsOffered: false,
        },
        {
            case: 'one selected tool the user may export but not edit or delete',
            second: [ActionCode.Read, ActionCode.Export],
            exportOffered: true,
            deleteOffered: false,
            labelsOffered: false,
        },
        {
            case: 'one selected tool without its own actions (the role decides)',
            second: undefined,
            exportOffered: true,
            deleteOffered: true,
            labelsOffered: true,
        },
    ])('$case', ({ second, exportOffered, deleteOffered, labelsOffered }) => {
        const page = pageWithSelection([
            { id: 1, labels: [], entity_actions_allowed: ALL },
            { id: 2, labels: [], entity_actions_allowed: second },
        ]);

        expect(isOffered(page, 'Export selected')).toBe(exportOffered);
        expect(isOffered(page, 'Delete All Selected')).toBe(deleteOffered);
        expect(page.canUpdateSelectedTools()).toBe(labelsOffered);
    });
});
