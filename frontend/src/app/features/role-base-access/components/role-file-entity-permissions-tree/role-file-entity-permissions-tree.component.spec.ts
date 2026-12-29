import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import {
    ActionCode,
    CatalogResourceType,
    CatalogResponse,
    OwnRuleSummary,
    ResourceCode,
    RoleFileEntityPermissionRow,
} from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import { roleAccessResources } from '../../utils/role-access.util';
import { RoleFileEntityPermissionsTreeComponent } from './role-file-entity-permissions-tree.component';

const { Create, Read, Update } = ActionCode;

const FILES_URL = 'http://api/admin/roles/7/entity-permissions/files/';
/** The catalog's `entity_actions` of files: no Create, which only a folder holds. */
const FILE_ACTIONS: readonly ActionCode[] = [Read, Update];
const ALL_EDITABLE = [Create, Read, Update];

/** Columns in catalog order: Create, View, Edit. */
const CATALOG: CatalogResponse = {
    actions: [
        { code: Create, label: 'Create', bit: 2 },
        { code: Read, label: 'View', bit: 1 },
        { code: Update, label: 'Edit', bit: 4 },
    ],
    resource_types: [
        {
            code: ResourceCode.Files,
            label: 'Storage (Files)',
            group: 'workspace',
            description: '',
            applicable_actions: [Create, Read, Update],
            platform_actions: [],
            entity_actions: [...FILE_ACTIONS],
            recommended_with: {} as CatalogResourceType['recommended_with'],
        },
    ],
};

/** The role's Default Actions of files: View. */
const SAVED = [{ resource_type: ResourceCode.Files, actions: [Read] }];

const NO_RULES: OwnRuleSummary = {
    rules: 0,
    rules_with_action: {},
    rules_without_action: {},
    has_items_without_rule: true,
};

// jsdom has no ResizeObserver; the button's collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** A file or folder (a path ending in "/", as the backend gives it); by default it follows the Default Actions. */
function item(
    overrides: Partial<RoleFileEntityPermissionRow> & Pick<RoleFileEntityPermissionRow, 'entity_id' | 'path'>
): RoleFileEntityPermissionRow {
    const isFolder = overrides.path.endsWith('/');
    const name = overrides.path.replace(/\/$/, '').split('/').pop() ?? '';
    return {
        name,
        item_type: isFolder ? 'folder' : 'file',
        actions: [Read],
        source: 'default_actions',
        editable_actions: ALL_EDITABLE,
        inherited_from: null,
        items_inside_differ: false,
        own_rules_inside: 0,
        ...overrides,
    };
}

/** Stands in for the permissions table, which projects the Default Actions row of files, with its "Reset all", into the tree. */
@Component({
    imports: [RoleFileEntityPermissionsTreeComponent],
    template: `
        <app-role-file-entity-permissions-tree
            #items
            [actions]="actions"
        >
            <div class="default-actions-stand-in">
                Future file and folder permissions
                <button
                    type="button"
                    aria-label="Reset all"
                    [disabled]="items.resetAllDisabled()"
                    (click)="items.resetAll()"
                ></button>
            </div>
        </app-role-file-entity-permissions-tree>
    `,
})
class PermissionsTableStandInComponent {
    readonly actions = FILE_ACTIONS;
}

const SEARCH_DEBOUNCE_MS = 300;
const LIMIT_NOTE = 'Showing the first 50 matches. Refine the search to see more.';

