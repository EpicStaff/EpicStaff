import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, computed, inject, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActionCode, CatalogResponse, OwnRuleSummary, RolePermission } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { RoleAccessDraft, TopState } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import { defaultActionKeys, roleAccessResources } from '../../utils/role-access.util';
import { PermissionMatrixGroup } from './permission-matrix.model';
import { PermissionsTableComponent } from './permissions-table.component';

const CATALOG = {
    actions: [
        { code: 'read', label: 'Read', bit: 1 },
        { code: 'update', label: 'Update', bit: 2 },
    ],
    resource_types: [
        {
            code: 'flows',
            label: 'Flows',
            group: 'core',
            description: '',
            applicable_actions: ['read', 'update'],
            platform_actions: [],
            entity_actions: [],
            recommended_with: {},
        },
        {
            code: 'tools',
            label: 'Tools',
            group: 'core',
            description: '',
            applicable_actions: ['read', 'update'],
            platform_actions: [],
            entity_actions: [],
            recommended_with: {},
        },
    ],
} as unknown as CatalogResponse;

// One of the two resources has Read: the group, the Read column and the Flows row all show "-".
const PARTIAL_SELECTION: RolePermission[] = [{ resource_type: 'flows', actions: [ActionCode.Read] }];

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const GROUP_BULK_SELECT = 'app-role-access-row[data-kind="default"] .row-select input';
const GROUP_ACTION_BULK_SELECT = 'app-role-access-row[data-kind="default"] .action-cell input';
const RESOURCE_ROW_SELECT = 'app-role-access-row[data-kind="resource"] .row-select input';

/** The four cells of the table, in this order. */
const CELLS: [string, ActionCode][] = [
    ['flows', ActionCode.Read],
    ['flows', ActionCode.Update],
    ['tools', ActionCode.Read],
    ['tools', ActionCode.Update],
];

/** Clicks a header box of the table; returns the top state of every cell after it, and whether the box shows ticked. */
function clickBox(selector: string, saved: RolePermission[]): { states: TopState[]; boxTicked: boolean } {
    const draft = TestBed.inject(RoleAccessDraft);
    draft.load(roleAccessResources(CATALOG), saved);
    const fixture = TestBed.createComponent(PermissionsTableComponent);
    fixture.componentRef.setInput('catalog', CATALOG);
    fixture.componentRef.setInput('selectedPermissions', new Set(defaultActionKeys(CATALOG, draft)));
    fixture.detectChanges();

    const box = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(selector)!;
    box.click();
    fixture.detectChanges();

    return { states: CELLS.map(([code, action]) => draft.topState(code, action)), boxTicked: box.checked };
}

describe('PermissionsTableComponent tri-state checkboxes', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({ providers: [RoleAccessDraft] });
    });
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        ['group bulk select', GROUP_BULK_SELECT, ['all', 'all', 'all', 'all']],
        ['group action bulk select of View', GROUP_ACTION_BULK_SELECT, ['all', 'none', 'all', 'none']],
        ['Flows row', RESOURCE_ROW_SELECT, ['all', 'all', 'none', 'none']],
    ])('an empty %s gives every action it covers', (_name, selector, states) => {
        expect(clickBox(selector, []).states).toEqual(states);
    });

    it.each([
        ['group bulk select', GROUP_BULK_SELECT],
        ['Flows row', RESOURCE_ROW_SELECT],
    ])('a "-" %s takes every action off and leaves the box unticked', (_name, selector) => {
        expect(clickBox(selector, PARTIAL_SELECTION)).toEqual({
            states: ['none', 'none', 'none', 'none'],
            boxTicked: false,
        });
    });
});

