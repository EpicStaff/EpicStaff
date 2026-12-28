import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, dialogShellConfig } from '@shared/components';
import { of } from 'rxjs';

import { FlowsApiService } from '../../../flows/services/flows-api.service';
import { StorageApiService } from '../../services/storage-api.service';
import { AddToFlowDialogComponent, AddToFlowDialogData, AddToFlowDialogResult } from './add-to-flow-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Escape as a browser sends it: the CDK dialog reads `keyCode`, the list reads `key`. */
function pressEscape(): void {
    document.body.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
    );
    TestBed.inject(ApplicationRef).tick();
}

describe('AddToFlowDialogComponent', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: StorageApiService, useValue: { info: () => of({ graphs: [] }) } },
                { provide: FlowsApiService, useValue: { getGraphsLight: () => of([{ id: 1, name: 'Invoices' }]) } },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
            ],
        });
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        vi.unstubAllGlobals();
    });

    // Opened the way the files page opens it: Escape and the backdrop close it.
    it('closes only the open flow list on Escape, and the dialog on the next Escape', () => {
        const data: AddToFlowDialogData = { item: { name: 'report.pdf', path: 'docs/report.pdf', type: 'file' } };
        const dialogRef = TestBed.inject(Dialog).open<AddToFlowDialogResult, AddToFlowDialogData>(
            AddToFlowDialogComponent,
            dialogShellConfig({ data })
        );
        const closed = vi.fn();
        dialogRef.closed.subscribe(closed);
        TestBed.inject(ApplicationRef).tick();
        const selector = document.querySelector<HTMLButtonElement>('.cdk-overlay-container [aria-expanded]')!;
        selector.click();
        TestBed.inject(ApplicationRef).tick();
        expect(selector.getAttribute('aria-expanded')).toBe('true');

        pressEscape();

        expect(selector.getAttribute('aria-expanded')).toBe('false');
        expect(closed).not.toHaveBeenCalled();

        pressEscape();

        expect(closed).toHaveBeenCalledTimes(1);
    });
});
