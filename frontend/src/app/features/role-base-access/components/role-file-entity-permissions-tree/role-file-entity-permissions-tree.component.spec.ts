import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import {
    ActionCode,
    CatalogAction,
    EntityKind,
    EntityPermissionChange,
    RoleFileEntityPermissionRow,
} from '@shared/models';

import { ConfigService } from '../../../../services/config';
import { RoleFileEntityPermissionsTreeComponent } from './role-file-entity-permissions-tree.component';

const FILES_URL = 'http://api/admin/roles/7/entity-permissions/files/';
/** The catalog's `entity_actions` of files: no Create. */
const COLUMNS: CatalogAction[] = [
    { code: ActionCode.Read, label: 'View', bit: 1 },
    { code: ActionCode.Update, label: 'Edit', bit: 4 },
];
const ALL_EDITABLE = [ActionCode.Create, ActionCode.Read, ActionCode.Update];

type RuleChange = {
    entityKind: EntityKind;
    entityId: number;
    actions: ActionCode[] | null;
    includeInside?: boolean;
};

// jsdom has no ResizeObserver; the button's collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function item(
    overrides: Partial<RoleFileEntityPermissionRow> & Pick<RoleFileEntityPermissionRow, 'entity_id' | 'path'>
): RoleFileEntityPermissionRow {
    const isFolder = overrides.path.endsWith('/');
    const name = overrides.path.replace(/\/$/, '').split('/').pop() ?? '';
    return {
        name,
        item_type: isFolder ? 'folder' : 'file',
        actions: [],
        source: 'default_actions',
        editable_actions: ALL_EDITABLE,
        inherited_from: null,
        items_inside_differ: false,
        own_rules_inside: 0,
        ...overrides,
    };
}

