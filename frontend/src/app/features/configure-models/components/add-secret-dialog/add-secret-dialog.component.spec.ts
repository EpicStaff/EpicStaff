import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Secret } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { Subject } from 'rxjs';

import { validationErrorsInterceptor } from '../../../../core/interceptors/validation-errors.interceptor';
import { ConfigService } from '../../../../services/config';
import { AddSecretDialogComponent, AddSecretDialogData } from './add-secret-dialog.component';

const API_URL = 'http://api/';

/** jsdom has no ResizeObserver, which the dialog's buttons use to collapse their labels. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AddSecretDialogComponent', () => {
    let fixture: ComponentFixture<AddSecretDialogComponent>;
    let httpTesting: HttpTestingController;
    const dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>() };

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const nameErrors = (): string[] =>
        Array.from(host().querySelectorAll('.validation-errors__item')).map((item) => item.textContent!.trim());

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef.close.mockReset();
        TestBed.configureTestingModule({
            imports: [AddSecretDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AddSecretDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function type(fieldIndex: number, value: string): void {
        const input = host().querySelectorAll<HTMLElement>('input, textarea')[fieldIndex] as
            | HTMLInputElement
            | HTMLTextAreaElement;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function submitButton(): HTMLButtonElement {
        return Array.from(host().querySelectorAll<HTMLButtonElement>('app-button button')).find((button) =>
            button.textContent!.includes('Create secret')
        )!;
    }

    function clickSubmit(): void {
        submitButton().click();
        fixture.detectChanges();
    }

    it.each([
        ['letters and spaces', 'OpenAI API Key'],
        ['non-Latin letters, digits, _ - and .', 'Ключ_API-v2.0'],
    ])('creates a secret with a name of %s', (_case, name) => {
        type(0, name);
        type(1, 'sk-value');
        clickSubmit();

        const request = httpTesting.expectOne({ method: 'POST', url: `${API_URL}secrets/` });
        expect(request.request.body).toEqual({ name, value: 'sk-value' });
    });

    it.each([
        ['an f-string expression', "{__import__('os')}"],
        ['parentheses', 'a(b)'],
        ['a plus', 'a+b'],
        ['a double quote', 'A"B'],
        ['a single quote', "A'B"],
        ['a backslash', 'A\\B'],
        ['a colon', 'A:B'],
        ['a slash', 'A/B'],
        ['a less-than sign', 'A<B'],
        ['a tab', 'A\tB'],
    ])('rejects a typed name with %s, says what is allowed, and sends nothing', (_case, name) => {
        type(0, name);
        type(1, 'sk-value');
        clickSubmit();

        expect(nameErrors()).toEqual(['Only letters, digits, spaces, and _ - . are allowed.']);
        expect(submitButton().disabled).toBe(true);
        httpTesting.expectNone(`${API_URL}secrets/`);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('rejects a name of only spaces before sending it', () => {
        type(0, '   ');
        type(1, 'sk-value');
        clickSubmit();

        expect(nameErrors()).toEqual(['Value cannot be blank string.']);
        expect(submitButton().disabled).toBe(true);
        httpTesting.expectNone(`${API_URL}secrets/`);
    });

    // A text input drops typed line breaks, so the newline is set on the form control the field is bound to.
    it('rejects a name with a newline', () => {
        type(0, 'A');
        type(1, 'sk-value');
        fixture.componentInstance.form.controls['name'].setValue('A\nB');
        fixture.detectChanges();
        clickSubmit();

        expect(nameErrors()).toEqual(['Only letters, digits, spaces, and _ - . are allowed.']);
        httpTesting.expectNone(`${API_URL}secrets/`);
    });
});

describe('AddSecretDialogComponent changing a value', () => {
    const SECRETS_URL = `${API_URL}secrets/`;
    const VALUE_URL = `${SECRETS_URL}7/value/`;
    const dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>() };

    let fixture: ComponentFixture<AddSecretDialogComponent>;
    let httpTesting: HttpTestingController;

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const nameInput = (): HTMLInputElement => host().querySelector<HTMLInputElement>('input')!;
    const valueInput = (): HTMLTextAreaElement => host().querySelector<HTMLTextAreaElement>('textarea')!;

    function storedSecret(tail: string, updatedAt: string): Secret {
        return {
            id: 7,
            name: 'OpenAI key',
            tail,
            metadata: null,
            org: 1,
            created_at: '2026-10-01T10:00:00Z',
            updated_at: updatedAt,
            usage_count: { readable: 0, hidden: 0 },
            created_by: null,
        };
    }

    function typeValueAndSave(value: string): void {
        valueInput().value = value;
        valueInput().dispatchEvent(new Event('input'));
        fixture.detectChanges();
        Array.from(host().querySelectorAll<HTMLButtonElement>('app-button button'))
            .find((button) => button.textContent!.trim() === 'Save')!
            .click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef.close.mockReset();
        const data: AddSecretDialogData = { secret: { id: 7, name: 'OpenAI key' } };
        TestBed.configureTestingModule({
            imports: [AddSecretDialogComponent],
            providers: [
                provideHttpClient(withInterceptors([validationErrorsInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);

        TestBed.inject(SecretsStorageService).getSecrets().subscribe();
        httpTesting.expectOne(SECRETS_URL).flush({ results: [storedSecret('aaaa', '2026-10-01T10:00:00Z')] });
        httpTesting.expectOne((request) => request.url === `${SECRETS_URL}recycle-bin/`).flush({ results: [] });

        fixture = TestBed.createComponent(AddSecretDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    it('shows the name read-only and the value empty', () => {
        expect(host().querySelector('.add-secret-dialog__title')!.textContent!.trim()).toBe('Change value');
        expect(nameInput().value).toBe('OpenAI key');
        expect(nameInput().disabled).toBe(true);
        expect(valueInput().value).toBe('');
    });

    it('sends only the new value and shows the preview and update time the server returns', () => {
        typeValueAndSave('sk-new-value');

        const request = httpTesting.expectOne({ method: 'PUT', url: VALUE_URL });
        expect(request.request.body).toEqual({ value: 'sk-new-value' });
        request.flush(storedSecret('alue', '2026-11-30T09:00:00Z'));

        const [stored] = TestBed.inject(SecretsStorageService).secrets();
        expect([stored.tail, stored.updated_at]).toEqual(['alue', '2026-11-30T09:00:00Z']);
        expect(dialogRef.close).toHaveBeenCalled();
        httpTesting.verify();
    });

    it('shows why the server refused the value and stays open', () => {
        typeValueAndSave('not-a-valid-token');

        httpTesting.expectOne({ method: 'PUT', url: VALUE_URL }).flush(
            {
                message: 'Validation failed.',
                errors: [
                    { field: 'value', value: '', reason: 'You need permission to use secrets to change a value.' },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(host().querySelector('.add-secret-dialog__error-message')!.textContent!.trim()).toBe(
            'You need permission to use secrets to change a value.'
        );
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