describe('RoleFileEntityPermissionsTreeComponent', () => {
    let fixture: ComponentFixture<PermissionsTableStandInComponent>;
    let http: HttpTestingController;
    let draft: RoleAccessDraft;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                { provide: PermissionsService, useValue: { catalog: signal(CATALOG) } },
                RoleAccessDraft,
                RoleAccessRowsLoader,
            ],
        });
        http = TestBed.inject(HttpTestingController);
        draft = TestBed.inject(RoleAccessDraft);
        draft.load(roleAccessResources(CATALOG), SAVED);
        fixture = TestBed.createComponent(PermissionsTableStandInComponent);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    /** Opens role 7 as the dialog does, answers the opening load of every kind but files, and shows the tree. The
     *  root folder is the opening load's, still open. */
    function render(inputs: { orgId?: number } = {}): void {
        TestBed.inject(RoleAccessRowsLoader)
            .openRole({ roleId: 7, orgId: inputs.orgId ?? null })
            .subscribe();
        for (const request of http.match((candidate) => candidate.url !== FILES_URL)) {
            request.flush({ count: 0, next: null, previous: null, results: [], own_rule_summary: NO_RULES });
        }
        fixture.detectChanges();
    }

    function expectFolderCall(parentPath: string, extra: Record<string, string> = {}): TestRequest {
        const request = http.expectOne(
            (candidate) => candidate.url === FILES_URL && candidate.params.get('parent_path') === parentPath
        );
        const params = Object.fromEntries(
            request.request.params.keys().map((key) => [key, request.request.params.get(key)])
        );
        expect(params).toEqual({ parent_path: parentPath, ...extra });
        return request;
    }

    function answer(request: TestRequest, rows: RoleFileEntityPermissionRow[]): void {
        request.flush({ results: rows, own_rule_summary: NO_RULES, more_matches: false });
        fixture.detectChanges();
    }

    function rowElement(name: string): HTMLElement {
        const found = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('app-role-access-row')
        ).find((candidate) => candidate.querySelector('.name-text')?.textContent === name);
        if (!found) throw new Error(`no row ${name}`);
        return found;
    }

    /** The box of one action of an item; a box the admin cannot tick says why after its name. */
    function box(name: string, label: string): HTMLInputElement | null {
        return rowElement(name).querySelector(`input[aria-label^="${name}: ${label}"]`);
    }

    function click(element: Element | null): void {
        (element as HTMLElement).click();
        fixture.detectChanges();
    }

    function button(label: string): HTMLButtonElement {
        return fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);
    }

    function resetIcon(name: string): HTMLButtonElement {
        return rowElement(name).querySelector<HTMLButtonElement>(`button[aria-label^="Reset ${name} to "]`)!;
    }

    /** Every hover text inside the element. */
    function hoversIn(element: HTMLElement): string[] {
        return fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .filter((tooltipHost) => element.contains(tooltipHost.nativeElement))
            .map((tooltipHost) => tooltipHost.injector.get(MatTooltip).message);
    }

    function changes() {
        return draft.payload().entity_permission_changes ?? [];
    }

    it('loads a folder the first time it opens, and not again when it is closed and reopened', () => {
        render({ orgId: 3 });
        answer(expectFolderCall('', { org_id: '3' }), [item({ entity_id: 1, path: 'hr/' })]);

        click(button('Open hr'));
        answer(expectFolderCall('hr/', { org_id: '3' }), [item({ entity_id: 2, path: 'hr/plan.csv' })]);
        expect(rowElement('plan.csv')).toBeTruthy();

        click(button('Close hr'));
        expect(() => rowElement('plan.csv')).toThrow();
        click(button('Open hr'));

        expect(rowElement('plan.csv')).toBeTruthy();
        // http.verify() in afterEach: no second call for hr/.
    });

    describe('a click on a row', () => {
        const OWN_FOLDER = item({ entity_id: 1, path: 'hr/', source: 'own', actions: [Read, Update] });
        const FILE = item({ entity_id: 3, path: 'a.csv' });

        it('opens a folder on a click on its name and closes it on a click in its name cell; the chevron follows and stays focusable', () => {
            render();
            answer(expectFolderCall(''), [OWN_FOLDER, FILE]);

            click(rowElement('hr').querySelector('.name-text'));
            answer(expectFolderCall('hr/'), [item({ entity_id: 2, path: 'hr/plan.csv' })]);

            expect(rowElement('plan.csv')).toBeTruthy();
            const chevron = button('Close hr');
            expect(chevron?.getAttribute('aria-expanded')).toBe('true');
            chevron.focus();
            expect(document.activeElement).toBe(chevron);

            // The empty space of the name cell, after the name and its tags, counts too.
            click(rowElement('hr').querySelector('.row-name'));

            expect(() => rowElement('plan.csv')).toThrow();
            expect(button('Open hr')?.getAttribute('aria-expanded')).toBe('false');
        });

        it.each([
            { case: 'a permission checkbox of a folder', target: () => box('hr', 'View') },
            { case: 'the reset icon of a folder', target: () => resetIcon('hr') },
            { case: 'the name of a file', target: () => rowElement('a.csv').querySelector('.name-text') },
        ])('does not open or close anything on a click on $case', ({ target }) => {
            render();
            answer(expectFolderCall(''), [OWN_FOLDER, FILE]);

            click(target());

            expect(http.match((candidate) => candidate.url === FILES_URL)).toEqual([]);
            expect(button('Open hr')).not.toBeNull();
        });
    });

    it('labels an item by the folder it inherits from, and follows an unsaved change of that folder', () => {
        const folder = item({ entity_id: 1, path: 'hr/', source: 'own', actions: [Read, Update] });
        const file = item({
            entity_id: 2,
            path: 'hr/plan.csv',
            source: 'inherited',
            inherited_from: 'hr/',
            actions: [Read, Update],
        });
        render();
        answer(expectFolderCall(''), [folder, item({ entity_id: 3, path: 'notes.csv' })]);
        click(button('Open hr'));
        answer(expectFolderCall('hr/'), [file]);

        expect(rowElement('plan.csv').textContent).toContain('Inherited from hr');
        expect(box('plan.csv', 'Edit')?.checked).toBe(true);
        // A top-level item that follows the future permissions carries no tag.
        expect(rowElement('notes.csv').textContent).not.toContain('Default');

        // Unticking View on the folder clears it ("No access"): the file follows the folder.
        click(box('hr', 'View'));

        expect(rowElement('plan.csv').textContent).toContain('Inherited from hr');
        expect(box('plan.csv', 'View')?.checked).toBe(false);
        expect(box('plan.csv', 'Edit')?.checked).toBe(false);
    });

    it('marks an item with its own rule "Item-specific", and says on hover what it and its reset mean', () => {
        render();
        answer(expectFolderCall(''), [item({ entity_id: 1, path: 'hr/', source: 'own', actions: [Read, Update] })]);
        click(button('Open hr'));
        answer(expectFolderCall('hr/'), [item({ entity_id: 2, path: 'hr/plan.csv', source: 'own', actions: [Read] })]);

        const tags = (name: string) =>
            Array.from(rowElement(name).querySelectorAll('span')).map((span) => span.textContent?.trim());
        expect([tags('hr'), tags('plan.csv')].map((found) => found.includes('Item-specific'))).toEqual([true, true]);
        expect(hoversIn(rowElement('hr'))).toEqual(
            expect.arrayContaining([
                'This folder has its own permissions, different from what it would inherit.',
                'Reset hr to the future file and folder permissions.',
            ])
        );
        expect(hoversIn(rowElement('plan.csv'))).toEqual(
            expect.arrayContaining([
                'This file has its own permissions, different from what it would inherit.',
                'Reset plan.csv to hr/',
            ])
        );
    });

    it('lets a folder keep Create alone ("Upload only") when View is unticked; a file shows the dash for Create', () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'inbox/', source: 'own', actions: [Read, Create] }),
            item({ entity_id: 2, path: 'a.csv' }),
        ]);

        click(box('inbox', 'View'));

        expect(changes()).toEqual([{ entity_kind: 'file', entity_id: 1, actions: [Create] }]);
        expect(rowElement('inbox').textContent).toContain('Upload only');
        const [fileCreateCell] = Array.from(rowElement('a.csv').querySelectorAll('.action-cell'));
        expect(fileCreateCell.querySelector('.empty-cell')).not.toBeNull();
        expect(fileCreateCell.querySelector('app-checkbox')).toBeNull();
        expect(box('a.csv', 'View')).not.toBeNull();
    });

    /** The hover text the box's checkbox shows. */
    function tooltipOf(name: string, label: string): string {
        const checkbox = box(name, label)!.closest('app-checkbox')!;
        const hover = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((element) => checkbox.contains(element.nativeElement));
        return hover?.injector.get(MatTooltip).message ?? '';
    }

    /** The items of an open menu, wherever the menu floats. */
    function menuItems(): HTMLElement[] {
        return Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'));
    }

    /** Every element at the level of the rows. */
    function rowLevel(): Element[] {
        return Array.from(fixture.nativeElement.querySelector('app-role-access-row').parentElement.children);
    }

    it.each([
        {
            case: 'an own file',
            rows: [item({ entity_id: 3, path: 'a.csv', source: 'own', actions: [Read, Update] })],
            name: 'a.csv',
            entityId: 3,
        },
        {
            case: 'an own folder with no rules inside',
            rows: [item({ entity_id: 1, path: 'hr/', source: 'own', actions: [Read, Update], own_rules_inside: 0 })],
            name: 'hr',
            entityId: 1,
        },
    ])('resets $case at once, with no menu', ({ rows, name, entityId }) => {
        render();
        answer(expectFolderCall(''), rows);

        click(resetIcon(name));

        expect(menuItems()).toEqual([]);
        expect(changes()).toEqual([{ entity_kind: 'file', entity_id: entityId, actions: null }]);
    });

    it.each([
        {
            rulesInside: 3,
            choice: 'Reset this folder',
            items: ['Reset this folder', 'Reset folder and 3 rules inside'],
            expected: [{ entity_kind: 'file', entity_id: 1, actions: null }],
        },
        {
            rulesInside: 3,
            choice: 'Reset folder and 3 rules inside',
            items: ['Reset this folder', 'Reset folder and 3 rules inside'],
            expected: [{ entity_kind: 'file', entity_id: 1, actions: null, include_inside: true }],
        },
        {
            rulesInside: 1,
            choice: 'Reset folder and 1 rule inside',
            items: ['Reset this folder', 'Reset folder and 1 rule inside'],
            expected: [{ entity_kind: 'file', entity_id: 1, actions: null, include_inside: true }],
        },
    ])(
        'asks how to reset a folder with $rulesInside rule(s) inside, and $choice resets it so',
        ({ rulesInside, choice, items, expected }) => {
            render();
            answer(expectFolderCall(''), [
                item({
                    entity_id: 1,
                    path: 'hr/',
                    source: 'own',
                    actions: [Read, Update],
                    own_rules_inside: rulesInside,
                }),
            ]);

            click(resetIcon('hr'));
            expect(menuItems().map((menuItem) => menuItem.textContent?.trim())).toEqual(items);
            expect(changes()).toEqual([]);

            click(menuItems().find((menuItem) => menuItem.textContent?.trim() === choice) ?? null);

            expect(changes()).toEqual(expected);
        }
    );

    it('offers the reset of the rules inside on a folder that is not "Item-specific" itself but holds 2 own rules', () => {
        render();
        answer(expectFolderCall(''), [item({ entity_id: 1, path: 'hr/', own_rules_inside: 2 })]);

        click(resetIcon('hr'));

        expect(menuItems().map((menuItem) => menuItem.textContent?.trim())).toContain(
            'Reset folder and 2 rules inside'
        );
    });

    it('inserts nothing between the rows when the reset icon of a folder with rules inside is clicked', () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', source: 'own', actions: [Read, Update], own_rules_inside: 2 }),
            item({ entity_id: 3, path: 'a.csv' }),
        ]);
        const before = rowLevel();

        click(resetIcon('hr'));

        const after = rowLevel();
        expect({ count: after.length, same: after.every((found, index) => found === before[index]) }).toEqual({
            count: before.length,
            same: true,
        });
    });

    it('"Reset all" resets every top-level folder with the rules inside and every own top-level file', () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', own_rules_inside: 2 }),
            item({ entity_id: 2, path: 'empty/' }),
            item({ entity_id: 3, path: 'a.csv', source: 'own', actions: [Read, Update] }),
            item({ entity_id: 4, path: 'b.csv' }),
        ]);

        click(fixture.nativeElement.querySelector('button[aria-label="Reset all"]'));

        expect(changes()).toEqual([
            { entity_kind: 'file', entity_id: 1, actions: null, include_inside: true },
            { entity_kind: 'file', entity_id: 3, actions: null },
        ]);
    });

    describe('search', () => {
        const HR = item({ entity_id: 1, path: 'hr/' });
        const PLANNING = item({ entity_id: 2, path: 'planning/' });
        const NOTES = item({ entity_id: 6, path: 'notes.csv' });
        const HR_2024 = item({ entity_id: 4, path: 'hr/2024/' });
        const HR_PLAN = item({ entity_id: 3, path: 'hr/plan.csv' });
        const BUDGET_PLAN = item({ entity_id: 5, path: 'hr/2024/budget-plan.csv' });
        /** What the backend gives for "plan": each match and every folder above it, once, ordered by path. */
        const PLAN_MATCHES = [HR, HR_2024, BUDGET_PLAN, HR_PLAN, PLANNING];

        beforeEach(() => vi.useFakeTimers());

        function search(term: string): void {
            const input = fixture.nativeElement.querySelector('app-search input') as HTMLInputElement;
            input.value = term;
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
            vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
            fixture.detectChanges();
        }

        function expectSearchCall(term: string): TestRequest {
            const request = http.expectOne(
                (candidate) => candidate.url === FILES_URL && candidate.params.has('search')
            );
            const params = Object.fromEntries(
                request.request.params.keys().map((key) => [key, request.request.params.get(key)])
            );
            expect(params).toEqual({ search: term });
            return request;
        }

        function answerSearch(request: TestRequest, rows: RoleFileEntityPermissionRow[], moreMatches = false): void {
            request.flush({ results: rows, own_rule_summary: NO_RULES, more_matches: moreMatches });
            fixture.detectChanges();
        }

        /** The names of the rows shown, top to bottom. */
        function rowNames(): (string | null | undefined)[] {
            return Array.from(
                fixture.nativeElement.querySelectorAll('app-role-access-row') as NodeListOf<HTMLElement>
            ).map((row) => row.querySelector('.name-text')?.textContent);
        }

        /** Answers any folder the tree loads again, from the folders it loaded before: a reload is allowed, not
         *  required. */
        function answerAnyReload(folders: Record<string, RoleFileEntityPermissionRow[]>): void {
            for (const request of http.match((candidate) => candidate.url === FILES_URL)) {
                const parentPath = request.request.params.get('parent_path') ?? '';
                request.flush({ results: folders[parentPath] ?? [], own_rule_summary: NO_RULES, more_matches: false });
            }
            fixture.detectChanges();
        }

        it('shows the matches as a tree: each folder above them once and open, a matched folder closed', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);

            search('plan');
            answerSearch(expectSearchCall('plan'), PLAN_MATCHES);

            expect(rowNames()).toEqual(['hr', '2024', 'budget-plan.csv', 'plan.csv', 'planning']);
            expect(button('Close hr')).not.toBeNull();
            expect(button('Close 2024')).not.toBeNull();
            expect(button('Open planning')).not.toBeNull();
            expect(fixture.nativeElement.textContent).not.toContain(LIMIT_NOTE);
        });

        it('opens a matched folder to its whole content, loaded as a folder', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);
            search('plan');
            answerSearch(expectSearchCall('plan'), PLAN_MATCHES);

            click(button('Open planning'));
            answer(expectFolderCall('planning/'), [
                item({ entity_id: 7, path: 'planning/q1.csv' }),
                item({ entity_id: 8, path: 'planning/notes.txt' }),
            ]);

            expect(rowNames()).toEqual([
                'hr',
                '2024',
                'budget-plan.csv',
                'plan.csv',
                'planning',
                'q1.csv',
                'notes.txt',
            ]);
        });

        it('says when more than 50 items match', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);

            search('plan');
            answerSearch(expectSearchCall('plan'), PLAN_MATCHES, true);

            // The only note under the search: "Reset all" explains itself on its own hover.
            const notes = Array.from(
                fixture.nativeElement.querySelectorAll('app-role-items-toolbar p') as NodeListOf<HTMLElement>
            ).map((note) => note.textContent?.trim());
            expect(notes).toEqual([LIMIT_NOTE]);
        });

        it('shows the tree as it was once the search is cleared, with the ticks made on search rows, each saved once', () => {
            const folders = { '': [HR, PLANNING, NOTES], 'hr/': [HR_2024, HR_PLAN] };
            render();
            answer(expectFolderCall(''), folders['']);
            click(button('Open hr'));
            answer(expectFolderCall('hr/'), folders['hr/']);

            search('plan');
            answerSearch(expectSearchCall('plan'), PLAN_MATCHES);
            click(box('plan.csv', 'Edit'));
            click(box('budget-plan.csv', 'Edit'));
            search('');
            answerAnyReload(folders);

            expect(rowNames()).toEqual(['hr', '2024', 'plan.csv', 'planning', 'notes.csv']);
            expect(button('Close hr')).not.toBeNull();
            expect(button('Open 2024')).not.toBeNull();
            expect(box('plan.csv', 'Edit')?.checked).toBe(true);

            click(button('Open 2024'));
            answer(expectFolderCall('hr/2024/'), [BUDGET_PLAN]);

            expect(box('budget-plan.csv', 'Edit')?.checked).toBe(true);
            expect([...changes()].sort((first, second) => first.entity_id - second.entity_id)).toEqual([
                { entity_kind: 'file', entity_id: 3, actions: [Read, Update] },
                { entity_kind: 'file', entity_id: 5, actions: [Read, Update] },
            ]);
        });

        it('shows a match whose folder above is not in the result under the nearest folder that is, else at the top', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);

            search('plan');
            // hr/2024/ and locked/ are not given (the admin cannot view them).
            answerSearch(expectSearchCall('plan'), [
                HR,
                BUDGET_PLAN,
                item({ entity_id: 9, path: 'locked/old-plan.csv' }),
            ]);

            expect(rowNames()).toEqual(['hr', 'budget-plan.csv', 'old-plan.csv']);
            click(button('Close hr'));
            expect(rowNames()).toEqual(['hr', 'old-plan.csv']);
        });

        it('asks again for the search when Retry is pressed after it failed', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);
            search('plan');
            expectSearchCall('plan').flush('Server error', { status: 500, statusText: 'Server Error' });
            fixture.detectChanges();

            const retry = Array.from(
                fixture.nativeElement.querySelectorAll('[role="alert"] button') as NodeListOf<HTMLButtonElement>
            ).find((candidate) => candidate.textContent?.trim() === 'Retry');
            click(retry ?? null);
            answerSearch(expectSearchCall('plan'), PLAN_MATCHES);

            expect(rowNames()).toEqual(['hr', '2024', 'budget-plan.csv', 'plan.csv', 'planning']);
        });

        it('keeps the Default Actions row and says "No items" when nothing matches', () => {
            render();
            answer(expectFolderCall(''), [HR, PLANNING, NOTES]);

            search('zzz');
            answerSearch(expectSearchCall('zzz'), []);

            expect(rowNames()).toEqual([]);
            expect(fixture.nativeElement.textContent).toContain('No items');
            expect(fixture.nativeElement.querySelector('.default-actions-stand-in')).not.toBeNull();
        });
    });

    it('lets the admin take away an action they do not hold, and greys it once it is off', () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 3, path: 'a.csv', source: 'own', actions: [Read, Update], editable_actions: [Read] }),
        ]);

        expect(box('a.csv', 'Edit')?.disabled).toBe(false);
        click(box('a.csv', 'Edit'));

        expect(changes()).toEqual([{ entity_kind: 'file', entity_id: 3, actions: [Read] }]);
        expect(box('a.csv', 'Edit')?.checked).toBe(false);
        expect(box('a.csv', 'Edit')?.disabled).toBe(true);
        expect(tooltipOf('a.csv', 'Edit')).toBe("You don't have Edit on this item, so you can't give it");
    });

    it('clears every action of a file when View is unticked on it', () => {
        render();
        answer(expectFolderCall(''), [item({ entity_id: 9, path: 'a.csv', source: 'own', actions: [Read, Update] })]);

        click(box('a.csv', 'View'));

        expect(changes()).toEqual([{ entity_kind: 'file', entity_id: 9, actions: [] }]);
    });
});
