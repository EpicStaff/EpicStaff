import { Dialog, DialogConfig, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { ConditionGroup } from '../../../../core/models/decision-table.model';
import {
    CdtEnableContinueRequest,
    CdtRuleIdentityEdit,
    ClassificationDecisionTableGridComponent,
} from './classification-decision-table-grid.component';

/**
 * The Route Code / Continue columns, driven through the real ag-grid DOM and the
 * real confirmation dialog (CDK overlay in `document.body`).
 *
 * Timers are faked, so rendering, ag-grid's own scheduling and the tooltip delay
 * advance deterministically. Not covered here: pixel layout and colours, which
 * jsdom does not compute.
 */

const NODE_ID = 'table1';
const APPROVE_PORT = `${NODE_ID}_decision-route-approve`;
const CONFLICT_PORT = `${NODE_ID}_decision-route-conflict`;

function rule(overrides: Partial<ConditionGroup>): ConditionGroup {
    return {
        group_name: 'Rule',
        group_type: 'simple',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        dock_visible: true,
        ...overrides,
    };
}

/** One row per state the two columns can be in. */
function rows(): ConditionGroup[] {
    return [
        rule({ group_name: 'Approve', route_code: 'approve', continue_flag: false, next_node: 'review', order: 1 }),
        rule({ group_name: 'Approve too', route_code: 'approve', continue_flag: false, next_node: 'review', order: 2 }),
        rule({ group_name: 'Reject', route_code: 'reject', continue_flag: false, order: 3 }),
        rule({ group_name: 'Nowhere', route_code: '', continue_flag: false, order: 4 }),
        rule({ group_name: 'Ignored', route_code: 'later', continue_flag: true, order: 5 }),
        rule({ group_name: 'Conflict', route_code: 'conflict', continue_flag: true, next_node: 'x', order: 6 }),
    ];
}

const ROW = { approve: 0, approveToo: 1, reject: 2, nowhere: 3, ignored: 4, conflict: 5 } as const;

/**
 * Each test renders the real ag-grid in jsdom, which takes seconds of real time on a
 * loaded machine even with the timers faked; the default 5 s is too tight for that.
 */
const GRID_TEST_TIMEOUT_MS = 20_000;

describe(
    'ClassificationDecisionTableGridComponent — Route Code and Continue',
    { timeout: GRID_TEST_TIMEOUT_MS },
    () => {
        let fixture: ComponentFixture<ClassificationDecisionTableGridComponent>;
        let host: HTMLElement;
        let enableRequests: CdtEnableContinueRequest[];
        let rowChanges: ConditionGroup[][];
        let identityEdits: CdtRuleIdentityEdit[];
        /** Which output fired, in order. */
        let emitted: string[];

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
            vi.useRealTimers();
            document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
            localStorage.clear();
        });

        /** Rendering and ag-grid's own scheduling both run on (faked) timers; a few rounds settle them. */
        async function settle(): Promise<void> {
            for (let round = 0; round < 5; round++) {
                await vi.advanceTimersByTimeAsync(50);
                fixture.detectChanges();
            }
        }

        async function render(
            options: { readonly?: boolean; wired?: string[]; groups?: ConditionGroup[] } = {}
        ): Promise<void> {
            // A test may render again over what its `beforeEach` rendered.
            TestBed.resetTestingModule();
            TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
            fixture = TestBed.createComponent(ClassificationDecisionTableGridComponent);
            host = fixture.nativeElement;
            enableRequests = [];
            rowChanges = [];
            identityEdits = [];
            emitted = [];
            fixture.componentInstance.enableContinueRequest.subscribe((request) => enableRequests.push(request));
            fixture.componentInstance.conditionGroupsChange.subscribe((groups) => {
                rowChanges.push(groups);
                emitted.push('rows');
            });
            fixture.componentInstance.ruleIdentityEdit.subscribe((edit) => {
                identityEdits.push(edit);
                emitted.push('identity');
            });
            fixture.componentRef.setInput('currentNodeId', NODE_ID);
            fixture.componentRef.setInput('conditionGroups', options.groups ?? rows());
            fixture.componentRef.setInput(
                'routePortIdsWithTarget',
                new Set(options.wired ?? [APPROVE_PORT, CONFLICT_PORT])
            );
            fixture.componentRef.setInput('readonly', options.readonly ?? false);
            await settle();
        }

        function cell(rowIndex: number, colId: string): HTMLElement {
            const found = host.querySelector<HTMLElement>(
                `.ag-row[row-index="${rowIndex}"] [role="gridcell"][col-id="${colId}"]`
            );
            if (!found) throw new Error(`no ${colId} cell in row ${rowIndex}`);
            return found;
        }

        function continueBox(rowIndex: number): HTMLInputElement {
            const box = cell(rowIndex, 'continue_flag').querySelector<HTMLInputElement>('input[type="checkbox"]');
            if (!box) throw new Error(`no Continue checkbox in row ${rowIndex}`);
            return box;
        }

        async function clickContinue(rowIndex: number): Promise<void> {
            continueBox(rowIndex).click();
            await settle();
        }

        function dialog(): HTMLElement | null {
            return document.querySelector<HTMLElement>('app-confirmation-dialog');
        }

        async function pressInDialog(selector: string): Promise<void> {
            const button = dialog()?.querySelector<HTMLElement>(selector);
            if (!button) throw new Error(`no ${selector} in the dialog`);
            button.click();
            await settle();
        }

        /** Edits a text cell the way a keyboard user does: focus the cell, Enter, type, Enter. */
        async function typeInCell(rowIndex: number, colId: string, text: string): Promise<void> {
            const target = cell(rowIndex, colId);
            target.focus();
            target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
            await settle();
            const input = cell(rowIndex, colId).querySelector<HTMLInputElement>('input');
            if (!input) throw new Error(`no ${colId} editor`);
            input.value = text;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
            await settle();
        }

        async function typeRouteCode(rowIndex: number, text: string): Promise<void> {
            await typeInCell(rowIndex, 'route_code', text);
        }

        describe('ticking Continue on a wired route code', () => {
            it('asks first, changes nothing on cancel, and on confirm asks the parent to free the port with the rows as they should end up', async () => {
                // Gapped orders, as a table edited over time has them: what is handed over is renumbered.
                await render({ groups: rows().map((row, index) => ({ ...row, order: (index + 1) * 10 })) });

                await clickContinue(ROW.approve);
                expect(dialog()).not.toBeNull();
                expect(continueBox(ROW.approve).checked).toBe(false);
                await pressInDialog('.cancel-button button');
                expect(dialog()).toBeNull();
                expect(enableRequests).toEqual([]);

                await clickContinue(ROW.approve);
                await pressInDialog('.confirm-button button');

                expect(enableRequests).toHaveLength(1);
                const [request] = enableRequests;
                expect(request.portId).toBe(APPROVE_PORT);
                expect(request.rows.map((row) => row.order)).toEqual([1, 2, 3, 4, 5, 6]);
                expect(request.rows[ROW.approve]).toEqual(
                    expect.objectContaining({ continue_flag: true, next_node: null })
                );
                // Shares the port, so it loses its target too — or the next autosave would restore it.
                expect(request.rows[ROW.approveToo]).toEqual(
                    expect.objectContaining({ continue_flag: false, next_node: null })
                );
                expect(request.rows[ROW.conflict].next_node).toBe('x');
                // The grid commits nothing itself; the parent feeds the rows back once the port is free.
                expect(continueBox(ROW.approve).checked).toBe(false);
                expect(rowChanges).toEqual([]);
            });

            it('changes nothing when the user closes the dialog', async () => {
                await render();

                await clickContinue(ROW.approve);
                await pressInDialog('[data-test="dialog-shell-close-button"] button');

                expect(dialog()).toBeNull();
                expect(continueBox(ROW.approve).checked).toBe(false);
                expect(enableRequests).toEqual([]);
                expect(rowChanges).toEqual([]);
            });

            it('drops a confirmation whose rows were replaced while the dialog was open', async () => {
                await render();
                await clickContinue(ROW.approve);
                fixture.componentRef.setInput('conditionGroups', rows());
                await settle();
                await pressInDialog('.confirm-button button');

                expect(enableRequests).toEqual([]);
            });
        });

        it('ticks Continue on an unwired route code straight away, without asking', async () => {
            await render();

            await clickContinue(ROW.reject);

            expect(dialog()).toBeNull();
            expect(enableRequests).toEqual([]);
            expect(rowChanges.at(-1)?.[ROW.reject].continue_flag).toBe(true);
            // Continue does not tell rules apart, so it is no identity edit.
            expect(identityEdits).toEqual([]);
        });

        it('changes nothing in a read-only grid', async () => {
            await render({ readonly: true });

            await clickContinue(ROW.approve);
            await clickContinue(ROW.reject);

            expect(dialog()).toBeNull();
            expect(continueBox(ROW.reject).checked).toBe(false);
            expect(enableRequests).toEqual([]);
            expect(rowChanges).toEqual([]);
        });

        it('stores an edited route code trimmed, unticking Continue when a route is named and ticking it when cleared', async () => {
            await render();

            await typeRouteCode(ROW.ignored, '  refund  ');
            expect(rowChanges.at(-1)![ROW.ignored]).toEqual(
                expect.objectContaining({ route_code: 'refund', continue_flag: false })
            );

            await typeRouteCode(ROW.reject, '   ');
            expect(rowChanges.at(-1)![ROW.reject]).toEqual(
                expect.objectContaining({ route_code: '', continue_flag: true })
            );
        });

        it('reports a changed route code or rule name with the rows either side of it, and nothing for an unchanged one', async () => {
            await render();

            await typeRouteCode(ROW.reject, 'refused');
            await typeInCell(ROW.nowhere, 'group_name', 'Somewhere');
            await typeInCell(ROW.approve, 'group_name', 'Approve');

            expect(identityEdits).toHaveLength(2);
            const [routeEdit, nameEdit] = identityEdits;
            expect(routeEdit.rowIndex).toBe(ROW.reject);
            expect(routeEdit.rowsBefore[ROW.reject].route_code).toBe('reject');
            expect(routeEdit.rowsAfter[ROW.reject].route_code).toBe('refused');
            expect(routeEdit.rowsAfter[ROW.approve]).toEqual(routeEdit.rowsBefore[ROW.approve]);
            expect(nameEdit.rowIndex).toBe(ROW.nowhere);
            expect(nameEdit.rowsBefore[ROW.nowhere].group_name).toBe('Nowhere');
            expect(nameEdit.rowsAfter[ROW.nowhere].group_name).toBe('Somewhere');
            expect(routeEdit.rowsAfter).toEqual(rowChanges[0]);
            expect(emitted.slice(0, 2)).toEqual(['identity', 'rows']);
        });

        it('drops a removed expression variable from every rule, keeping the other variables', async () => {
            await render({
                groups: [
                    rule({ group_name: 'Big', field_expressions: { amount: '> 100', city: '== "Kyiv"' }, order: 1 }),
                    rule({ group_name: 'Small', field_expressions: { amount: '< 10' }, order: 2 }),
                ],
            });
            const removeButton = host.querySelector<HTMLElement>('.ag-header-cell[col-id="field_amount"] button');
            if (!removeButton) throw new Error('no remove button on the amount header');

            removeButton.click();
            await settle();

            expect(rowChanges.at(-1)?.map((row) => row.field_expressions)).toEqual([{ city: '== "Kyiv"' }, {}]);
        });
    }
);

describe('ClassificationDecisionTableGridComponent group dialog', () => {
    // The group dialog has no Esc of its own: an opener's disableClose would leave Esc doing nothing.
    it('opens the edit group dialog without disableClose, and keeps the groups when it closes with nothing', () => {
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
        const grid = TestBed.createComponent(ClassificationDecisionTableGridComponent).componentInstance;
        const sections = grid.sectionsState();

        grid.openEditGroupDialog('billing', new MouseEvent('click'));

        expect(open).toHaveBeenCalledOnce();
        expect((open.mock.calls[0][1] as DialogConfig).disableClose).not.toBe(true);
        expect(grid.sectionsState()).toBe(sections);
    });
});
