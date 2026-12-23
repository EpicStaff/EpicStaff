import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LABELS_STORE } from '@shared/services';
import { of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { GraphDto } from '../../models/graph.model';
import { FlowsStorageService } from '../../services/flows-storage.service';
import { FlowRenameDialogComponent } from './flow-rename-dialog.component';

const FLOW = { id: 7, name: 'Invoices', description: '', label_ids: [], save_version: 3 };
const OTHER_FLOW = { id: 8, uuid: 'b', name: 'Payroll', description: '' };
const FLOW_URL = '/api/graphs/7/';
const DUPLICATE_NAME = 'A flow with this name already exists. Please choose a different name.';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function nameError(detail: string) {
    return { type: 'validation_error', errors: [{ code: 'invalid', detail, attr: 'name', context: null }] };
}

describe('FlowRenameDialogComponent', () => {
    let fixture: ComponentFixture<FlowRenameDialogComponent>;
    let httpMock: HttpTestingController;
    let close: ReturnType<typeof vi.fn>;

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        close = vi.fn();
        const labels = { labels: signal([]), labelTree: signal([]), loadLabels: () => of([]) };
        TestBed.configureTestingModule({
            imports: [FlowRenameDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: LABELS_STORE, useValue: labels },
                { provide: DialogRef, useValue: { ...createFakeDialogRef(), close } },
                { provide: DIALOG_DATA, useValue: { flowName: FLOW.name, flow: FLOW } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        TestBed.inject(FlowsStorageService).setFlows([{ ...FLOW, uuid: 'a' }, OTHER_FLOW] as unknown as GraphDto[]);
        fixture = TestBed.createComponent(FlowRenameDialogComponent);
        fixture.detectChanges();
        await fixture.whenStable();
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const nameInput = (): HTMLInputElement =>
        root().querySelector<HTMLInputElement>('[data-test="flow-rename-name-input"]')!;
    const fieldError = (): string | undefined =>
        root().querySelector('[data-test="flow-rename-name-error"]')?.textContent?.trim();
    const formError = (): string | undefined => root().querySelector('.error-message-block')?.textContent?.trim();

    function typeName(value: string): void {
        nameInput().value = value;
        nameInput().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function save(): void {
        root().querySelector<HTMLElement>('[data-test="flow-rename-save-button"]')!.click();
        fixture.detectChanges();
    }

    it('refuses a name another flow already has without sending it, and clears the error once the name is edited', () => {
        typeName('  PAYROLL ');
        save();

        httpMock.expectNone(FLOW_URL);
        expect(fieldError()).toBe(DUPLICATE_NAME);
        expect(nameInput().getAttribute('aria-invalid')).toBe('true');
        expect(nameInput().getAttribute('aria-describedby')).toBe('flowNameError');
        expect(close).not.toHaveBeenCalled();

        typeName('Payroll 2');

        expect(fieldError()).toBeUndefined();
        expect(nameInput().getAttribute('aria-invalid')).toBeNull();
    });

    it.each([
        { serverDetail: 'graph with this name already exists.', shown: DUPLICATE_NAME },
        { serverDetail: 'This field may not be blank.', shown: 'This field may not be blank.' },
    ])('shows the server refusing the name ("$serverDetail") under the name field', ({ serverDetail, shown }) => {
        typeName('  invoices  ');
        save();

        const request = httpMock.expectOne({ method: 'PATCH', url: FLOW_URL });
        expect(request.request.body).toMatchObject({ name: 'invoices', save_version: 3 });
        request.flush(nameError(serverDetail), { status: 400, statusText: 'Bad Request' });
        fixture.detectChanges();

        expect(fieldError()).toBe(shown);
        expect(formError()).toBeFalsy();
        expect(close).not.toHaveBeenCalled();
    });

    it('shows a failure that is not about the name under the form, not under the field', () => {
        typeName('Invoices 2026');
        save();

        const serverError = {
            type: 'server_error',
            errors: [{ code: 'unknown', detail: 'Server error.', attr: null, context: null }],
        };
        const request = httpMock.expectOne({ method: 'PATCH', url: FLOW_URL });
        request.flush(serverError, { status: 500, statusText: 'Internal Server Error' });
        fixture.detectChanges();

        expect(formError()).toBe('Failed to update flow. Please try again.');
        expect(fieldError()).toBeUndefined();
        expect(close).not.toHaveBeenCalled();
    });

    it('cannot be closed from its close button while the rename is being saved', () => {
        const closeButton = (): HTMLButtonElement =>
            root().querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!;
        typeName('Invoices 2026');
        save();

        closeButton().click();
        expect(close).not.toHaveBeenCalled();

        httpMock
            .expectOne({ method: 'PATCH', url: FLOW_URL })
            .flush({ type: 'server_error', errors: [] }, { status: 500, statusText: 'Internal Server Error' });
        fixture.detectChanges();
        closeButton().click();
        expect(close).toHaveBeenCalledTimes(1);
    });
});