// Flows and Storage have per-item rules (Storage has no "new items" setting); LLM Configs has none.
const ENTITY_CATALOG = {
    actions: [
        { code: 'read', label: 'View', bit: 1 },
        { code: 'update', label: 'Edit', bit: 2 },
    ],
    resource_types: [
        ['flows', 'Flows', ['read', 'update']],
        ['files', 'Storage (Files)', ['read', 'update']],
        ['llm_configs', 'LLM Configs', []],
    ].map(([code, label, entityActions]) => ({
        code,
        label,
        group: 'core',
        description: '',
        applicable_actions: ['read', 'update'],
        platform_actions: [],
        entity_actions: entityActions,
        recommended_with: {},
    })),
} as unknown as CatalogResponse;

const NO_RULES: OwnRuleSummary = {
    rules: 0,
    rules_with_action: {},
    rules_without_action: {},
    has_items_without_rule: true,
};

/** One flow differs from the Default Actions and holds View and Edit. */
const ONE_FLOW_WITH_EDIT: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [ActionCode.Read]: 1, [ActionCode.Update]: 1 },
    rules_without_action: {},
    has_items_without_rule: true,
};

/** One flow differs from the Default Actions: it holds View, not Edit. */
const ONE_FLOW_WITHOUT_EDIT: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [ActionCode.Read]: 1 },
    rules_without_action: { [ActionCode.Update]: 1 },
    has_items_without_rule: true,
};

/** Billing holds View; Payroll, on a page not loaded, holds View and Edit. */
const BILLING = {
    entity_id: 1,
    name: 'Billing',
    actions: [ActionCode.Read],
    source: 'default_actions',
    editable_actions: [],
};

/** Stands in for the role dialog: the Default Actions come from the draft, the table opens a type into its items. */
@Component({
    imports: [PermissionsTableComponent],
    template: `
        <app-permissions-table
            [catalog]="catalog"
            [selectedPermissions]="selected()"
            [readonly]="readonly()"
            [rowErrors]="rowErrors()"
            [expandableRows]="expandableRows()"
        />
    `,
})
class RoleDialogStandInComponent {
    readonly catalog = ENTITY_CATALOG;
    private readonly draft = inject(RoleAccessDraft);
    readonly selected = computed<ReadonlySet<string>>(() => new Set(defaultActionKeys(this.catalog, this.draft)));
    readonly readonly = signal(false);
    readonly rowErrors = signal<ReadonlyMap<string, string>>(new Map());
    readonly expandableRows = signal(true);
}

