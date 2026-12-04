import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActionCode, CatalogAction, EntityKind, EntityPermissionChange, RoleEntityPermissionRow } from '@shared/models';

import { ConfigService } from '../../../../services/config';
import { RoleEntityPermissionsListComponent } from './role-entity-permissions-list.component';

const LIST_URL = 'http://api/admin/roles/7/entity-permissions/';
const SEARCH_DEBOUNCE_MS = 300;
const COLUMNS: CatalogAction[] = [
    { code: ActionCode.Read, label: 'View', bit: 1 },
    { code: ActionCode.Update, label: 'Edit', bit: 4 },
    { code: ActionCode.Delete, label: 'Delete', bit: 8 },
];
const ALL_EDITABLE = COLUMNS.map((column) => column.code);

type RuleChange = { entityKind: EntityKind; entityId: number; actions: ActionCode[] | null };

// jsdom has no ResizeObserver; the button's collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function row(overrides: Partial<RoleEntityPermissionRow> & { entity_id: number }): RoleEntityPermissionRow {
    return {
        name: `Flow ${overrides.entity_id}`,
        actions: [],
        source: 'default_actions',
        editable_actions: ALL_EDITABLE,
        ...overrides,
    };
}

function page(results: RoleEntityPermissionRow[], next: string | null = null, count = results.length) {
    return { count, next, previous: null, results };
}

