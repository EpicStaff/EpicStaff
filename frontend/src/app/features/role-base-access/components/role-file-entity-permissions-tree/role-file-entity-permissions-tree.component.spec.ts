import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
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

    it.each([
        {
            case: 'with the rules inside: the folder change carries includeInside, each loaded own rule inside resets',
            tickInside: true,
            expected: [
                { entityKind: 'file', entityId: 1, actions: null, includeInside: true },
                { entityKind: 'file', entityId: 2, actions: null },
            ],
        },
        {
            case: 'without them: only the folder resets',
            tickInside: false,
            expected: [{ entityKind: 'file', entityId: 1, actions: null }],
        },
    ])('resets a folder $case', ({ tickInside, expected }) => {
        render();
        answer(expectFolderCall(''), [
            item({ entity_id: 1, path: 'hr/', source: 'own', actions: [ActionCode.Read], own_rules_inside: 3 }),
        ]);
        click(button('Open hr'));
        answer(expectFolderCall('hr/'), [
            item({ entity_id: 2, path: 'hr/plan.csv', source: 'own', actions: [ActionCode.Read] }),
            item({ entity_id: 4, path: 'hr/free.csv', source: 'inherited', inherited_from: 'hr/' }),
        ]);

        click(button('Reset hr to default'));
        expect(emitted).toEqual([]);
        const option = fixture.nativeElement.querySelector('.reset-option') as HTMLElement;
        expect(option.textContent).toContain('Also reset the 3 rules inside this folder, some you may not see');
        if (tickInside) click(option.querySelector('input'));
        click(
            [...fixture.nativeElement.querySelectorAll('.reset-actions app-button')]
                .find((candidate: HTMLElement) => candidate.textContent?.trim() === 'Reset')
                ?.querySelector('button') ?? null
        );

        expect(emitted).toEqual(expected);
    });
});