describe('PermissionsTableComponent per-item rules', () => {
    let fixture: ComponentFixture<RoleDialogStandInComponent>;
    let host: RoleDialogStandInComponent;
    let draft: RoleAccessDraft;
    let loader: RoleAccessRowsLoader;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                { provide: PermissionsService, useValue: { catalog: signal(ENTITY_CATALOG) } },
                RoleAccessDraft,
                RoleAccessRowsLoader,
            ],
        });
        draft = TestBed.inject(RoleAccessDraft);
        loader = TestBed.inject(RoleAccessRowsLoader);
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(RoleDialogStandInComponent);
        host = fixture.componentInstance;
    });
    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    /** A role not saved yet, as saved so far, with the summary of the flows' own rules; no item is loaded. */
    function start(saved: RolePermission[], flowsSummary: OwnRuleSummary = NO_RULES): void {
        draft.load(roleAccessResources(ENTITY_CATALOG), saved);
        loader.openRole(null).subscribe();
        draft.setOwnRuleSummary('flow', flowsSummary);
        fixture.detectChanges();
    }

    const element = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const row = (code: string): HTMLElement => element().querySelector<HTMLElement>(`[data-resource-code="${code}"]`)!;
    const click = (target: HTMLElement): void => {
        target.click();
        fixture.detectChanges();
    };
    const expand = (code: string): void => click(row(code).querySelector<HTMLButtonElement>('.expand-button')!);
    const defaultActionsRow = (): HTMLElement =>
        element().querySelector<HTMLElement>('.row-expansion app-role-access-row.default-actions-row')!;

    it.each(['All Flows permissions', 'Edit for all core', 'All core permissions'])(
        'shows "%s" as "-" when one type cell is "some" though every Default Action is ticked',
        (label) => {
            start(
                ENTITY_CATALOG.resource_types.map((type) => ({
                    resource_type: type.code,
                    actions: [ActionCode.Read, ActionCode.Update],
                })),
                ONE_FLOW_WITHOUT_EDIT
            );

            const box = element().querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
            expect({ checked: box.checked, indeterminate: box.indeterminate }).toEqual({
                checked: false,
                indeterminate: true,
            });
        }
    );

    it('keeps a read-only row whose items hold an action, though its Default Actions are empty', () => {
        host.readonly.set(true);
        start([], ONE_FLOW_WITH_EDIT);

        expect([row('flows'), row('llm_configs')].map((found) => found !== null)).toEqual([true, false]);
    });

    it('opens a type with its row for future items, ticked from the draft; a click there saves only the future permissions', () => {
        start([{ resource_type: 'flows', actions: [ActionCode.Read] }], ONE_FLOW_WITH_EDIT);
        expand('flows');

        /** A box of the row for new items, by column: View, Edit. */
        const defaultBox = (column: number) =>
            defaultActionsRow()
                .querySelectorAll<HTMLElement>('.action-cell')
                [column].querySelector<HTMLInputElement>('input[type="checkbox"]')!;
        expect([defaultBox(0).checked, defaultBox(1).checked]).toEqual([true, false]);

        click(defaultBox(1));

        expect(draft.payload()).toEqual({
            permissions: [
                {
                    resource_type: 'flows',
                    actions: [ActionCode.Read, ActionCode.Update],
                },
            ],
            keep_existing_item_actions: true,
        });
    });

    it('opens Flows into its list of items and Storage Files into its tree of folders', () => {
        draft.load(roleAccessResources(ENTITY_CATALOG), []);
        loader.openRole({ roleId: 7, orgId: null }).subscribe();
        // Billing in flows and the folder hr at the root, to the opening load and to whatever an expand asks again.
        const answerLoads = (): void => {
            for (const request of http.match(() => true)) {
                const kind = request.request.params.get('entity_kind');
                request.flush(
                    kind === null
                        ? {
                              results: [
                                  {
                                      ...BILLING,
                                      entity_id: 10,
                                      name: 'hr',
                                      path: 'hr/',
                                      item_type: 'folder',
                                      inherited_from: null,
                                      items_inside_differ: false,
                                      own_rules_inside: 0,
                                  },
                              ],
                              own_rule_summary: NO_RULES,
                              more_matches: false,
                          }
                        : {
                              count: 1,
                              next: null,
                              previous: null,
                              results: kind === 'flow' ? [BILLING] : [],
                              own_rule_summary: NO_RULES,
                          }
                );
            }
            fixture.detectChanges();
        };
        answerLoads();
        const shown = () => ({
            billing: element().querySelector('input[aria-label="Billing: View"]') !== null,
            hrFolder: element().querySelector('button[aria-label="Open hr"]') !== null,
        });

        expand('flows');
        answerLoads();
        expect(shown()).toEqual({ billing: true, hrFolder: false });

        expand('flows');
        expand('files');
        answerLoads();
        expect(shown()).toEqual({ billing: false, hrFolder: true });
    });

    it.each(['flows', 'files'])('has no switch on the permissions-for-new-items row of %s', (code) => {
        start([{ resource_type: code, actions: [ActionCode.Read] }]);
        expand(code);

        expect(defaultActionsRow().querySelector('app-toggle-switch')).toBeNull();
    });

    /** Every hover text inside the element. */
    const hoversIn = (container: HTMLElement): string[] =>
        fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .filter((tooltipHost) => container.contains(tooltipHost.nativeElement))
            .map((tooltipHost) => tooltipHost.injector.get(MatTooltip).message);

    it.each([
        {
            code: 'flows',
            label: 'Future flow permissions',
            help: 'What this role gets on a future flow. Changing it does not change existing flows.',
        },
        {
            code: 'files',
            label: 'Future file and folder permissions',
            help:
                'What this role gets on a future top-level file or folder. ' +
                'Changing it does not change existing files and folders.',
        },
    ])('names the row for future items of $code "$label" and explains it on hover', ({ code, label, help }) => {
        start([]);
        expand(code);

        expect(defaultActionsRow().textContent).toContain(label);
        expect(hoversIn(defaultActionsRow())).toContain(help);
    });

    describe('a flow with permissions of its own', () => {
        const PAYROLL = {
            entity_id: 2,
            name: 'Payroll',
            actions: [ActionCode.Read, ActionCode.Update],
            source: 'own',
            editable_actions: [ActionCode.Read, ActionCode.Update],
        };

        /** Role 7 with View for future flows; Flows open with Payroll, which holds Edit by its own rule. */
        function openFlows(): void {
            draft.load(roleAccessResources(ENTITY_CATALOG), [{ resource_type: 'flows', actions: [ActionCode.Read] }]);
            loader.openRole({ roleId: 7, orgId: null }).subscribe();
            const answerLoads = (): void => {
                for (const request of http.match(() => true)) {
                    const kind = request.request.params.get('entity_kind');
                    request.flush(
                        kind === null
                            ? { results: [], own_rule_summary: NO_RULES, more_matches: false }
                            : {
                                  count: kind === 'flow' ? 1 : 0,
                                  next: null,
                                  previous: null,
                                  results: kind === 'flow' ? [PAYROLL] : [],
                                  own_rule_summary: kind === 'flow' ? ONE_FLOW_WITH_EDIT : NO_RULES,
                              }
                    );
                }
                fixture.detectChanges();
            };
            answerLoads();
            expand('flows');
            answerLoads();
        }

        const payrollRow = (): HTMLElement =>
            Array.from(element().querySelectorAll<HTMLElement>('app-role-access-row')).find(
                (found) => found.querySelector('.name-text')?.textContent?.trim() === 'Payroll'
            )!;

        it('marks it "Item-specific", and says on hover what that and its reset icon mean', () => {
            openFlows();

            const tags = Array.from(payrollRow().querySelectorAll('span')).map((span) => span.textContent?.trim());
            expect(tags).toContain('Item-specific');
            expect(hoversIn(payrollRow())).toEqual(
                expect.arrayContaining([
                    'This flow has its own permissions, different from the future flow permissions.',
                    'Reset Payroll to the future flow permissions.',
                ])
            );
        });

        it('resets it with "Reset all" in the row for future items', () => {
            openFlows();

            const resetAll = defaultActionsRow().querySelector<HTMLButtonElement>('button[aria-label="Reset all"]');
            expect(resetAll).not.toBeNull();
            click(resetAll!);

            expect(draft.payload().entity_permission_changes).toEqual([
                { entity_kind: 'flow', entity_id: 2, actions: null },
            ]);
        });
    });

    describe('"Reset all"', () => {
        const HOVERS = {
            flows:
                'Reset all: Sets every flow you can see back to the future flow permissions ' +
                'and removes the permissions set on single flows.',
            files:
                'Reset all: Sets every file and folder you can see back to what it inherits ' +
                'and removes the permissions set on single files and folders.',
        };

        /** Role 7 with View on every type and no item of its own; opens the type with its items loaded. */
        function open(code: 'flows' | 'files'): void {
            draft.load(
                roleAccessResources(ENTITY_CATALOG),
                ENTITY_CATALOG.resource_types.map((type) => ({ resource_type: type.code, actions: [ActionCode.Read] }))
            );
            loader.openRole({ roleId: 7, orgId: null }).subscribe();
            const answerLoads = (): void => {
                for (const request of http.match(() => true)) {
                    request.flush(
                        request.request.params.get('entity_kind') === null
                            ? { results: [], own_rule_summary: NO_RULES, more_matches: false }
                            : { count: 0, next: null, previous: null, results: [], own_rule_summary: NO_RULES }
                    );
                }
                fixture.detectChanges();
            };
            answerLoads();
            expand(code);
            answerLoads();
        }

        /** Every "Reset all" of the open type, by its accessible name or its visible text. */
        const resetAllButtons = (): HTMLButtonElement[] =>
            Array.from(element().querySelectorAll<HTMLButtonElement>('.row-expansion button')).filter(
                (button) =>
                    button.getAttribute('aria-label') === 'Reset all' || button.textContent?.trim() === 'Reset all'
            );

        it.each(['flows', 'files'] as const)(
            'is one icon in the row for future items of %s, explained on hover while there is nothing to reset, with no "?" beside it',
            (code) => {
                open(code);

                const buttons = resetAllButtons();
                expect(buttons.length).toBe(1);
                const [button] = buttons;
                expect(defaultActionsRow().contains(button)).toBe(true);
                expect({ disabled: button.disabled, text: button.textContent?.trim() }).toEqual({
                    disabled: true,
                    text: '',
                });
                // A disabled button gets no pointer events: the hover sits on an element that is not disabled.
                const hover = fixture.debugElement
                    .queryAll(By.directive(MatTooltip))
                    .find((tooltipHost) => tooltipHost.injector.get(MatTooltip).message === HOVERS[code]);
                expect(hover).toBeDefined();
                const hoverHost = hover!.nativeElement as HTMLElement;
                expect({
                    inRow: defaultActionsRow().contains(hoverHost),
                    hostDisabled: hoverHost.matches(':disabled'),
                    tooltipDisabled: hover!.injector.get(MatTooltip).disabled,
                }).toEqual({ inRow: true, hostDisabled: false, tooltipDisabled: false });
                expect(element().querySelector('[aria-label="Reset all help"]')).toBeNull();
            }
        );

        it.each(['flows', 'files'] as const)('is not in the read-only table (%s)', (code) => {
            host.readonly.set(true);
            open(code);

            expect(defaultActionsRow()).not.toBeNull();
            expect(resetAllButtons()).toEqual([]);
        });
    });

    it('has no expand control on a row without per-item rules, nor where the dialog shows no items', () => {
        start([]);
        expect(row('llm_configs').querySelector('.expand-button')).toBeNull();

        host.expandableRows.set(false);
        fixture.detectChanges();

        expect(row('flows').querySelector('.expand-button')).toBeNull();
    });

    it('shows the refusal of the backend', () => {
        start([]);
        host.rowErrors.set(new Map([['flows', 'Edit cannot be given without View.']]));
        fixture.detectChanges();

        expect(element().querySelector('[role="alert"]')?.textContent?.trim()).toBe(
            'Edit cannot be given without View.'
        );
    });
});

