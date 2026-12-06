import { Component, OutputEmitterRef, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, CatalogResponse } from '@shared/models';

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
const PARTIAL_SELECTION = ['flows:read'];

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type ToggleOutput = 'groupToggle' | 'groupActionToggle' | 'resourceToggle';

const TRI_STATE_BOXES: [string, string, ToggleOutput][] = [
    ['group bulk select', '.resource-row.bulk > app-checkbox input', 'groupToggle'],
    ['group action bulk select', '.resource-row.bulk .action-cell input', 'groupActionToggle'],
    ['resource row', '.row-select input', 'resourceToggle'],
];

function clickBox(selector: string, selected: string[], output: ToggleOutput) {
    const fixture = TestBed.createComponent(PermissionsTableComponent);
    fixture.componentRef.setInput('catalog', CATALOG);
    fixture.componentRef.setInput('selectedPermissions', new Set(selected));
    fixture.detectChanges();

    const emitted: { select: boolean }[] = [];
    (fixture.componentInstance[output] as OutputEmitterRef<{ select: boolean }>).subscribe((event) =>
        emitted.push(event)
    );
    const box = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(selector)!;
    box.click();

    return { select: emitted[0].select, boxTicked: box.checked };
}

describe('PermissionsTableComponent tri-state checkboxes', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each(TRI_STATE_BOXES)('an empty %s selects everything', (_name, selector, output) => {
        expect(clickBox(selector, [], output)).toEqual({ select: true, boxTicked: true });
    });

    it.each(TRI_STATE_BOXES)('a "-" %s clears the selection and leaves the box unticked', (_name, selector, output) => {
        expect(clickBox(selector, PARTIAL_SELECTION, output)).toEqual({ select: false, boxTicked: false });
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

/** Stands in for the role dialog: applies what the table asks for to the selection it passes back. */
@Component({
    imports: [PermissionsTableComponent],
    template: `
        <app-permissions-table
            [catalog]="catalog"
            [selectedPermissions]="selected()"
            [readonly]="readonly()"
            [resourceActionStates]="states()"
            [autoGrantNewEntities]="autoGrant()"
            [autoGrantNewEntitiesDisabled]="autoGrantDisabled()"
            [rowErrors]="rowErrors()"
            [rowExpansion]="withExpansion() ? expansion : undefined"
            (permissionToggle)="onPermissionToggle($event)"
            (resourceToggle)="onResourceToggle($event)"
            (groupActionToggle)="onGroupActionToggle($event)"
            (autoGrantToggle)="autoGrantEvents.push($event)"
            (resourceExpandToggle)="expandEvents.push($event)"
        />
        <ng-template
            #expansion
            let-row
        >
            <span class="expansion-content">Rules for single {{ row.label }}</span>
        </ng-template>
    `,
})
class RoleDialogStandInComponent {
    readonly catalog = ENTITY_CATALOG;
    readonly selected = signal<ReadonlySet<string>>(new Set());
    readonly readonly = signal(false);
    readonly states = signal<ReadonlyMap<string, 'all' | 'some' | 'none'>>(new Map());
    readonly autoGrant = signal<ReadonlyMap<string, boolean> | null>(new Map());
    readonly autoGrantDisabled = signal(false);
    readonly rowErrors = signal<ReadonlyMap<string, string>>(new Map());
    readonly withExpansion = signal(true);
    readonly permissionEvents: { resourceType: string; action: ActionCode; select: boolean }[] = [];
    readonly autoGrantEvents: { resourceType: string; value: boolean }[] = [];
    readonly expandEvents: { resourceCode: string; expanded: boolean }[] = [];

    onPermissionToggle(event: { resourceType: string; action: ActionCode; select: boolean }): void {
        this.permissionEvents.push(event);
        this.setKeys([`${event.resourceType}:${event.action}`], event.select);
    }

    onResourceToggle(event: { resourceCode: string; select: boolean }): void {
        this.setKeys([`${event.resourceCode}:read`, `${event.resourceCode}:update`], event.select);
    }

    onGroupActionToggle(event: { actionCode: ActionCode; select: boolean }): void {
        const codes = this.catalog.resource_types.map((resourceType) => resourceType.code);
        this.setKeys(
            codes.map((code) => `${code}:${event.actionCode}`),
            event.select
        );
    }

    private setKeys(keys: string[], select: boolean): void {
        const next = new Set(this.selected());
        for (const key of keys) {
            if (select) next.add(key);
            else next.delete(key);
        }
        this.selected.set(next);
    }
}

describe('PermissionsTableComponent per-item rules', () => {
    let fixture: ComponentFixture<RoleDialogStandInComponent>;
    let host: RoleDialogStandInComponent;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        fixture = TestBed.createComponent(RoleDialogStandInComponent);
        host = fixture.componentInstance;
        fixture.detectChanges();
    });
    afterEach(() => vi.unstubAllGlobals());

    const element = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const cell = (label: string): HTMLInputElement =>
        element().querySelector<HTMLInputElement>(`.resource-row input[aria-label="${label}"]`)!;
    const row = (code: string): HTMLElement => element().querySelector<HTMLElement>(`[data-resource-code="${code}"]`)!;
    const click = (target: HTMLElement): void => {
        target.click();
        fixture.detectChanges();
    };

    it('ticks View when an action is ticked on a row without it', () => {
        click(cell('Flows: Edit'));

        expect(cell('Flows: View').checked).toBe(true);
        expect(cell('Flows: Edit').checked).toBe(true);
    });

    it('ticks View on every row a bulk column tick reaches', () => {
        click(element().querySelector<HTMLInputElement>('input[aria-label="Edit for all core"]')!);

        expect([cell('Flows: View'), cell('LLM Configs: View')].map((box) => box.checked)).toEqual([true, true]);
    });

    it('clears the row when View is unticked', () => {
        host.selected.set(new Set(['flows:read', 'flows:update', 'files:read']));
        fixture.detectChanges();

        click(cell('Flows: View'));

        expect(
            [cell('Flows: View'), cell('Flows: Edit'), cell('Storage (Files): View')].map((box) => box.checked)
        ).toEqual([false, false, true]);
    });

    it.each([
        ['View ticked', new Map<string, 'all' | 'some' | 'none'>()],
        ['View on "some" items', new Map<string, 'all' | 'some' | 'none'>([['flows:read', 'some']])],
    ])('unticks every other action that is on when %s is unticked', (_case, states) => {
        host.selected.set(new Set(['flows:read', 'flows:update']));
        host.states.set(states);
        fixture.detectChanges();

        click(cell('Flows: View'));

        expect(host.permissionEvents).toEqual([
            { resourceType: 'flows', action: 'read', select: false },
            { resourceType: 'flows', action: 'update', select: false },
        ]);
    });

    it.each(['All Flows permissions', 'Edit for all core', 'All core permissions'])(
        'shows "%s" as "-" when one type cell is "some" though every Default Action is ticked',
        (label) => {
            host.selected.set(
                new Set(ENTITY_CATALOG.resource_types.flatMap((type) => [`${type.code}:read`, `${type.code}:update`]))
            );
            host.states.set(new Map([['flows:update', 'some']]));
            fixture.detectChanges();

            const box = element().querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
            expect({ checked: box.checked, indeterminate: box.indeterminate }).toEqual({
                checked: false,
                indeterminate: true,
            });
        }
    );

    it.each([
        ['all', { checked: true, indeterminate: false }],
        ['some', { checked: false, indeterminate: true }],
        ['none', { checked: false, indeterminate: false }],
    ] as const)('shows a type cell whose items have it "%s" as %o, whatever Default Actions say', (state, shown) => {
        host.selected.set(new Set(['flows:read', 'flows:update']));
        host.states.set(new Map([['flows:update', state]]));
        fixture.detectChanges();

        const box = cell('Flows: Edit');
        expect({ checked: box.checked, indeterminate: box.indeterminate }).toEqual(shown);
    });

    it.each(['all', 'some'] as const)('asks to untick everywhere when a "%s" cell is clicked', (state) => {
        host.selected.set(new Set(['flows:read']));
        host.states.set(new Map([['flows:update', state]]));
        fixture.detectChanges();

        click(cell('Flows: Edit'));

        expect(host.permissionEvents).toEqual([{ resourceType: 'flows', action: 'update', select: false }]);
    });

    it('emits the new-items checkbox, on when the role has no value for the type', () => {
        const box = row('flows').querySelector<HTMLInputElement>('.auto-grant-cell input')!;
        expect(box.checked).toBe(true);
        expect(box.getAttribute('aria-label')).toBe('Apply Default Actions to new flows');

        click(box);

        expect(host.autoGrantEvents).toEqual([{ resourceType: 'flows', value: false }]);
    });

    it.each([false, true])('greys the new-items checkbox only when the setting cannot be changed (%s)', (locked) => {
        host.autoGrantDisabled.set(locked);
        fixture.detectChanges();

        expect(row('flows').querySelector<HTMLInputElement>('.auto-grant-cell input')!.disabled).toBe(locked);
    });

    it.each(['files', 'llm_configs'])('has no new-items checkbox on the %s row', (code) => {
        expect(row(code).querySelector('.auto-grant-cell input')).toBeNull();
    });

    it('has no new-items column for a role without the setting', () => {
        host.autoGrant.set(null);
        fixture.detectChanges();

        expect(element().querySelector('.auto-grant-cell')).toBeNull();
    });

    it('shows the new-items state without a control when read-only', () => {
        host.readonly.set(true);
        host.selected.set(new Set(['flows:read']));
        host.autoGrant.set(new Map([['flows', false]]));
        fixture.detectChanges();

        const autoGrantCell = row('flows').querySelector<HTMLElement>('.auto-grant-cell')!;
        expect(autoGrantCell.querySelector('input')).toBeNull();
        expect(autoGrantCell.textContent?.trim()).toBe('Off');
        const state = autoGrantCell.querySelector<HTMLElement>('[tabindex="0"]')!;
        expect(state.getAttribute('aria-label')).toBe('Apply Default Actions to new flows: off');
    });

    it('keeps a read-only row whose items hold an action, though its Default Actions are empty', () => {
        host.readonly.set(true);
        host.states.set(new Map([['flows:update', 'some']]));
        fixture.detectChanges();

        expect([row('flows'), row('llm_configs')].map((found) => found !== null)).toEqual([true, false]);
    });

    it('expands a row with per-item rules into the content the dialog gives', () => {
        click(row('flows').querySelector<HTMLButtonElement>('.expand-button')!);

        expect(host.expandEvents).toEqual([{ resourceCode: 'flows', expanded: true }]);
        expect(element().querySelector('.expansion-content')?.textContent).toBe('Rules for single Flows');
    });

    it('has no expand control on a row without per-item rules or without expansion content', () => {
        expect(row('llm_configs').querySelector('.expand-button')).toBeNull();

        host.withExpansion.set(false);
        fixture.detectChanges();

        expect(row('flows').querySelector('.expand-button')).toBeNull();
    });

    it('shows the refusal of the backend', () => {
        host.rowErrors.set(new Map([['flows', 'Edit cannot be given without View.']]));
        fixture.detectChanges();

        expect(element().querySelector('[role="alert"]')?.textContent?.trim()).toBe(
            'Edit cannot be given without View.'
        );
    });
});
