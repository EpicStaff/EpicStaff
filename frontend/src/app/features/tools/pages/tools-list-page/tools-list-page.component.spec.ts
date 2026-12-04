import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { SelectedToolMeta, ToolsViewStorageService } from '../../services/tools-view-storage.service';
import { ToolsListPageComponent } from './tools-list-page.component';

const ALL: ActionCode[] = [ActionCode.Read, ActionCode.Update, ActionCode.Export, ActionCode.Delete];

/** The page with these tools selected; the role grants everything, so only each tool's own actions can refuse. */
function pageWithSelection(selected: SelectedToolMeta[]): ToolsListPageComponent {
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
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
