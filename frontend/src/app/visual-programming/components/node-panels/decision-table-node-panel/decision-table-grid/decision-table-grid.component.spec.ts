import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConditionGroup } from '../../../../core/models/decision-table.model';
import { FlowService } from '../../../../services/flow.service';
import { ConditionGroupGridRowChanges } from '../../shared/condition-group-row-marks/condition-group-row-marks';
import {
    gridCell,
    gridRowChanges,
    rowMark,
} from '../../shared/condition-group-row-marks/condition-group-row-marks.testing';
import { DecisionTableGridComponent } from './decision-table-grid.component';

/** Each test renders the real ag-grid in jsdom, which can take seconds on a loaded machine; the default 5 s is too tight. */
const GRID_TEST_TIMEOUT_MS = 20_000;

function group(name: string, order: number, overrides: Partial<ConditionGroup> = {}): ConditionGroup {
    return {
        group_name: name,
        group_type: 'complex',
        expression: `x > ${order}`,
        conditions: [],
        manipulation: null,
        next_node: null,
        order,
        ...overrides,
    };
}

/** The rows the Decision Table grid emits as it is edited, through the real ag-grid DOM. Timers are faked. */
describe('DecisionTableGridComponent — the rows it emits', { timeout: GRID_TEST_TIMEOUT_MS }, () => {
    let fixture: ComponentFixture<DecisionTableGridComponent>;
    let host: HTMLElement;
    let emitted: ConditionGroup[][];

    beforeAll(() => {
        // ag-grid sizes itself with a ResizeObserver; jsdom has none and lays nothing out anyway.
        const scope = globalThis as unknown as { ResizeObserver?: unknown };
        scope.ResizeObserver ??= class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        };
    });

    beforeEach(() => vi.useFakeTimers());

    afterEach(() => {
        fixture?.destroy();
        vi.useRealTimers();
    });

    async function settle(): Promise<void> {
        for (let round = 0; round < 5; round++) {
            await vi.advanceTimersByTimeAsync(50);
            fixture.detectChanges();
        }
    }

    async function render(
        groups: ConditionGroup[],
        rowChanges: ConditionGroupGridRowChanges | null,
        readonly = false
    ): Promise<void> {
        TestBed.configureTestingModule({
            providers: [{ provide: FlowService, useValue: { nodes: signal([]), connections: signal([]) } }],
        });
        fixture = TestBed.createComponent(DecisionTableGridComponent);
        host = fixture.nativeElement;
        emitted = [];
        fixture.componentInstance.conditionGroupsChange.subscribe((emittedGroups) => emitted.push(emittedGroups));
        fixture.componentRef.setInput('currentNodeId', 'table1');
        fixture.componentRef.setInput('conditionGroups', groups);
        fixture.componentRef.setInput('readonly', readonly);
        fixture.componentRef.setInput('rowChanges', rowChanges);
        await settle();
    }

    it('emits the rows renumbered after a delete, and an unfinished condition named by its place after Add condition', async () => {
        await render([group('First', 1), group('Second', 2), group('Third', 3)], null);

        gridCell(host, 1, 'actions').click();
        await settle();

        expect(emitted.at(-1)?.map(({ group_name, order }) => [group_name, order])).toEqual([
            ['First', 1],
            ['Third', 2],
        ]);

        host.querySelector<HTMLButtonElement>('app-button button')!.click();
        await settle();

        expect(emitted.at(-1)?.map(({ group_name, order, valid }) => [group_name, order, valid])).toEqual([
            ['First', 1, true],
            ['Third', 2, true],
            ['Condition 3', 3, false],
        ]);
    });

    it('never emits the row of a group a restore removes, even in an editable grid', async () => {
        const groups = [group('yes', 1), group('maybe', 2), group('no', 3)];
        await render(
            groups,
            gridRowChanges([[groups[0], rowMark('changed', 'Changed columns: Expression.')]], [group('gone', 4)])
        );

        gridCell(host, 2, 'actions').click();
        await settle();

        expect(emitted.at(-1)?.map(({ group_name }) => group_name)).toEqual(['yes', 'maybe']);
    });

    it('offers no delete cell and no Add condition button in a read-only table', async () => {
        await render([group('First', 1), group('Second', 2)], null, true);

        expect(host.querySelector('[role="gridcell"][col-id="actions"]')).toBeNull();
        expect(host.querySelector('app-button')).toBeNull();
    });
});