describe('RoleFileEntityPermissionsTreeComponent', () => {
    let fixture: ComponentFixture<RoleFileEntityPermissionsTreeComponent>;
    let http: HttpTestingController;
    let emitted: RuleChange[];

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(RoleFileEntityPermissionsTreeComponent);
        emitted = [];
        fixture.componentInstance.ruleChange.subscribe((change) => emitted.push(change));
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    function render(inputs: { pendingChanges?: EntityPermissionChange[]; orgId?: number | null } = {}): void {
        fixture.componentRef.setInput('roleId', 7);
        fixture.componentRef.setInput('actions', COLUMNS);
        fixture.componentRef.setInput('defaultActions', new Set([ActionCode.Read]));
        fixture.componentRef.setInput('pendingChanges', inputs.pendingChanges ?? []);
        fixture.componentRef.setInput('orgId', inputs.orgId ?? null);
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
        request.flush({ results: rows });
        fixture.detectChanges();
    }

    function rowElement(name: string): HTMLElement {
        const found = [...fixture.nativeElement.querySelectorAll('[role="row"]')].find(
            (element: HTMLElement) => element.querySelector('.name-text')?.textContent === name
        );
        if (!found) throw new Error(`no row ${name}`);
        return found as HTMLElement;
    }

    function box(name: string, label: string): HTMLInputElement | null {
        return rowElement(name).querySelector(`input[aria-label="${name}: ${label}"]`);
    }

    function click(element: Element | null): void {
        (element as HTMLElement).click();
        fixture.detectChanges();
    }

    function button(label: string): HTMLButtonElement {
        return fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);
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

    it('labels an item by the folder it inherits from, and follows an unsaved change of that folder', () => {
        const folder = item({
            entity_id: 1,
            path: 'hr/',
            source: 'own',
            actions: [ActionCode.Read, ActionCode.Update],
        });
        const file = item({
            entity_id: 2,
            path: 'hr/plan.csv',
            source: 'inherited',
            inherited_from: 'hr/',
            actions: [ActionCode.Read, ActionCode.Update],
        });
        render();
        answer(expectFolderCall(''), [folder, item({ entity_id: 3, path: 'notes.csv' })]);
        click(button('Open hr'));
        answer(expectFolderCall('hr/'), [file]);

        expect(rowElement('plan.csv').textContent).toContain('Inherited from hr');
        expect(box('plan.csv', 'Edit')?.checked).toBe(true);
        expect(rowElement('notes.csv').textContent).toContain('Default');

        fixture.componentRef.setInput('pendingChanges', [{ entity_kind: 'file', entity_id: 1, actions: [] }]);
        fixture.detectChanges();

        // The folder is set to "No access" (the Default Actions would give View): the file follows the folder.
        expect(rowElement('plan.csv').textContent).toContain('Inherited from hr');
        expect(box('plan.csv', 'View')?.checked).toBe(false);
        expect(box('plan.csv', 'Edit')?.checked).toBe(false);
    });

    it('lets a folder hold Create alone ("Upload only"); a file row has no Create box', () => {
        render();
        answer(expectFolderCall(''), [item({ entity_id: 1, path: 'inbox/' }), item({ entity_id: 2, path: 'a.csv' })]);
        fixture.componentRef.setInput('defaultActions', new Set());
        fixture.detectChanges();

        click(box('inbox', 'Create'));

        expect(emitted).toEqual([{ entityKind: 'file', entityId: 1, actions: [ActionCode.Create] }]);
        expect(box('a.csv', 'Create')).toBeNull();
        expect(box('a.csv', 'View')).not.toBeNull();

        fixture.componentRef.setInput('pendingChanges', [
            { entity_kind: 'file', entity_id: 1, actions: [ActionCode.Create] },
        ]);
        fixture.detectChanges();
        expect(rowElement('inbox').textContent).toContain('Upload only');
    });

    function resetPromptButton(label: 'Reset' | 'Cancel'): HTMLButtonElement | null {
        return (
            [...fixture.nativeElement.querySelectorAll('.reset-actions app-button')]
                .find((candidate: HTMLElement) => candidate.textContent?.trim() === label)
                ?.querySelector('button') ?? null
        );
    }

    function tooltipOf(name: string, label: string): string {
        const cell = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((element) => element.nativeElement.contains(box(name, label)));
        return cell?.injector.get(MatTooltip).message ?? '';
    }

    it.each([
        {
            case: 'with the rules inside: the folder change carries includeInside, an unsaved change inside resets',
            tickInside: true,
            expected: [
                { entityKind: 'file', entityId: 1, actions: null, includeInside: true },
                { entityKind: 'file', entityId: 5, actions: null },
            ],
        },
        {
            case: 'without them: only the folder resets',
            tickInside: false,
            expected: [{ entityKind: 'file', entityId: 1, actions: null }],
        },
    ])('resets a folder $case', ({ tickInside, expected }) => {
        render({
            pendingChanges: [{ entity_kind: 'file', entity_id: 5, actions: [ActionCode.Read, ActionCode.Update] }],
        });
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', source: 'own', actions: [ActionCode.Read], own_rules_inside: 3 }),
        ]);
        click(button('Open hr'));
        answer(expectFolderCall('hr/'), [
            // A saved rule inside: the folder change with includeInside resets it, so it gets no change of its own.
            item({ entity_id: 2, path: 'hr/plan.csv', source: 'own', actions: [ActionCode.Read] }),
            item({ entity_id: 5, path: 'hr/draft.csv', source: 'inherited', inherited_from: 'hr/' }),
            item({ entity_id: 4, path: 'hr/free.csv', source: 'inherited', inherited_from: 'hr/' }),
        ]);

        click(button('Reset hr to default'));
        expect(emitted).toEqual([]);
        const option = fixture.nativeElement.querySelector('.reset-option') as HTMLElement;
        expect(option.textContent).toContain('Also reset the 3 rules inside this folder, some you may not see');
        if (tickInside) click(option.querySelector('input'));
        click(resetPromptButton('Reset'));

        expect(emitted).toEqual(expected);
    });

    it('closes the reset prompt on Escape and gives the focus back to the reset icon', async () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', source: 'own', actions: [ActionCode.Read], own_rules_inside: 1 }),
        ]);
        click(button('Reset hr to default'));
        await fixture.whenStable();

        const prompt = fixture.nativeElement.querySelector('.reset-prompt') as HTMLElement;
        expect(document.activeElement).toBe(prompt.querySelector('input'));
        prompt.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        fixture.detectChanges();
        await fixture.whenStable();

        expect(fixture.nativeElement.querySelector('.reset-prompt')).toBeNull();
        expect(document.activeElement).toBe(button('Reset hr to default'));
        expect(emitted).toEqual([]);
    });

    it('keeps the boxes of a folder waiting for its reset with the rules inside until the save', () => {
        render({ pendingChanges: [{ entity_kind: 'file', entity_id: 1, actions: null, include_inside: true }] });
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', source: 'own', actions: [ActionCode.Read], own_rules_inside: 2 }),
            item({ entity_id: 2, path: 'a.csv' }),
        ]);

        expect(box('hr', 'View')?.disabled).toBe(true);
        expect(box('hr', 'Create')?.disabled).toBe(true);
        expect(tooltipOf('hr', 'Edit')).toBe('Save to change this folder');
        expect(box('a.csv', 'View')?.disabled).toBe(false);
    });

    it('"Reset all" resets every top-level folder with the rules inside and every own top-level file', () => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', own_rules_inside: 2 }),
            item({ entity_id: 2, path: 'empty/' }),
            item({ entity_id: 3, path: 'a.csv', source: 'own', actions: [ActionCode.Read] }),
            item({ entity_id: 4, path: 'b.csv' }),
        ]);

        expect(fixture.nativeElement.textContent).toContain(
            '"Reset all" leaves the rules of top-level items you can\'t see.'
        );
        click(
            [...fixture.nativeElement.querySelectorAll('.toolbar app-button button')].find((candidate: HTMLElement) =>
                candidate.textContent?.includes('Reset all to default / inherited')
            ) ?? null
        );

        expect(emitted).toEqual([
            { entityKind: 'file', entityId: 1, actions: null, includeInside: true },
            { entityKind: 'file', entityId: 3, actions: null },
        ]);
    });

    it('lets the admin take away an action they do not hold, and greys it once it is off', () => {
        const own = item({
            entity_id: 3,
            path: 'a.csv',
            source: 'own',
            actions: [ActionCode.Read, ActionCode.Update],
            editable_actions: [ActionCode.Read],
        });
        render();
        answer(expectFolderCall(''), [own]);

        expect(box('a.csv', 'Edit')?.disabled).toBe(false);
        click(box('a.csv', 'Edit'));
        expect(emitted).toEqual([{ entityKind: 'file', entityId: 3, actions: [ActionCode.Read] }]);

        fixture.componentRef.setInput('pendingChanges', [
            { entity_kind: 'file', entity_id: 3, actions: [ActionCode.Read] },
        ]);
        fixture.detectChanges();
        expect(box('a.csv', 'Edit')?.checked).toBe(false);
        expect(box('a.csv', 'Edit')?.disabled).toBe(true);
        expect(tooltipOf('a.csv', 'Edit')).toBe("You don't have Edit on this item, so you can't give it");
    });

    it.each([
        {
            case: 'unticking View on a folder clears Create too',
            path: 'hr/',
            start: ['read', 'create'],
            click: 'View',
            expected: [],
        },
        {
            case: 'unticking View on a file clears the row',
            path: 'a.csv',
            start: ['read', 'update'],
            click: 'View',
            expected: [],
        },
        {
            case: 'unticking Create on a folder keeps View',
            path: 'hr/',
            start: ['read', 'create'],
            click: 'Create',
            expected: ['read'],
        },
    ])('$case', ({ path, start, click: label, expected }) => {
        const own = item({ entity_id: 9, path, source: 'own', actions: start as ActionCode[] });
        render();
        answer(expectFolderCall(''), [own]);

        click(box(own.name, label));

        expect(emitted).toEqual([{ entityKind: 'file', entityId: 9, actions: expected }]);
    });
});