describe('RoleEntityPermissionsListComponent', () => {
    let fixture: ComponentFixture<RoleEntityPermissionsListComponent>;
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
        fixture = TestBed.createComponent(RoleEntityPermissionsListComponent);
        emitted = [];
        fixture.componentInstance.ruleChange.subscribe((change) => emitted.push(change));
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    function render(inputs: {
        roleId?: number | null;
        kinds?: Exclude<EntityKind, 'file'>[];
        defaultActions?: ActionCode[];
        pendingChanges?: EntityPermissionChange[];
        orgId?: number | null;
    }): void {
        fixture.componentRef.setInput('roleId', inputs.roleId === undefined ? 7 : inputs.roleId);
        fixture.componentRef.setInput('entityKinds', inputs.kinds ?? ['flow']);
        fixture.componentRef.setInput('actions', COLUMNS);
        fixture.componentRef.setInput('defaultActions', new Set(inputs.defaultActions ?? []));
        fixture.componentRef.setInput('pendingChanges', inputs.pendingChanges ?? []);
        fixture.componentRef.setInput('orgId', inputs.orgId ?? null);
        fixture.detectChanges();
    }

    function expectListCall(kind: string, extra: Record<string, string> = {}): TestRequest {
        const request = http.expectOne(
            (candidate) => candidate.url === LIST_URL && candidate.params.get('entity_kind') === kind
        );
        const params = Object.fromEntries(
            request.request.params.keys().map((key) => [key, request.request.params.get(key)])
        );
        expect(params).toEqual({ entity_kind: kind, page: '1', page_size: '50', ...extra });
        return request;
    }

    function load(rows: RoleEntityPermissionRow[], inputs: Parameters<typeof render>[0] = {}): void {
        render(inputs);
        expectListCall('flow').flush(page(rows));
        fixture.detectChanges();
    }

    function rowElement(name: string): HTMLElement {
        const found = [...fixture.nativeElement.querySelectorAll('[role="row"]')].find((element: HTMLElement) =>
            element.querySelector('.name-text')?.textContent?.includes(name)
        );
        if (!found) throw new Error(`no row ${name}`);
        return found as HTMLElement;
    }

    function box(name: string, label: string): HTMLInputElement {
        return rowElement(name).querySelector(`input[aria-label="${name}: ${label}"]`) as HTMLInputElement;
    }

    function tickedLabels(name: string): string[] {
        return ['View', 'Edit', 'Delete'].filter((label) => box(name, label).checked);
    }

    it('lists the page: a row without an own rule follows the dialog Default Actions, an own row its rule', () => {
        load(
            [
                row({ entity_id: 1, name: 'Billing', actions: [ActionCode.Read], source: 'default_actions' }),
                row({ entity_id: 2, name: 'Payroll', actions: [ActionCode.Read, ActionCode.Delete], source: 'own' }),
            ],
            { defaultActions: [ActionCode.Read, ActionCode.Update] }
        );

        expect(tickedLabels('Billing')).toEqual(['View', 'Edit']);
        expect(rowElement('Billing').textContent).not.toContain('Own');
        expect(tickedLabels('Payroll')).toEqual(['View', 'Delete']);
        expect(rowElement('Payroll').querySelector('.own-mark')?.textContent).toBe('Own');
    });

    it.each([
        { case: 'ticking Edit with nothing ticks View too', start: [], click: 'Edit', expected: ['read', 'update'] },
        { case: 'unticking Delete keeps the rest', start: ['read', 'delete'], click: 'Delete', expected: ['read'] },
        {
            case: 'unticking View clears every action',
            start: ['read', 'update', 'delete'],
            click: 'View',
            expected: [],
        },
    ])('emits the full action list: $case', ({ start, click, expected }) => {
        load([row({ entity_id: 3, name: 'Billing', actions: start as ActionCode[], source: 'own' })]);

        box('Billing', click).click();

        expect(emitted).toEqual([{ entityKind: 'flow', entityId: 3, actions: expected }]);
    });

    it('resets one own row, and "Reset all to default" resets every loaded own row', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [ActionCode.Read], source: 'own' }),
            row({ entity_id: 2, name: 'Payroll' }),
            row({ entity_id: 4, name: 'Sales', actions: [], source: 'own' }),
        ]);
        expect(rowElement('Payroll').querySelector('.reset-button')).toBeNull();

        (rowElement('Billing').querySelector('.reset-button') as HTMLButtonElement).click();
        expect(emitted).toEqual([{ entityKind: 'flow', entityId: 1, actions: null }]);

        emitted = [];
        const resetAll = [...fixture.nativeElement.querySelectorAll('button')].find((button: HTMLButtonElement) =>
            button.textContent?.includes('Reset all to default')
        ) as HTMLButtonElement;
        resetAll.click();
        expect(emitted).toEqual([
            { entityKind: 'flow', entityId: 1, actions: null },
            { entityKind: 'flow', entityId: 4, actions: null },
        ]);
    });

    it('shows the unsaved changes: a new empty rule is "Own" with "No access", a reset rule follows the defaults', () => {
        load(
            [
                row({ entity_id: 1, name: 'Billing', actions: [ActionCode.Read] }),
                row({ entity_id: 2, name: 'Payroll', actions: [ActionCode.Read, ActionCode.Delete], source: 'own' }),
            ],
            { defaultActions: [ActionCode.Read] }
        );

        fixture.componentRef.setInput('pendingChanges', [
            { entity_kind: 'flow', entity_id: 1, actions: [] },
            { entity_kind: 'flow', entity_id: 2, actions: null },
            { entity_kind: 'agent', entity_id: 1, actions: [ActionCode.Delete] },
        ]);
        fixture.detectChanges();

        expect(rowElement('Billing').querySelector('.own-mark')).not.toBeNull();
        expect(rowElement('Billing').textContent).toContain('No access');
        expect(tickedLabels('Billing')).toEqual([]);
        expect(rowElement('Payroll').querySelector('.own-mark')).toBeNull();
        expect(tickedLabels('Payroll')).toEqual(['View']);
    });

    it('greys an action the admin does not hold on the item, says which, and does not emit', () => {
        load(
            [row({ entity_id: 1, name: 'Billing', actions: [ActionCode.Read], editable_actions: [ActionCode.Read] })],
            {
                defaultActions: [ActionCode.Read],
            }
        );

        const edit = box('Billing', 'Edit');
        expect(edit.disabled).toBe(true);
        expect(box('Billing', 'View').disabled).toBe(false);
        edit.click();
        expect(emitted).toEqual([]);
        const cell = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((element) => element.nativeElement === edit.closest('.action-cell'));
        expect(cell?.injector.get(MatTooltip).message).toBe("You don't have Edit on this item, so you can't give it");
    });

    it('lets the admin take away an action they do not hold, and greys it once it is off', () => {
        load([
            row({
                entity_id: 1,
                name: 'Billing',
                actions: [ActionCode.Read, ActionCode.Delete],
                source: 'own',
                editable_actions: [ActionCode.Read],
            }),
        ]);

        const deleteBox = box('Billing', 'Delete');
        expect(deleteBox.disabled).toBe(false);
        deleteBox.click();
        expect(emitted).toEqual([{ entityKind: 'flow', entityId: 1, actions: ['read'] }]);

        fixture.componentRef.setInput('pendingChanges', [{ entity_kind: 'flow', entity_id: 1, actions: ['read'] }]);
        fixture.detectChanges();
        expect(box('Billing', 'Delete').checked).toBe(false);
        expect(box('Billing', 'Delete').disabled).toBe(true);
    });

    it('does not reload when the caller passes the same kinds in a new array', () => {
        load([row({ entity_id: 1, name: 'Billing' })]);

        fixture.componentRef.setInput('entityKinds', ['flow']);
        fixture.detectChanges();

        http.expectNone(() => true);
        expect(fixture.nativeElement.textContent).toContain('Billing');
    });

    it('searches through the API after the debounce, from the first page', () => {
        vi.useFakeTimers();
        load([row({ entity_id: 1, name: 'Billing' })]);

        const input = fixture.nativeElement.querySelector('input[aria-label="Search items"]') as HTMLInputElement;
        input.value = '  pay ';
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 1);
        fixture.detectChanges();
        http.expectNone(() => true);

        vi.advanceTimersByTime(1);
        fixture.detectChanges();
        expectListCall('flow', { search: 'pay' }).flush(page([row({ entity_id: 2, name: 'Payroll' })]));
        fixture.detectChanges();

        expect(fixture.nativeElement.textContent).toContain('Payroll');
        expect(fixture.nativeElement.textContent).not.toContain('Billing');
    });

    it('loads the next page when the end of the list scrolls into view', () => {
        let onIntersect: IntersectionObserverCallback = () => {};
        vi.stubGlobal(
            'IntersectionObserver',
            class {
                constructor(callback: IntersectionObserverCallback) {
                    onIntersect = callback;
                }
                observe(): void {}
                disconnect(): void {}
            }
        );
        render({});
        expectListCall('flow').flush(page([row({ entity_id: 1, name: 'Billing' })], `${LIST_URL}?page=2`, 2));
        fixture.detectChanges();
        expect(fixture.nativeElement.textContent).toContain('Loaded 1 of 2 items');

        const sentinel = fixture.nativeElement.querySelector('.page-sentinel') as HTMLElement;
        onIntersect([{ isIntersecting: true, target: sentinel } as unknown as IntersectionObserverEntry], {} as never);
        const request = http.expectOne((candidate) => candidate.url === LIST_URL);
        expect(request.request.params.get('page')).toBe('2');
        request.flush(page([row({ entity_id: 2, name: 'Payroll' })]));
        fixture.detectChanges();

        expect(fixture.nativeElement.textContent).toContain('Billing');
        expect(fixture.nativeElement.textContent).toContain('Payroll');
        expect(fixture.nativeElement.querySelector('.page-sentinel')).toBeNull();
        expect(fixture.nativeElement.textContent).not.toContain('Loaded');
    });

    it('shows the save hint and calls nothing while the role is being created', () => {
        render({ roleId: null });

        expect(fixture.nativeElement.textContent).toContain('Save the role to set rules for single items');
        expect(fixture.nativeElement.querySelector('[role="row"]')).toBeNull();
    });

    it('lists a built-in role in its organization, read-only', () => {
        render({ orgId: 3 });
        expectListCall('flow', { org_id: '3' }).flush(
            page([
                row({ entity_id: 1, name: 'Billing', actions: [ActionCode.Read], source: 'own', editable_actions: [] }),
            ])
        );
        fixture.detectChanges();

        expect(['View', 'Edit', 'Delete'].every((label) => box('Billing', label).disabled)).toBe(true);
        expect(rowElement('Billing').querySelector('.reset-button')).toBeNull();
    });

    it('shows Python and MCP tools as two labelled groups', () => {
        render({ kinds: ['python_tool', 'mcp_tool'] });
        expectListCall('python_tool').flush(page([row({ entity_id: 1, name: 'Parser' })]));
        expectListCall('mcp_tool').flush(page([row({ entity_id: 1, name: 'Weather' })]));
        fixture.detectChanges();

        const groups = [...fixture.nativeElement.querySelectorAll('section')].map((section: HTMLElement) => [
            section.querySelector('.group-label')?.textContent,
            section.querySelector('.name-text')?.textContent,
        ]);
        expect(groups).toEqual([
            ['Python tools', 'Parser'],
            ['MCP tools', 'Weather'],
        ]);

        box('Weather', 'View').click();
        expect(emitted).toEqual([{ entityKind: 'mcp_tool', entityId: 1, actions: ['read'] }]);
    });
});
