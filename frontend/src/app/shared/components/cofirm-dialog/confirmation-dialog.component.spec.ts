import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { ConfirmationDialogComponent, ConfirmationDialogData } from './confirmation-dialog.component';

const BASE_DATA: ConfirmationDialogData = {
    title: 'Delete organization',
    message: '<strong>Acme</strong> will be deleted.',
    type: 'danger',
};

let dialogRef: { close: ReturnType<typeof vi.fn>; keydownEvents: Subject<KeyboardEvent>; config: object };

function render(data: ConfirmationDialogData): ComponentFixture<ConfirmationDialogComponent> {
    dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>(), config: {} };
    TestBed.configureTestingModule({
        imports: [ConfirmationDialogComponent],
        providers: [
            // The dialog's icons load their SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: DIALOG_DATA, useValue: data },
            { provide: DialogRef, useValue: dialogRef },
        ],
    });
    const fixture = TestBed.createComponent(ConfirmationDialogComponent);
    fixture.detectChanges();
    return fixture;
}

function query(fixture: ComponentFixture<ConfirmationDialogComponent>, selector: string): HTMLElement | null {
    return (fixture.nativeElement as HTMLElement).querySelector(selector);
}

describe('ConfirmationDialogComponent', () => {
    it.each([
        ['.cancel-button', { action: 'cancel' }],
        ['app-icon-button.close-button', { action: 'close' }],
    ])('answers without confirming from %s with %o', (selector, result) => {
        const fixture = render(BASE_DATA);

        query(fixture, selector)!.click();

        expect(dialogRef.close).toHaveBeenCalledWith(result);
    });

    it.each<[ConfirmationDialogData['type'], number]>([
        ['warning', 1],
        ['danger', 0],
    ])('lets Enter confirm a %s dialog %i time(s): a destructive action needs a click', (type, closes) => {
        render({ ...BASE_DATA, type });

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));

        expect(dialogRef.close).toHaveBeenCalledTimes(closes);
    });

    describe('verification', () => {
        const PHRASE = 'delete-Acme';

        function typePhrase(fixture: ComponentFixture<ConfirmationDialogComponent>, value: string): void {
            const input = query(fixture, '.verification-input') as HTMLInputElement;
            input.value = value;
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
        }

        function confirmButton(fixture: ComponentFixture<ConfirmationDialogComponent>): HTMLButtonElement {
            return query(fixture, '.confirm-button') as HTMLButtonElement;
        }

        it('confirms once the exact phrase is typed', () => {
            const fixture = render({ ...BASE_DATA, verification: { phrase: PHRASE } });
            expect(confirmButton(fixture).disabled).toBe(true);

            typePhrase(fixture, PHRASE);
            confirmButton(fixture).click();

            expect(dialogRef.close).toHaveBeenCalledWith({ action: 'confirm', checked: false });
        });

        it.each([
            ['a trailing space', `${PHRASE} `],
            ['a leading space', ` ${PHRASE}`],
            ['different case', 'delete-acme'],
            ['a partial phrase', 'delete-Acm'],
        ])('does not confirm for %s', (_description, typed) => {
            const fixture = render({ ...BASE_DATA, verification: { phrase: PHRASE } });

            typePhrase(fixture, typed);
            confirmButton(fixture).click();

            expect(confirmButton(fixture).disabled).toBe(true);
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        it('shows the phrase to type as text, never as markup', () => {
            const phrase = 'delete-<img src=x onerror=alert(1)>';
            const fixture = render({ ...BASE_DATA, verification: { phrase } });

            const label = query(fixture, '.verification-label') as HTMLLabelElement;
            expect(label.querySelector('img')).toBeNull();
            expect(label.textContent).toContain(phrase);
        });
    });
});
