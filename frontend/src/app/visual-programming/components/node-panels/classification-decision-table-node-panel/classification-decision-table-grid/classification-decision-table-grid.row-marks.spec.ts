import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { CdtSection } from '../../../../core/models/cdt-section.model';
import { ConditionGroup } from '../../../../core/models/decision-table.model';
import { ConditionGroupGridRowChanges } from '../../shared/condition-group-row-marks/condition-group-row-marks';
import {
    gridCell,
    gridRowChanges,
    rowMark,
    shownGridRows,
} from '../../shared/condition-group-row-marks/condition-group-row-marks.testing';
import { ClassificationDecisionTableGridComponent } from './classification-decision-table-grid.component';

/**
 * The row marks of the Classification Decision Table grid on the Changes tab of a version preview, driven through the
 * real ag-grid DOM, as in the Route Code spec next to this one. Timers are faked. Not covered: pixel layout, colours.
 */

const NODE_ID = 'table1';
const GRID_TEST_TIMEOUT_MS = 20_000;
const BILLING: CdtSection = { id: 'section-billing', name: 'Billing', metadata: {} };

function rule(name: string, order: number, overrides: Partial<ConditionGroup> = {}): ConditionGroup {
    return {
        group_name: name,
        group_type: 'simple',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        route_code: name,
        continue_flag: false,
        dock_visible: true,
        order,
        ...overrides,
    };
}

/** Two rules in the Billing group, then one outside any group; new ones each time, as the grid edits its rows. */
function versionRules(): ConditionGroup[] {
    return [rule('invoice', 1, { section: BILLING.id }), rule('refund', 2, { section: BILLING.id }), rule('other', 3)];
}

/** A changed rule, and two the canvas has: one in the Billing group, one outside any group. */
function rowChangesOf(rules: ConditionGroup[]): ConditionGroupGridRowChanges {
    return gridRowChanges(
        [[rules[2], rowMark('changed', 'Changed columns: Route Code.')]],
        [rule('chargeback', 3, { section: BILLING.id }), rule('legacy', 5)]
    );
}

describe('ClassificationDecisionTableGridComponent — version diff row marks', { timeout: GRID_TEST_TIMEOUT_MS }, () => {
    let fixture: ComponentFixture<ClassificationDecisionTableGridComponent>;
    let host: HTMLElement;
    let emitted: ConditionGroup[][];

    beforeAll(() => {
        const scope = globalThis as unknown as { ResizeObserver?: unknown };
        scope.ResizeObserver ??= class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        };
    });

    beforeEach(() => {
        vi.useFakeTimers();
        // jsdom has no media queries; a user who asks for less motion gets no fold animation.
        vi.stubGlobal('matchMedia', () => ({
            matches: true,
            addEventListener: () => undefined,
            removeEventListener: () => undefined,
            addListener: () => undefined,
            removeListener: () => undefined,
        }));
    });

    afterEach(() => {
        fixture?.destroy();
        vi.useRealTimers();
        vi.unstubAllGlobals();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
        localStorage.clear();
    });

    async function settle(): Promise<void> {
        for (let round = 0; round < 5; round++) {
            await vi.advanceTimersByTimeAsync(50);
            fixture.detectChanges();
        }
    }

    /** Renders `rules` (by default `versionRules()`) with the row changes `rowChangesFor` gives for them. */
    async function render(
        rowChangesFor: ((rules: ConditionGroup[]) => ConditionGroupGridRowChanges | null) | null,
        { readonly = true, rules = versionRules() }: { readonly?: boolean; rules?: ConditionGroup[] } = {}
    ): Promise<void> {
        TestBed.resetTestingModule();
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        fixture = TestBed.createComponent(ClassificationDecisionTableGridComponent);
        host = fixture.nativeElement;
        emitted = [];
        fixture.componentInstance.conditionGroupsChange.subscribe((groups) => emitted.push(groups));
        fixture.componentRef.setInput('currentNodeId', NODE_ID);
        // The rules themselves, as a panel gives them: the row changes hold their marks by them.
        fixture.componentRef.setInput('conditionGroups', rules);
        fixture.componentRef.setInput('sections', [BILLING]);
        fixture.componentRef.setInput('readonly', readonly);
        fixture.componentRef.setInput('rowChanges', rowChangesFor?.(rules) ?? null);
        await settle();
    }

    it('never selects, edits or emits a removed rule, even in an editable grid', async () => {
        await render(rowChangesOf, { readonly: false });
        const legacy = shownGridRows(host).findIndex(({ name }) => name === 'legacy');

        gridCell(host, legacy, 'selection').querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
        await settle();
        expect(host.querySelector('[title="Delete selected"]')).toBeNull();

        gridCell(host, legacy, 'continue_flag').querySelector<HTMLInputElement>('input')!.click();
        await settle();
        expect(emitted).toEqual([]);

        // Ticking Continue on a kept rule emits the table's rules: the removed ones are not among them.
        gridCell(host, 0, 'continue_flag').querySelector<HTMLInputElement>('input')!.click();
        await settle();
        expect(emitted.at(-1)?.map((emittedRule) => emittedRule.group_name)).toEqual(['invoice', 'refund', 'other']);
    });
});
