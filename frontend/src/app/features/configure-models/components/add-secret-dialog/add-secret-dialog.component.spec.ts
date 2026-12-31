import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Secret } from '@shared/models';
import { SecretsStorageService } from '@shared/services';

import { ConfigService } from '../../../../services/config';
import {
    clickBackdrop,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { entityRefusalEnvelope } from '../../../../shared/testing/error-envelope.testing';
import { AddSecretDialogComponent, AddSecretDialogData } from './add-secret-dialog.component';

const API_URL = 'http://api/';
const SECRETS_URL = `${API_URL}secrets/`;

/** jsdom has no ResizeObserver, which the dialog's buttons use to collapse their labels. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

let dialogRef: FakeDialogRef;

function render(data?: AddSecretDialogData): {
    fixture: ComponentFixture<AddSecretDialogComponent>;
    http: HttpTestingController;
} {
    // As opened from the secrets page: Esc and the backdrop close the dialog.
    dialogRef = createFakeDialogRef();
    TestBed.configureTestingModule({
        imports: [AddSecretDialogComponent],
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: API_URL } },
            { provide: DialogRef, useValue: dialogRef },
            ...(data ? [{ provide: DIALOG_DATA, useValue: data }] : []),
        ],
    });
    const http = TestBed.inject(HttpTestingController);
    if (data) {
        TestBed.inject(SecretsStorageService).getSecrets().subscribe();
        http.expectOne(SECRETS_URL).flush({ results: [storedSecret('aaaa', '2026-10-01T10:00:00Z')] });
        http.expectOne((request) => request.url === `${SECRETS_URL}recycle-bin/`).flush({ results: [] });
    }
    const fixture = TestBed.createComponent(AddSecretDialogComponent);
    fixture.detectChanges();
    return { fixture, http };
}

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
        is_placeholder: false,
    };
}

function type(fixture: ComponentFixture<AddSecretDialogComponent>, selector: string, value: string): void {
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement | HTMLTextAreaElement>(
        selector
    )!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

function clickButton(fixture: ComponentFixture<AddSecretDialogComponent>, label: string): void {
    Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('app-button button'))
        .find((button) => button.textContent!.includes(label))!
        .click();
    fixture.detectChanges();
}

describe('AddSecretDialogComponent', () => {
    it.each([
        ['letters and spaces', 'OpenAI API Key'],
        ['non-Latin letters, digits, _ - and .', 'Ключ_API-v2.0'],
    ])('creates a secret with a name of %s', (_case, name) => {
        const { fixture, http } = render();
        type(fixture, 'input', name);
        type(fixture, 'textarea', 'sk-value');
        clickButton(fixture, 'Create secret');

        const request = http.expectOne({ method: 'POST', url: SECRETS_URL });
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
        ['only spaces', '   '],
    ])('sends nothing for a name with %s', (_case, name) => {
        const { fixture, http } = render();
        type(fixture, 'input', name);
        type(fixture, 'textarea', 'sk-value');
        clickButton(fixture, 'Create secret');

        http.expectNone(SECRETS_URL);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    // A text input drops typed line breaks, so the newline is set on the form control the field is bound to.
    it('sends nothing for a name with a newline', () => {
        const { fixture, http } = render();
        type(fixture, 'input', 'A');
        type(fixture, 'textarea', 'sk-value');
        fixture.componentInstance.form.controls['name'].setValue('A\nB');
        fixture.detectChanges();
        clickButton(fixture, 'Create secret');

        http.expectNone(SECRETS_URL);
    });

    it('changes only the value of an existing secret and stores what the server returns', () => {
        const { fixture, http } = render({ secret: { id: 7, name: 'OpenAI key' } });
        type(fixture, 'textarea', 'sk-new-value');
        clickButton(fixture, 'Save');

        const request = http.expectOne({ method: 'PUT', url: `${SECRETS_URL}7/value/` });
        expect(request.request.body).toEqual({ value: 'sk-new-value' });
        request.flush(storedSecret('alue', '2026-11-30T09:00:00Z'));

        const [stored] = TestBed.inject(SecretsStorageService).secrets();
        expect([stored.tail, stored.updated_at]).toEqual(['alue', '2026-11-30T09:00:00Z']);
        http.verify();
    });

    // A dialog closed mid-request would drop the server's answer, so Esc and the backdrop wait for it.
    it('cannot be closed by Esc or the backdrop while saving, and stays open and closable when the server refuses the new value', () => {
        const { fixture, http } = render({ secret: { id: 7, name: 'OpenAI key' } });
        type(fixture, 'textarea', 'not-a-valid-token');
        clickButton(fixture, 'Save');

        pressEscape(dialogRef);
        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();
        http.expectOne({ method: 'PUT', url: `${SECRETS_URL}7/value/` }).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'invalid',
                        detail: 'You need permission to use secrets to change a value.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        pressEscape(dialogRef);
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });

    it.each([
        { case: 'a refusal the app 403 handling already told', status: 403, banner: null },
        { case: 'any other refusal', status: 400, banner: 'Not allowed.' },
    ])('shows a banner only for $case', ({ status, banner }) => {
        const { fixture, http } = render({ secret: { id: 7, name: 'OpenAI key' } });
        type(fixture, 'textarea', 'sk-new-value');
        clickButton(fixture, 'Save');

        http.expectOne({ method: 'PUT', url: `${SECRETS_URL}7/value/` }).flush(entityRefusalEnvelope('Not allowed.'), {
            status,
            statusText: 'Refused',
        });
        fixture.detectChanges();

        const shown = (fixture.nativeElement as HTMLElement).querySelector('.add-secret-dialog__error-message p');
        expect(shown?.textContent?.trim() ?? null).toBe(banner);
    });
});