// An extension row whose View and Edit cells carry a description, the way a plugin's rows do.
const PLUGIN_GROUP: PermissionMatrixGroup = {
    key: 'plugin',
    label: 'Plugin',
    icon: null,
    iconClass: null,
    rows: [
        {
            code: 'plugin_scripts',
            label: 'Scripts',
            description: '',
            iconUrl: null,
            actions: [ActionCode.Read, ActionCode.Update],
            actionDescriptions: {
                [ActionCode.Read]: 'Lets members read the plugin scripts',
                [ActionCode.Update]: 'Lets members change the plugin scripts',
            },
            recommendedWith: {},
            entityActions: [],
            expandable: false,
        },
    ],
};

describe('PermissionsTableComponent hover text', () => {
    let fixture: ComponentFixture<PermissionsTableComponent>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({ providers: [RoleAccessDraft] });
        TestBed.inject(RoleAccessDraft).load(roleAccessResources(ENTITY_CATALOG), []);
        fixture = TestBed.createComponent(PermissionsTableComponent);
        fixture.componentRef.setInput('catalog', ENTITY_CATALOG);
        fixture.componentRef.setInput('extensionGroups', [PLUGIN_GROUP]);
        fixture.componentRef.setInput('selectedPermissions', new Set());
        fixture.detectChanges();
    });
    afterEach(() => vi.unstubAllGlobals());

    /** Every tooltip in the cell, the cell itself included: whether it sits on the cell or inside its checkbox,
     *  and its text. */
    const tooltipsIn = (cell: HTMLElement): { on: string; text: string }[] =>
        fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .filter((tooltipHost) => cell.contains(tooltipHost.nativeElement))
            .map((tooltipHost) => {
                const host = tooltipHost.nativeElement as HTMLElement;
                const on =
                    host === cell ? 'cell' : host.closest('app-checkbox') ? 'checkbox' : host.tagName.toLowerCase();
                return { on, text: tooltipHost.injector.get(MatTooltip).message };
            });
    const cellOf = (resourceCode: string, selector: string): HTMLElement =>
        (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            `[data-resource-code="${resourceCode}"] ${selector}`
        )!;

    it("shows a permission cell's description as the one hover text, on its checkbox", () => {
        expect(tooltipsIn(cellOf('plugin_scripts', '.action-cell'))).toEqual([
            { on: 'checkbox', text: 'Lets members read the plugin scripts' },
        ]);
    });

    it("keeps an unticked read-only cell's description as its hover, on the cell, which shows no checkbox", () => {
        fixture.componentRef.setInput('readonly', true);
        fixture.componentRef.setInput('selectedPermissions', new Set(['plugin_scripts:update']));
        fixture.detectChanges();

        const viewCell = cellOf('plugin_scripts', '.action-cell');
        expect(viewCell.querySelector('app-checkbox')).toBeNull();
        expect(tooltipsIn(viewCell)).toEqual([{ on: 'cell', text: 'Lets members read the plugin scripts' }]);
    });
});

