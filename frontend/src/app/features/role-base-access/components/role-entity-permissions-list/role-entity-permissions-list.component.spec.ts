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
    EntityKind,
    OwnRuleSummary,
    ResourceCode,
    RoleEntityPermissionRow,
} from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import { roleAccessResources } from '../../utils/role-access.util';
import { RoleEntityPermissionsListComponent } from './role-entity-permissions-list.component';

type FlatEntityKind = Exclude<EntityKind, 'file'>;

const { Create, Read, Update, Delete, Use } = ActionCode;

const LIST_URL = 'http://api/admin/roles/7/entity-permissions/';
const SEARCH_DEBOUNCE_MS = 300;

/** The catalog's `entity_actions`: a flow cannot hold Create, an agent cannot hold Create nor Use. */
const FLOW_ACTIONS: readonly ActionCode[] = [Read, Update, Delete, Use];
const AGENT_ACTIONS: readonly ActionCode[] = [Read, Update, Delete];

function catalogType(code: ResourceCode, label: string, entityActions: readonly ActionCode[]): CatalogResourceType {
    return {
        code,
        label,
        group: 'workspace',
        description: '',
        applicable_actions: [Create, ...entityActions],
        platform_actions: [],
        entity_actions: [...entityActions],
        recommended_with: {} as CatalogResourceType['recommended_with'],
    };
}

/** Columns in catalog order: Create, View, Edit, Delete, Use. */
const CATALOG: CatalogResponse = {
    actions: [
        { code: Create, label: 'Create', bit: 2 },
        { code: Read, label: 'View', bit: 1 },
        { code: Update, label: 'Edit', bit: 4 },
        { code: Delete, label: 'Delete', bit: 8 },
        { code: Use, label: 'Use', bit: 32 },
    ],
    resource_types: [
        catalogType(ResourceCode.Flows, 'Flows', FLOW_ACTIONS),
        catalogType(ResourceCode.Agents, 'Agents', AGENT_ACTIONS),
        catalogType(ResourceCode.Tools, 'Tools', FLOW_ACTIONS),
    ],
};

/** The role's Default Actions: View on every type. */
const SAVED = [ResourceCode.Flows, ResourceCode.Agents, ResourceCode.Tools].map((code) => ({
    resource_type: code,
    actions: [Read],
}));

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

function row(overrides: Partial<RoleEntityPermissionRow> & { entity_id: number }): RoleEntityPermissionRow {
    return {
        name: `Flow ${overrides.entity_id}`,
        actions: [Read],
        source: 'default_actions',
        editable_actions: [...FLOW_ACTIONS],
        ...overrides,
    };
}

/** A page of the list; only the first page carries the summary of the kind, a later one `null`. */
function page(
    results: RoleEntityPermissionRow[],
    next: string | null = null,
    summary: OwnRuleSummary | null = NO_RULES
) {
    return { count: results.length, next, previous: null, results, own_rule_summary: summary };
}

/** Stands in for the permissions table, which projects the type's Default Actions row, with its "Reset all", into the list. */
@Component({
    imports: [RoleEntityPermissionsListComponent],
    template: `
        <app-role-entity-permissions-list
            #items
            [entityKinds]="kinds()"
            [actions]="actions()"
        >
            <div class="default-actions-stand-in">
                Future flow permissions
                <button
                    type="button"
                    aria-label="Reset all"
                    [disabled]="items.resetAllDisabled()"
                    (click)="items.resetAll()"
                ></button>
            </div>
        </app-role-entity-permissions-list>
    `,
})
class PermissionsTableStandInComponent {
    readonly kinds = signal<FlatEntityKind[]>(['flow']);
    readonly actions = signal<readonly ActionCode[]>(FLOW_ACTIONS);
}

