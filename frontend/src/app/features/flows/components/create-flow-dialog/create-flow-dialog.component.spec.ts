import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LABELS_STORE } from '@shared/services';
import { of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CreateFlowDialogComponent } from './create-flow-dialog.component';

const GRAPHS_URL = '/api/graphs/';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('CreateFlowDialogComponent', () => {
    let fixture: ComponentFixture<CreateFlowDialogComponent>;
    let httpMock: HttpTestingController;
    let close: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        close = vi.fn();
        const labels = { labels: signal([]), labelTree: signal([]), loadLabels: () => of([]) };
        TestBed.configureTestingModule({
            imports: [CreateFlowDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: LABELS_STORE, useValue: labels },
                { provide: DialogRef, useValue: { ...createFakeDialogRef(), close } },
                { provide: DIALOG_DATA, useValue: { isEdit: false } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateFlowDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => {
        // The icons load their svg; only the flow requests are under test.
        httpMock.match((request) => request.url.startsWith('assets/'));
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const closeButton = (): HTMLButtonElement =>
        root().querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!;

    it('cannot be closed from its close button while the flow is being created, so it closes with the flow', () => {
        const nameInput = root().querySelector<HTMLInputElement>('[data-test="create-flow-name-input"]')!;
        nameInput.value = 'Invoices';
        nameInput.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        root().querySelector<HTMLElement>('[data-test="create-flow-submit-button"] button')!.click();
        fixture.detectChanges();

        closeButton().click();
        expect(close).not.toHaveBeenCalled();

        const created = { id: 3, name: 'Invoices', save_version: 1, label_ids: [] };
        httpMock.expectOne({ method: 'POST', url: GRAPHS_URL }).flush(created);
        expect(close.mock.calls).toEqual([[created]]);
    });
});