// "Edit" on Runs needs "View" on Scripts, the way a plugin's rows say what they need.
const RELATED_GROUP: PermissionMatrixGroup = {
    key: 'plugin',
    label: 'Plugin',
    icon: null,
    iconClass: null,
    rows: [
        {
            code: 'plugin_runs',
            label: 'Runs',
            description: 'Start the plugin runs',
            iconUrl: null,
            actions: [ActionCode.Read, ActionCode.Update],
            actionDescriptions: {},
            recommendedWith: { [ActionCode.Update]: ['plugin_scripts:read'] },
            entityActions: [],
            expandable: false,
        },
        {
            code: 'plugin_scripts',
            label: 'Scripts',
            description: '',
            iconUrl: null,
            actions: [ActionCode.Read, ActionCode.Update],
            actionDescriptions: {},
            recommendedWith: {},
            entityActions: [],
            expandable: false,
        },
    ],
};

/** Stands in for the role dialog: the extension cells the table ticks or clears are kept here. */
@Component({
    imports: [PermissionsTableComponent],
    template: `
        <app-permissions-table
            [catalog]="catalog"
            [extensionGroups]="groups"
            [selectedPermissions]="selected()"
            [readonly]="readonly()"
            (extensionCellsToggle)="onToggle($event)"
        />
    `,
})
class RelatedPermissionsDialogStandInComponent {
    readonly catalog = ENTITY_CATALOG;
    readonly groups = [RELATED_GROUP];
    readonly selected = signal<ReadonlySet<string>>(new Set());
    readonly readonly = signal(false);

