import { OverlayContainer } from '@angular/cdk/overlay';
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { FlowFileAction, FlowFilePermission } from '../../../../core/models/flow-files.model';
import { FlowService } from '../../../../services/flow.service';
import { FlowFileAccessStore } from '../../../../services/flow-file-access.store';

/** The test id of the control that opens the list of the flow's rows in a node's Files field. */
export const FLOW_FILES_PICKER_TEST_ID = 'node-flow-files-picker';

const FLOW_ID = 42;

/**
 * The unsaved flow's Flow files, by the reader's access as the server's summary gives it:
 * - `reports/` (12): List, View, Edit; the reader holds them all.
 * - `finance/` (14): List, View, Edit; the reader lacks Edit on something inside it.
 * - `budget.xlsx` (22): List, View, Edit; the reader lacks Edit on it.
 * - `notes.txt` (21): List, View; the reader holds them.
 * - `salaries.xlsx`: a file the reader can't see.
 */
export const FLOW_FILE_ROWS: FlowFilePermission[] = [
    { storage_file: 12, actions: ['list', 'read', 'update'], reference_names: { storage_file: 'reports/' } },
    { storage_file: 14, actions: ['list', 'read', 'update'], reference_names: { storage_file: 'finance/' } },
    { storage_file: 22, actions: ['list', 'read', 'update'], reference_names: { storage_file: 'budget.xlsx' } },
    { storage_file: 21, actions: ['list', 'read'], reference_names: { storage_file: 'notes.txt' } },
    { storage_file: null, actions: ['read'], reference_names: { storage_file: 'salaries.xlsx' } },
];

const HELD_ACTIONS: Readonly<Record<number, FlowFileAction[]>> = {
    12: ['list', 'read', 'update', 'delete'],
    14: ['list', 'read'],
    22: ['list', 'read'],
    21: ['list', 'read'],
};

/**
 * Puts `rows` into the unsaved flow (its nodes kept) and loads the server's summary of them, as the editor does when it
 * opens the flow; `held` is the reader's actions on each row by storage file id. Needs `provideHttpClientTesting()`.
 */
export function provideFlowFiles(
    rows: FlowFilePermission[] = FLOW_FILE_ROWS,
    held: Readonly<Record<number, FlowFileAction[]>> = HELD_ACTIONS
): void {
    const flowService = TestBed.inject(FlowService);
    flowService.setFlow({ ...flowService.getFlowState(), storageFilePermissions: rows });
    TestBed.inject(FlowFileAccessStore).load(FLOW_ID);
    TestBed.inject(HttpTestingController)
        .expectOne((request) => request.url.endsWith(`graphs/${FLOW_ID}/storage-access-summary/`))
        .flush({
            storage_file_permissions: rows.map((row) => ({
                ...row,
                entity_actions_allowed: row.storage_file === null ? [] : held[row.storage_file],
                used_by: [],
            })),
            nodes: [],
        });
}

/**
 * The control of the row `path` in the open list of rows: its aria-label is the path, followed by the reason when the
 * reader may not pick the row (`finance/. Your role lacks …`).
 */
export function flowFileRowControl(path: string): HTMLElement | null {
    return (
        Array.from(document.body.querySelectorAll<HTMLElement>('[aria-label]')).find((element) => {
            const label = element.getAttribute('aria-label') ?? '';
            return label === path || label.startsWith(`${path}. `);
        }) ?? null
    );
}

/** Opens the field's list of rows, unless it is open already. */
export function openFlowFilesPicker(fixture: ComponentFixture<unknown>, path: string): void {
    if (flowFileRowControl(path)) return;
    const trigger = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
        `[data-testid="${FLOW_FILES_PICKER_TEST_ID}"]`
    );
    if (!trigger) throw new Error('no flow files picker');
    trigger.click();
    fixture.detectChanges();
}

/**
 * Chooses or unchooses the row `path` as a user does: opens the list, clicks the row, and confirms with Save when the
 * list asks for it.
 */
export function toggleFlowFile(fixture: ComponentFixture<unknown>, path: string): void {
    openFlowFilesPicker(fixture, path);
    const control = flowFileRowControl(path);
    if (!control) throw new Error(`no row "${path}" in the flow files picker`);
    control.click();
    fixture.detectChanges();
    const save = Array.from(
        TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll<HTMLButtonElement>('button')
    ).find((button) => button.textContent?.trim() === 'Save');
    save?.click();
    fixture.detectChanges();
}
