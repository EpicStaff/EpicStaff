import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { NodeType } from '@shared/models';

import { FlowStorageAccessSummaryItem } from '../../core/models/flow-storage-access-summary.model';
import { FlowStorageAccessSummaryDialogComponent } from './flow-storage-access-summary-dialog.component';

const FLOW_ID = 42;

const REPORTS: FlowStorageAccessSummaryItem = {
    storage_file: 5,
    path: 'reports/',
    item_type: 'folder',
    nodes: [
        { node_type: 'AgentNode', node_id: 11, node_name: 'Accountant', actions: ['view', 'edit'] },
        { node_type: 'PythonNode', node_id: 12, node_name: 'Parser', actions: ['list'] },
    ],
};

const PAYROLL: FlowStorageAccessSummaryItem = {
    storage_file: null,
    path: 'hr/payroll.xlsx',
    item_type: 'file',
    nodes: [{ node_type: 'FileExtractorNode', node_id: 13, node_name: 'Extractor', actions: ['view'] }],
};

describe('FlowStorageAccessSummaryDialogComponent', () => {
    let fixture: ComponentFixture<FlowStorageAccessSummaryDialogComponent>;
    let close: ReturnType<typeof vi.fn>;

    function open(summary: FlowStorageAccessSummaryItem[]): void {
        close = vi.fn();
        TestBed.configureTestingModule({
            imports: [FlowStorageAccessSummaryDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: DialogRef, useValue: { close } as unknown as DialogRef },
                { provide: DIALOG_DATA, useValue: { flowId: FLOW_ID } },
            ],
        });
        fixture = TestBed.createComponent(FlowStorageAccessSummaryDialogComponent);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith(`graphs/${FLOW_ID}/storage-access-summary/`))
            .flush(summary);
        fixture.detectChanges();
    }

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const text = (element: Element | null): string => (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
    const files = (): HTMLElement[] => Array.from(root().querySelectorAll<HTMLElement>('.summary-file'));

    it('lists every file with the nodes that use it and their actions', () => {
        open([REPORTS]);

        const [reports] = files();
        expect(text(reports.querySelector('.summary-file__path'))).toBe('reports/');
        expect(Array.from(reports.querySelectorAll('.summary-node')).map(text)).toEqual([
            "Agent 'Accountant': View, Edit",
            "Python 'Parser': List",
        ]);
    });

    it('opens the panel of a node clicked in the list', () => {
        open([REPORTS]);

        files()[0].querySelectorAll<HTMLButtonElement>('button.summary-node')[1].click();

        expect(close).toHaveBeenCalledExactlyOnceWith({ type: NodeType.PYTHON, backendId: 12 });
    });

    it('shows a file the reader cannot see by its path, with a lock and no link', () => {
        open([REPORTS, PAYROLL]);

        const payroll = files()[1];
        expect(text(payroll.querySelector('.summary-file__path'))).toBe('hr/payroll.xlsx');
        expect(payroll.querySelector('[aria-label="You don\'t have access to this file"]')).not.toBeNull();
        expect(payroll.querySelector('a')).toBeNull();
        expect(files()[0].querySelector('a')).not.toBeNull();
    });

    it('says so when no node of the flow uses files', () => {
        open([]);

        expect(files()).toHaveLength(0);
        expect(text(root().querySelector('.summary-empty'))).toBe('No node of this flow uses files.');
    });
});