    onToggle(event: { keys: string[]; select: boolean }): void {
        const next = new Set(this.selected());
        for (const key of event.keys) {
            if (event.select) next.add(key);
            else next.delete(key);
        }
        this.selected.set(next);
    }
}

describe('PermissionsTableComponent related permissions', () => {
    let fixture: ComponentFixture<RelatedPermissionsDialogStandInComponent>;
    let host: RelatedPermissionsDialogStandInComponent;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // "Show Next" scrolls in animation frames, which jsdom cannot lay out.
        vi.stubGlobal('requestAnimationFrame', () => 0);
        TestBed.configureTestingModule({ providers: [RoleAccessDraft] });
        TestBed.inject(RoleAccessDraft).load(roleAccessResources(ENTITY_CATALOG), []);
        fixture = TestBed.createComponent(RelatedPermissionsDialogStandInComponent);
        host = fixture.componentInstance;
        fixture.detectChanges();
    });
    afterEach(() => vi.unstubAllGlobals());

    const element = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const textOf = (found: Element): string => (found.textContent ?? '').replace(/\s+/g, ' ').trim();
    const runsRow = (): HTMLElement => element().querySelector<HTMLElement>('[data-resource-code="plugin_runs"]')!;
    const buttonIn = (container: Element, label: string): HTMLButtonElement | undefined =>
        Array.from(container.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => textOf(candidate) === label
        );
    const click = (target: HTMLElement): void => {
        target.click();
        fixture.detectChanges();
    };
    /** Ticks Edit on Runs, which needs View on Scripts. */
    const tickRunsEdit = (): void =>
        click(runsRow().querySelector<HTMLInputElement>('input[aria-label="Runs: Edit"]')!);

    it('shows what a ticked action also needs on the second line of its row, in place of the description', () => {
        expect(textOf(runsRow())).toContain('Start the plugin runs');
        expect(textOf(runsRow())).not.toContain('Also needs');

        tickRunsEdit();

        expect(textOf(runsRow())).toContain('Also needs Scripts: View');
        expect(textOf(runsRow())).not.toContain('Start the plugin runs');
        expect([buttonIn(runsRow(), 'Enable'), buttonIn(runsRow(), 'Dismiss')].every(Boolean)).toBe(true);
    });

    it('"Enable" in the row ticks what it needs, and the row shows its description again', () => {
        tickRunsEdit();

        click(buttonIn(runsRow(), 'Enable')!);

        expect(host.selected()).toEqual(new Set(['plugin_runs:update', 'plugin_scripts:read']));
        expect(textOf(runsRow())).not.toContain('Also needs');
        expect(textOf(runsRow())).toContain('Start the plugin runs');
    });

    it('"Dismiss" in the row hides what it needs and ticks nothing', () => {
        tickRunsEdit();

        click(buttonIn(runsRow(), 'Dismiss')!);

        expect(host.selected()).toEqual(new Set(['plugin_runs:update']));
        expect(textOf(runsRow())).not.toContain('Also needs');
        expect(textOf(runsRow())).toContain('Start the plugin runs');
    });

    it('counts what is pending in the toolbar line, where "Show Next" opens the folded group of the next one', () => {
        tickRunsEdit();
        const groupHeader = Array.from(element().querySelectorAll<HTMLButtonElement>('button[aria-expanded]')).find(
            (candidate) => textOf(candidate).startsWith('Plugin')
        )!;
        click(groupHeader);
        expect(groupHeader.getAttribute('aria-expanded')).toBe('false');

        const toolbar = element().querySelector('.perm-toolbar')!;
        expect(textOf(toolbar)).toContain('Related permissions needed — 1 pending');
        click(buttonIn(toolbar, 'Show Next')!);

        expect(groupHeader.getAttribute('aria-expanded')).toBe('true');
    });

    it('"Show Next" moves the focus to the row whose actions need more', () => {
        // The scroll waits for the row to settle, frame by frame; here every frame comes at once.
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
            callback(0);
            return 0;
        });
        tickRunsEdit();
        // jsdom does not scroll.
        element().querySelector<HTMLElement>('.perm-table')!.scrollTo = vi.fn();

        click(buttonIn(element().querySelector('.perm-toolbar')!, 'Show Next')!);

        expect(document.activeElement).toBe(runsRow());
    });

    it('shows nothing of what a ticked action needs in the read-only table', () => {
        host.readonly.set(true);
        host.selected.set(new Set(['plugin_runs:update']));
        fixture.detectChanges();

        expect(textOf(element())).not.toContain('Also needs');
        expect(textOf(element())).not.toContain('Related permissions needed');
        expect(['Enable', 'Dismiss', 'Show Next'].map((label) => buttonIn(element(), label))).toEqual([
            undefined,
            undefined,
            undefined,
        ]);
    });
});