describe('RoleEntityPermissionsListComponent', () => {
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

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    /**
     * Opens role 7 (`saved: false`: nothing, as while no organization is chosen for a new role) as the dialog does, answers the opening load of the kinds the list does
     * not show, and shows the list. The first page of the list's kinds is the opening load's, still open.
     */
    function render(
        inputs: {
            saved?: boolean;
            kinds?: FlatEntityKind[];
            actions?: readonly ActionCode[];
            orgId?: number;
        } = {}
    ): void {
        const kinds = inputs.kinds ?? ['flow'];
        TestBed.inject(RoleAccessRowsLoader)
            .openRole(inputs.saved === false ? null : { roleId: 7, orgId: inputs.orgId ?? null })
            .subscribe();
        const notShown = http.match(
            (candidate) => !kinds.includes(candidate.params.get('entity_kind') as FlatEntityKind)
        );
        for (const request of notShown) {
            request.flush(
                request.request.url.endsWith('/files/') ? { results: [], own_rule_summary: NO_RULES } : page([])
            );
        }
        const host = fixture.componentInstance;
        host.kinds.set(kinds);
        host.actions.set(inputs.actions ?? FLOW_ACTIONS);
        fixture.detectChanges();
    }

    function expectListCall(kind: string, extra: Record<string, string> = {}, pageSize = '50'): TestRequest {
        const request = http.expectOne(
            (candidate) => candidate.url === LIST_URL && candidate.params.get('entity_kind') === kind
        );
        const params = Object.fromEntries(
            request.request.params.keys().map((key) => [key, request.request.params.get(key)])
        );
        expect(params).toEqual({ entity_kind: kind, page: '1', page_size: pageSize, ...extra });
        return request;
    }

    function load(rows: RoleEntityPermissionRow[], next: string | null = null): void {
        render();
        expectListCall('flow').flush(page(rows, next));
        fixture.detectChanges();
    }

    function search(term: string): void {
        const input = element().querySelector<HTMLInputElement>('app-search input')!;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        fixture.detectChanges();
    }

    function retryButton(): HTMLButtonElement | undefined {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('[role="alert"] button')).find(
            (button) => button.textContent?.trim() === 'Retry'
        );
    }

    function rowElement(name: string): HTMLElement {
        const found = Array.from(element().querySelectorAll<HTMLElement>('app-role-access-row')).find(
            (candidate) => candidate.querySelector('.name-text')?.textContent === name
        );
        if (!found) throw new Error(`no row ${name}`);
        return found;
    }

    /** The box of one action of an item; a box the admin cannot tick says why after its name. */
    function box(name: string, label: string): HTMLInputElement {
        return rowElement(name).querySelector<HTMLInputElement>(`input[aria-label^="${name}: ${label}"]`)!;
    }

    function click(target: HTMLElement): void {
        target.click();
        fixture.detectChanges();
    }

    function tickedLabels(name: string): string[] {
        return ['View', 'Edit', 'Delete'].filter((label) => box(name, label).checked);
    }

    /** What the row's name cell says about it: "Item-specific", "No access", and whether it has a reset icon. */
    function marks(name: string): { own: boolean; noAccess: boolean; resettable: boolean } {
        const found = rowElement(name);
        const tags = Array.from(found.querySelectorAll('span')).map((span) => span.textContent?.trim());
        return {
            own: tags.includes('Item-specific'),
            noAccess: tags.includes('No access'),
            resettable: found.querySelector(`button[aria-label^="Reset ${name} to "]`) !== null,
        };
    }

    function resetIcon(name: string): HTMLButtonElement {
        return rowElement(name).querySelector<HTMLButtonElement>(`button[aria-label^="Reset ${name} to "]`)!;
    }

    function resetAllButton(): HTMLButtonElement {
        return element().querySelector<HTMLButtonElement>('button[aria-label="Reset all"]')!;
    }

    function changes() {
        return draft.payload().entity_permission_changes ?? [];
    }

    it('lists each item with its saved permissions, and "Item-specific" on the items that differ from the future permissions', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [Read], source: 'default_actions' }),
            row({ entity_id: 2, name: 'Payroll', actions: [Read, Delete], source: 'own' }),
        ]);

        expect(tickedLabels('Billing')).toEqual(['View']);
        expect(marks('Billing')).toEqual({ own: false, noAccess: false, resettable: false });
        expect(tickedLabels('Payroll')).toEqual(['View', 'Delete']);
        expect(marks('Payroll')).toEqual({ own: true, noAccess: false, resettable: true });
    });

    it('shows an unsaved edit at once: an emptied item is "Item-specific" with "No access", a reset item follows the future permissions', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [Read] }),
            row({ entity_id: 2, name: 'Payroll', actions: [Read, Delete], source: 'own' }),
        ]);

        click(box('Billing', 'View'));
        click(resetIcon('Payroll'));

        expect(tickedLabels('Billing')).toEqual([]);
        expect(marks('Billing')).toEqual({ own: true, noAccess: true, resettable: true });
        expect(tickedLabels('Payroll')).toEqual(['View']);
        expect(marks('Payroll')).toEqual({ own: false, noAccess: false, resettable: false });
    });

    it('keeps every item\'s ticks when the future permissions change, and marks "Item-specific" the ones that now differ', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [Read] }),
            row({ entity_id: 2, name: 'Payroll', actions: [Read, Update], source: 'own' }),
        ]);

        draft.toggleDefault(ResourceCode.Flows, Update, true);
        fixture.detectChanges();

        expect(tickedLabels('Billing')).toEqual(['View']);
        expect(marks('Billing')).toEqual({ own: true, noAccess: false, resettable: true });
        expect(tickedLabels('Payroll')).toEqual(['View', 'Edit']);
        expect(marks('Payroll')).toEqual({ own: false, noAccess: false, resettable: false });
    });

    it.each([
        { case: 'ticking Edit with nothing ticks View too', start: [], click: 'Edit', expected: [Read, Update] },
        { case: 'unticking Delete keeps the rest', start: [Read, Delete], click: 'Delete', expected: [Read] },
        { case: 'unticking View clears every action', start: [Read, Update, Delete], click: 'View', expected: [] },
    ])('saves the full action list of the clicked item: $case', ({ start, click: label, expected }) => {
        load([row({ entity_id: 3, name: 'Billing', actions: start, source: 'own' })]);

        click(box('Billing', label));

        expect(changes()).toEqual([{ entity_kind: 'flow', entity_id: 3, actions: expected }]);
    });

    it('resets one item-specific item, and "Reset all" resets every item-specific item at once when every page is loaded', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [Read, Update], source: 'own' }),
            row({ entity_id: 2, name: 'Payroll' }),
            row({ entity_id: 4, name: 'Sales', actions: [], source: 'own' }),
        ]);
        expect(marks('Payroll').resettable).toBe(false);

        click(resetIcon('Billing'));
        expect(changes()).toEqual([{ entity_kind: 'flow', entity_id: 1, actions: null }]);

        click(resetAllButton());

        // No request: http.verify() in afterEach.
        expect(changes()).toEqual([
            { entity_kind: 'flow', entity_id: 1, actions: null },
            { entity_kind: 'flow', entity_id: 4, actions: null },
        ]);
    });

    it.each([
        { case: 'a page is not loaded yet', term: '', next: `${LIST_URL}?page=2` },
        { case: 'a search is on', term: 'bill', next: null },
    ])(
        '"Reset all" first loads every item the admin can see, without the search, and resets each by name, when $case',
        ({ term, next }) => {
            vi.useFakeTimers();
            const billing = row({ entity_id: 1, name: 'Billing', actions: [Read, Update], source: 'own' });
            load([billing], next);
            if (term) {
                search(term);
                expectListCall('flow', { search: term }).flush(page([billing]));
                fixture.detectChanges();
            }

            click(resetAllButton());
            expectListCall('flow', {}, '200').flush(
                page([billing, row({ entity_id: 2, name: 'Payroll', actions: [], source: 'own' })])
            );
            fixture.detectChanges();

            // Each listed item by name and no "everywhere" key: a flow the admin cannot see keeps its rule.
            expect(draft.payload()).toEqual({
                entity_permission_changes: [
                    { entity_kind: 'flow', entity_id: 1, actions: null },
                    { entity_kind: 'flow', entity_id: 2, actions: null },
                ],
            });
        }
    );

    it.each([
        { rules: 2, enabled: true },
        { rules: 0, enabled: false },
    ])(
        'enables "Reset all" from the summary when no loaded item is item-specific: $rules rules -> $enabled',
        ({ rules, enabled }) => {
            render();
            expectListCall('flow').flush(
                page([row({ entity_id: 1, name: 'Billing' })], `${LIST_URL}?page=2`, {
                    rules,
                    rules_with_action: { [Read]: rules },
                    rules_without_action: {},
                    has_items_without_rule: true,
                })
            );
            fixture.detectChanges();

            expect(resetAllButton().disabled).toBe(!enabled);
        }
    );

    it('shows the failed line with Retry when "Reset all" cannot load every item, resets nothing, and Retry resets them', () => {
        const billing = row({ entity_id: 1, name: 'Billing', actions: [Read, Update], source: 'own' });
        load([billing], `${LIST_URL}?page=2`);

        click(resetAllButton());
        expectListCall('flow', {}, '200').flush('Server error', { status: 500, statusText: 'Server Error' });
        fixture.detectChanges();

        expect(retryButton()).toBeDefined();
        expect(changes()).toEqual([]);

        click(retryButton()!);
        expectListCall('flow', {}, '200').flush(
            page([billing, row({ entity_id: 2, name: 'Payroll', actions: [], source: 'own' })])
        );
        fixture.detectChanges();

        expect(changes()).toEqual([
            { entity_kind: 'flow', entity_id: 1, actions: null },
            { entity_kind: 'flow', entity_id: 2, actions: null },
        ]);
    });

    it('goes on with "Reset all" when a search is typed while it loads', () => {
        vi.useFakeTimers();
        const billing = row({ entity_id: 1, name: 'Billing', actions: [Read, Update], source: 'own' });
        load([billing], `${LIST_URL}?page=2`);

        click(resetAllButton());
        const everyItem = expectListCall('flow', {}, '200');
        search('pay');
        expectListCall('flow', { search: 'pay' }).flush(page([]));
        fixture.detectChanges();

        expect(everyItem.cancelled).toBe(false);
        everyItem.flush(page([billing, row({ entity_id: 2, name: 'Payroll', actions: [], source: 'own' })]));
        fixture.detectChanges();

        expect(changes()).toEqual([
            { entity_kind: 'flow', entity_id: 1, actions: null },
            { entity_kind: 'flow', entity_id: 2, actions: null },
        ]);
    });

    it('greys an action the admin does not hold on the item, says why in its hover and its name, and changes nothing', () => {
        load([row({ entity_id: 1, name: 'Billing', actions: [Read], editable_actions: [Read] })]);

        const edit = box('Billing', 'Edit');
        expect(edit.disabled).toBe(true);
        expect(box('Billing', 'View').disabled).toBe(false);
        click(edit);
        expect(draft.payload()).toEqual({});
        const checkbox = edit.closest('app-checkbox')!;
        const hover = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((tooltipHost) => checkbox.contains(tooltipHost.nativeElement));
        const reason = hover?.injector.get(MatTooltip).message;
        expect(reason).toBe("You don't have Edit on this item, so you can't give it");
        // Screen readers do not read the hover: the box's name carries the reason too.
        expect(edit.getAttribute('aria-label')).toContain(reason);
    });

    it('lets the admin take away an action they do not hold, and greys it once it is off', () => {
        load([
            row({ entity_id: 1, name: 'Billing', actions: [Read, Delete], source: 'own', editable_actions: [Read] }),
        ]);

        expect(box('Billing', 'Delete').disabled).toBe(false);
        click(box('Billing', 'Delete'));

        expect(changes()).toEqual([{ entity_kind: 'flow', entity_id: 1, actions: [Read] }]);
        expect(box('Billing', 'Delete').checked).toBe(false);
        expect(box('Billing', 'Delete').disabled).toBe(true);
    });

    it.each([
        { kind: 'flow' as const, actions: FLOW_ACTIONS, absent: 'Create', column: 0 },
        { kind: 'agent' as const, actions: AGENT_ACTIONS, absent: 'Use', column: 4 },
    ])('shows the dash and no box for $absent on an item of kind $kind', ({ kind, actions, column }) => {
        render({ kinds: [kind], actions });
        expectListCall(kind).flush(page([row({ entity_id: 1, name: 'Billing' })]));
        fixture.detectChanges();

        const cells = rowElement('Billing').querySelectorAll<HTMLElement>('.action-cell');
        expect(cells).toHaveLength(CATALOG.actions.length);
        expect(cells[column].querySelector('.empty-cell')).not.toBeNull();
        expect(cells[column].querySelector('app-checkbox')).toBeNull();
        expect(box('Billing', 'View')).not.toBeNull();
    });

    it('does not reload when the caller passes the same kinds in a new array', () => {
        load([row({ entity_id: 1, name: 'Billing' })]);

        fixture.componentInstance.kinds.set(['flow']);
        fixture.detectChanges();

        http.expectNone(() => true);
        expect(element().textContent).toContain('Billing');
    });

    it('searches through the API after the debounce, from the first page', () => {
        vi.useFakeTimers();
        load([row({ entity_id: 1, name: 'Billing' })]);

        const input = element().querySelector<HTMLInputElement>('app-search input')!;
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

        expect(element().textContent).toContain('Payroll');
        expect(element().textContent).not.toContain('Billing');
    });

    it('keeps the Default Actions row while the search matches nothing', () => {
        vi.useFakeTimers();
        load([row({ entity_id: 1, name: 'Billing' })]);

        search('zzz');
        expectListCall('flow', { search: 'zzz' }).flush(page([]));
        fixture.detectChanges();

        expect(element().querySelector('app-role-access-row')).toBeNull();
        expect(element().textContent).toContain('No items');
        expect(element().querySelector('.default-actions-stand-in')).not.toBeNull();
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
        load([row({ entity_id: 1, name: 'Billing' })], `${LIST_URL}?page=2`);

        const sentinel = element().querySelector<HTMLElement>('.page-sentinel')!;
        onIntersect([{ isIntersecting: true, target: sentinel } as unknown as IntersectionObserverEntry], {} as never);
        const request = http.expectOne((candidate) => candidate.url === LIST_URL);
        expect(request.request.params.get('page')).toBe('2');
        request.flush(page([row({ entity_id: 2, name: 'Payroll' })], null, null));
        fixture.detectChanges();

        expect(element().textContent).toContain('Billing');
        expect(element().textContent).toContain('Payroll');
        expect(element().querySelector('.page-sentinel')).toBeNull();
    });

    it('shows the row for new items and the hint, and loads no item, while no organization is chosen for a new role', () => {
        render({ saved: false });

        const defaults = element().querySelector('.default-actions-stand-in')!;
        const hint = element().querySelector('.hint')!;
        expect(hint.textContent?.trim()).toBe('Choose an organization to see its items.');
        expect(defaults.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        expect(element().querySelector('app-role-access-row')).toBeNull();
    });

    it('lists a built-in role in its organization, read-only', () => {
        render({ orgId: 3 });
        expectListCall('flow', { org_id: '3' }).flush(
            page([row({ entity_id: 1, name: 'Billing', actions: [Read, Update], source: 'own', editable_actions: [] })])
        );
        fixture.detectChanges();

        expect(['View', 'Edit', 'Delete'].every((label) => box('Billing', label).disabled)).toBe(true);
        expect(marks('Billing').resettable).toBe(false);
    });

    it('shows Python and MCP tools as two labelled groups, and saves a click on the kind it belongs to', () => {
        render({ kinds: ['python_tool', 'mcp_tool'] });
        expectListCall('python_tool').flush(page([row({ entity_id: 1, name: 'Parser', actions: [] })]));
        expectListCall('mcp_tool').flush(page([row({ entity_id: 1, name: 'Weather', actions: [] })]));
        fixture.detectChanges();

        const groups = Array.from(element().querySelectorAll('section')).map((section) => [
            section.querySelector('.group-label')?.textContent,
            section.querySelector('.name-text')?.textContent,
        ]);
        expect(groups).toEqual([
            ['Python tools', 'Parser'],
            ['MCP tools', 'Weather'],
        ]);

        click(box('Weather', 'View'));
        expect(changes()).toEqual([{ entity_kind: 'mcp_tool', entity_id: 1, actions: [Read] }]);
    });
});
